"""PagerDuty: acknowledging both ways, and a team whose schedule is kept there."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.utils import timezone

from api.models import Contact
from core.tenant_delete import force_delete_tenant
from monitoring import notify, pagerduty
from monitoring.alerts import set_acknowledged
from monitoring.escalation import run_alert_maintenance
from monitoring.models import Alert, NotificationChannel

from . import pagerduty as schedule
from .alerting import people
from .models import OnCallPagerDutyShift, OnCallTeam, OnCallTurn
from .planning import read_until, record
from .tests import CURRENT, SHIFTS, TEAMS
from .tests_alerting import CHANNELS, _Alerting

KEY = "u+ZZAPIKEY"
LIST = "/api/oncall/pagerduty-schedules/"


class _Answer:
    def __init__(self, data=None, status=200):
        self.data, self.status_code, self.headers = data, status, {}

    def json(self):
        return self.data


class _PagerDuty(_Alerting):
    """A PagerDuty that answers what is in ``self.has``: path to answer."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.asked: list = []
        self.has: dict = {"/incidents": {"incidents": []}}
        for user, name, email in (("P1", "Ann", "ANN@example.com"),
                                  ("P2", "Cas Jansen", "cas@example.com")):
            self.has[f"/users/{user}"] = {"user": {"id": user, "name": name, "email": email}}
        patch = mock.patch("monitoring.pagerduty.safe_get", side_effect=self._get)
        patch.start()
        self.addCleanup(patch.stop)
        self.sent = mock.patch("monitoring.notify.safe_post",
                               return_value=_Answer({}, 202)).start()
        self.addCleanup(mock.patch.stopall)
        self.pd = self._pd()

    def _get(self, url, params=None, headers=None, **kw):
        self.asked.append((url, params))
        self.assertEqual(headers["Authorization"], f"Token token={KEY}")
        found = self.has.get(url.split("pagerduty.com", 1)[1])
        if isinstance(found, int):
            return _Answer({}, found)
        return _Answer(found) if found is not None else _Answer({}, 404)

    def _pd(self, **config):
        r = self.client.post(CHANNELS, {
            "name": "PagerDuty", "kind": "pagerduty",
            "config": {"routing_key": "RK", "api_key": KEY, **config}}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertNotIn(KEY, r.content.decode())
        self.assertTrue(r.json()["api_key_set"])
        return NotificationChannel.objects.get(pk=r.json()["id"])

    def _events(self) -> list:
        return [c.kwargs["json"] for c in self.sent.call_args_list]


class AcknowledgeTests(_PagerDuty):
    def _incident(self, at=None, who="Cas Jansen", **kw):
        at = at or timezone.now() + timedelta(seconds=1)
        self.has["/incidents"] = {"incidents": [{
            "id": "Q1", "status": "acknowledged", "alert_counts": {"all": 1},
            "acknowledgements": [{"at": at.isoformat(), "acknowledger": {"summary": who}}],
            **kw}]}

    def test_acknowledging_here_acknowledges_there(self):
        alert = self._alert()
        with mock.patch("monitoring.pagerduty.django_rq.get_queue") as queue, \
                self.captureOnCommitCallbacks(execute=True):
            set_acknowledged(alert, True, actor=self.admin)
        fn, pk = queue.return_value.enqueue.call_args.args
        self.assertEqual(fn(pk), 1)
        self.assertEqual(self._events(), [{
            "routing_key": "RK", "event_action": "acknowledge", "dedup_key": alert.dedup_key}])

    def test_a_channel_that_does_not_take_the_alert_is_not_told(self):
        self.pd.min_severity = "critical"
        self.pd.save()
        alert = self._alert(severity="info", acknowledged_at=timezone.now())
        self.assertEqual(pagerduty.send_ack(str(alert.pk)), 0)
        self.sent.assert_not_called()

    def test_acknowledging_there_acknowledges_here_and_is_not_sent_back(self):
        alert, other = self._alert(), self._alert()
        self._incident(incident_key=alert.dedup_key)
        with mock.patch("monitoring.pagerduty.django_rq.get_queue") as queue, \
                self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(pagerduty.poll()["acknowledged"], 1)
        queue.assert_not_called()
        alert.refresh_from_db()
        other.refresh_from_db()
        self.assertIsNotNone(alert.acknowledged_at)
        self.assertEqual(alert.ack_note, "In PagerDuty, by Cas Jansen.")
        self.assertIsNone(other.acknowledged_at)
        self.assertEqual(pagerduty.poll()["acknowledged"], 0)

    def test_an_incident_with_alerts_below_it(self):
        alert = self._alert()
        self._incident(incident_key=None)
        self.has["/incidents/Q1/alerts"] = {"alerts": [{"alert_key": "x"},
                                                       {"alert_key": alert.dedup_key}]}
        self.assertEqual(pagerduty.pull_acks(self.pd), 1)

    def test_an_incident_of_something_else_is_looked_into_once(self):
        self._alert()
        self._incident(incident_key=None)
        self.has["/incidents/Q1/alerts"] = {"alerts": [{"alert_key": "x"}]}
        self.asked.clear()
        pagerduty.pull_acks(self.pd)
        pagerduty.pull_acks(self.pd)
        self.assertEqual(len([u for u, _ in self.asked if u.endswith("/alerts")]), 1)

    def test_an_old_acknowledgement_does_not_count(self):
        """Neither one of the outage before, nor one that was cleared here."""
        alert = self._alert()
        self._incident(incident_key=alert.dedup_key, at=timezone.now() - timedelta(hours=1))
        self.assertEqual(pagerduty.pull_acks(self.pd), 0)
        self._incident(incident_key=alert.dedup_key)
        self.assertEqual(pagerduty.pull_acks(self.pd), 1)
        alert.refresh_from_db()
        with mock.patch("django.utils.timezone.now",
                        return_value=timezone.now() + timedelta(minutes=1)):
            set_acknowledged(alert, False, actor=self.admin)
        self.assertEqual(pagerduty.pull_acks(self.pd), 0)
        self._incident(incident_key=alert.dedup_key, at=timezone.now() + timedelta(minutes=2))
        self.assertEqual(pagerduty.pull_acks(self.pd), 1)

    def test_nothing_is_asked_without_open_alerts(self):
        self.asked.clear()
        self.assertEqual(pagerduty.pull_acks(self.pd), 0)
        self.assertEqual(self.asked, [])

    def test_the_sweep_asks_in_a_job_of_its_own(self):
        with mock.patch("monitoring.pagerduty.django_rq.get_queue") as queue:
            run_alert_maintenance()
            run_alert_maintenance()  # the first still runs
        self.assertEqual(queue.return_value.enqueue.call_count, 1)
        pagerduty.poll()
        with mock.patch("monitoring.pagerduty.django_rq.get_queue") as queue:
            run_alert_maintenance()
        queue.return_value.enqueue.assert_called_once()


class ChannelTests(_PagerDuty):
    def test_a_refused_key_is_not_saved(self):
        self.has["/incidents"] = 401
        r = self.client.patch(f"{CHANNELS}{self.pd.pk}/", {"config": {"api_key": KEY}},
                              format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("refused the API key", r.content.decode())
        self.assertNotIn(KEY, r.content.decode())

    def test_the_region_is_where_it_is_asked_and_sent(self):
        r = self.client.patch(f"{CHANNELS}{self.pd.pk}/", {"config": {"region": "eu"}},
                              format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.asked[-1][0], "https://api.eu.pagerduty.com/incidents")
        self.pd.refresh_from_db()
        notify.send_test(self.pd)
        self.assertEqual(self.sent.call_args.args[0], "https://events.eu.pagerduty.com/v2/enqueue")
        r = self.client.patch(f"{CHANNELS}{self.pd.pk}/", {"config": {"region": "x.example"}},
                              format="json")
        self.assertEqual(r.status_code, 400)

    def test_the_key_can_be_cleared(self):
        r = self.client.patch(f"{CHANNELS}{self.pd.pk}/", {"config": {"api_key": ""}},
                              format="json")
        self.assertFalse(r.json()["api_key_set"])
        self.assertTrue(r.json()["routing_key_set"])


class ScheduleTests(_PagerDuty):
    def setUp(self):
        super().setUp()
        self.t0 = timezone.now().replace(microsecond=0)
        self.has["/v3/schedules"] = {"schedules": [{"id": "S3", "summary": "Network"}]}
        self.has["/schedules"] = {"schedules": [{"id": "S2", "summary": "Core"}]}
        self._new([("P1", -2, 6), ("P2", 6, 30)])
        self.has["/schedules/S2"] = {"schedule": {"name": "Core", "final_schedule": {
            "rendered_schedule_entries": [{
                "start": self._at(-1), "end": self._at(5),
                "user": {"id": "P2", "summary": "Cas Jansen"}}]}}}

    def _at(self, hours):
        return (self.t0 + timedelta(hours=hours)).isoformat()

    def _new(self, rows):
        self.has["/v3/schedules/S3"] = {"schedule": {"name": "Network", "final_schedule": {
            "computed_shift_assignments": [
                {"start_time": self._at(a), "end_time": self._at(b), "member": (
                    {"type": "user_member", "user_id": u} if u else {"type": "empty_member"})}
                for u, a, b in rows]}}}

    def _elsewhere(self, pk="S3", **kw):
        r = self.client.post(TEAMS, {
            "name": "Core", "time_zone": "UTC", "fallback_id": str(self.noc.pk),
            "pagerduty_channel_id": str(self.pd.pk), "pagerduty_schedule": pk, **kw},
            format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def _now(self, team):
        rows = self.client.get(CURRENT).json()["teams"]
        return next(r for r in rows if r["team"]["id"] == team["id"])

    def test_both_kinds_are_listed(self):
        r = self.client.get(LIST, {"channel": str(self.pd.pk)})
        self.assertEqual(r.json(), [{"id": "S2", "name": "Core"}, {"id": "S3", "name": "Network"}])
        self.has["/v3/schedules"] = 404
        self.assertEqual(len(self.client.get(LIST, {"channel": str(self.pd.pk)}).json()), 1)

    def test_only_an_id_is_asked(self):
        for bad in ("..", "S3/../users", "S3?x=1", "S 3"):
            r = self.client.post(TEAMS, {
                "name": "Core", "time_zone": "UTC", "fallback_id": str(self.noc.pk),
                "pagerduty_channel_id": str(self.pd.pk), "pagerduty_schedule": bad},
                format="json")
            self.assertEqual((r.status_code, list(r.json())), (400, ["pagerduty_schedule"]), bad)

    def test_who_may_list_them(self):
        ask = {"channel": str(self.pd.pk)}
        self._as(self._user("viewer", ["oncallteam", "notificationchannel"]))
        self.assertEqual(self.client.get(LIST, ask).status_code, 403)
        self._as(self._user("planner", ["oncallteam"], ("view", "change")))
        self.assertEqual(self.client.get(LIST, ask).status_code, 403)
        self._as(self._user("both", ["oncallteam", "notificationchannel"], ("view", "change")))
        self.assertEqual(self.client.get(LIST, ask).status_code, 200)
        NotificationChannel.objects.filter(pk=self.pd.pk).update(tenant=self.other)
        self.assertEqual(self.client.get(LIST, ask).status_code, 400)

    def test_the_schedule_is_read_when_it_is_picked(self):
        team = self._elsewhere()
        self.assertEqual(
            (team["schedule_from"], team["pagerduty_schedule_name"], team["pagerduty_error"]),
            ("pagerduty", "Network", ""))
        now = self._now(team)
        # By the address, whatever its case; and somebody Danbyte didn't know.
        self.assertEqual(now["contact"]["id"], str(self.ann.pk))
        self.assertEqual(now["next"]["contact"]["email"], "cas@example.com")
        self.assertEqual(now["team"]["schedule_from"], "pagerduty")

    def test_the_older_kind(self):
        self.has["/v3/schedules/S2"] = 400
        self.assertEqual(self._now(self._elsewhere("S2"))["contact"]["name"], "Cas Jansen")

    def test_an_account_is_the_person(self):
        dee = self._user("dee")
        self.has["/users/P1"] = {"user": {"name": "D.", "email": "dee@example.com"}}
        team = self._elsewhere()
        self.assertEqual(self._now(team)["contact"]["user"]["id"], dee.pk)

    def test_somebody_else_with_that_name(self):
        Contact.objects.create(tenant=self.tenant, name="Cas Jansen", email="other@example.com")
        self._elsewhere()
        self.assertTrue(Contact.objects.filter(
            tenant=self.tenant, name="Cas Jansen (PagerDuty)", email="cas@example.com").exists())

    def test_a_gap_is_nobody(self):
        self._new([("P1", 4, 9), ("", -1, 4)])
        now = self._now(self._elsewhere())
        self.assertEqual((now["state"], now["use_fallback"]), ("nobody", True))

    def test_an_override_there_keeps_who_it_was(self):
        team = OnCallTeam.objects.get(pk=self._elsewhere()["id"])
        started = self.t0 - timedelta(hours=1)
        OnCallTeam.objects.filter(pk=team.pk).update(recorded_until=started)
        schedule.sync(team)
        self.assertFalse(OnCallTurn.objects.filter(team=team).exists())
        self._new([("P1", -2, 0), ("P2", 0, 30)])
        schedule.sync(team, self.t0 + timedelta(seconds=30))
        turn = OnCallTurn.objects.get(team=team)
        self.assertEqual((turn.contact_id, turn.starts_at), (self.ann.pk, started))
        self.assertEqual(self._now({"id": str(team.pk)})["contact"]["name"], "Cas Jansen")

    def test_nothing_is_written_when_nothing_changed(self):
        team = OnCallTeam.objects.get(pk=self._elsewhere()["id"])
        ids = list(OnCallPagerDutyShift.objects.values_list("pk", flat=True))
        self._new([("P1", -0.5, 6), ("P2", 6, 30)])  # its beginning cut by PagerDuty
        schedule.sync(team)
        self.assertEqual(list(OnCallPagerDutyShift.objects.values_list("pk", flat=True)), ids)

    def test_past_shifts_are_recorded_and_then_dropped(self):
        team = OnCallTeam.objects.get(pk=self._elsewhere()["id"])
        later = self.t0 + timedelta(hours=7)
        self._new([("P2", 6, 40)])
        schedule.sync(team, later)
        self.assertEqual(OnCallPagerDutyShift.objects.filter(contact=self.ann).count(), 1)
        record([team], later)
        self.assertEqual(
            list(OnCallTurn.objects.filter(team=team).values_list("contact_name", flat=True)),
            ["Ann", "Cas Jansen"])

    def test_the_last_answer_stays_when_pagerduty_is_away(self):
        team = self._elsewhere()
        self.has["/v3/schedules/S3"] = 500
        self.assertEqual(pagerduty.poll()["schedules"], 0)
        self.assertEqual(self._now(team)["contact"]["name"], "Ann")
        self.assertIn("500", self.client.get(f"{TEAMS}{team['id']}/").json()["pagerduty_error"])
        self._new([("P2", -1, 5)])
        self.assertEqual(pagerduty.poll()["schedules"], 1)
        self.assertEqual(self._now(team)["contact"]["name"], "Cas Jansen")
        self.assertEqual(self.client.get(f"{TEAMS}{team['id']}/").json()["pagerduty_error"], "")

    def test_the_page_says_when_it_is_out_of_date(self):
        team = self._elsewhere()
        self.assertEqual(self._now(team)["outdated"], "")
        old = timezone.now() - timedelta(minutes=20)
        OnCallTeam.objects.filter(pk=team["id"]).update(pagerduty_synced_at=old)
        self.assertIn("workers", self._now(team)["outdated"])
        self.has["/v3/schedules/S3"] = 401
        pagerduty.poll()
        self.assertEqual(self._now(team)["outdated"], "PagerDuty refused the API key.")
        self.has["/v3/schedules/S3"] = {"schedule": {}}
        pagerduty.poll()
        self.assertEqual(self._now(team)["outdated"], "")

    def test_what_was_not_read_is_not_nobody(self):
        self._new([("P1", -2, 5000)])
        team = self._elsewhere()
        now = self._now(team)
        self.assertEqual((now["next"], now["ends_at"]), (None, None))
        until = read_until(timezone.now())
        for start, rows in ((until - timedelta(days=20), 1), (until + timedelta(days=5), 0)):
            r = self.client.get("/api/oncall/schedule/", {
                "start": start.isoformat(), "end": (start + timedelta(days=30)).isoformat()})
            found = next(t for t in r.json()["teams"] if t["team"]["id"] == team["id"])
            self.assertEqual(len(found["segments"]), rows)
        # Never read, or not for months: nobody can be named, so the fallback.
        OnCallTeam.objects.filter(pk=team["id"]).update(
            pagerduty_synced_at=timezone.now() - timedelta(days=200))
        self.assertTrue(self._now(team)["use_fallback"])

    def test_a_team_is_saved_whatever_goes_wrong(self):
        with mock.patch("oncall.pagerduty._read", side_effect=RuntimeError):
            team = self._elsewhere()
        self.assertIsNone(team["pagerduty_synced_at"])

    def test_what_a_team_needs(self):
        for body, field in (
            ({"pagerduty_schedule": "S3"}, "pagerduty_channel_id"),
            ({"pagerduty_channel_id": str(self.pd.pk)}, "pagerduty_schedule"),
            ({"pagerduty_channel_id": str(self.channel.pk), "pagerduty_schedule": "S3"},
             "pagerduty_channel_id"),
        ):
            r = self.client.post(TEAMS, self._body(name="X", **body), format="json")
            self.assertEqual((r.status_code, list(r.json())), (400, [field]), r.content)

    def test_danbyte_does_not_alert_such_a_team(self):
        team = self._elsewhere()
        r = self.client.patch(f"{CHANNELS}{self.channel.pk}/", {"oncall_team_ids": [team["id"]]},
                              format="json")
        self.assertIn("oncall_team_ids", r.json())
        to_pd = {"pagerduty_channel_id": str(self.pd.pk), "pagerduty_schedule": "S3"}
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", to_pd, format="json")
        self.assertIn("On-call mail", r.json()["pagerduty_schedule"][0])
        # Even when it happened anyway.
        self.channel.oncall_teams.set([team["id"]])
        self.assertEqual(people(self.channel, [self._alert()], "firing"), ([], []))

    def test_shifts_are_not_planned_here(self):
        team = self._elsewhere()
        r = self._shift(team, self.bob, self.now, self.now + timedelta(hours=1))
        self.assertEqual((r.status_code, list(r.json())), (400, ["team_id"]))

    def test_back_to_danbyte(self):
        team = self._elsewhere(rotations=self._body()["rotations"])
        r = self.client.patch(f"{TEAMS}{team['id']}/", {
            "pagerduty_schedule": "", "pagerduty_channel_id": None}, format="json")
        self.assertEqual((r.status_code, r.json()["schedule_from"]), (200, "danbyte"))
        self.assertFalse(OnCallPagerDutyShift.objects.exists())
        self.assertEqual(self._now(team)["source"], "rotation")

    def test_the_channel_stays_while_a_team_needs_it(self):
        self._elsewhere()
        url = f"{CHANNELS}{self.pd.pk}/"
        self.assertEqual(self.client.delete(url).status_code, 400)
        self.assertEqual(self.client.patch(
            url, {"config": {"api_key": ""}}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(
            url, {"kind": "slack", "config": {"url": "https://hooks.example.com/x"}},
            format="json").status_code, 400)

    def test_a_tenant_can_go(self):
        self._elsewhere()
        force_delete_tenant(self.tenant)
        self.assertFalse(OnCallTeam.objects.exists())
        self.assertFalse(Alert.objects.exists())

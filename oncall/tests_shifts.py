"""Mails about somebody's own shift, and the history of an alert."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.utils import timezone

from api.contact_people import contact_for_user
from auth_api import user_prefs
from core.models import DeploymentSettings
from monitoring import notify
from monitoring.escalation import run_alert_maintenance

from .models import OnCallNotice, OnCallShiftMail, OnCallTeam
from .shifts import send_shift_mails
from .tests import TEAMS
from .tests_alerting import _Alerting

HOUR = timedelta(hours=1)


class _Shifts(_Alerting):
    """Cas has an account; the rotation is of Ann and Bob, who have none."""

    def setUp(self):
        super().setUp()
        self.user = self._user("cas")
        self.cas, _ = contact_for_user(self.tenant, self.user)

    def _plan(self, start, end, **kw):
        r = self._shift(self.team, self.cas, self.now + start, self.now + end, **kw)
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def _at(self, after):
        """Who is mailed about a shift at this time from now."""
        send_shift_mails(self.now + after)
        return self._got()

    def _mails(self, after):
        self._at(after)
        return [m for m in self.last if m.to == ["cas@example.com"]]


class ShiftMailTests(_Shifts):
    def test_the_day_before_at_the_start_and_at_the_end_once_each(self):
        self._plan(30 * HOUR, 40 * HOUR)
        self.assertEqual(self._at(5 * HOUR), [])
        self.assertEqual(self._at(7 * HOUR), ["cas@example.com"])
        said = self.last[0]
        self.assertIn("On call from", said.subject)
        self.assertIn("Instead of: Ann", said.body)
        self.assertIn("Preferences, On-call emails", said.body)
        self.assertEqual(self._at(8 * HOUR), [])
        self.assertEqual(self._at(30 * HOUR + timedelta(minutes=1)), ["cas@example.com"])
        self.assertIn("You are on call now: Network", self.last[0].subject)
        self.assertIn("No alerts are open", self.last[0].body)
        self.assertEqual(self._at(31 * HOUR), [])
        self.assertEqual(self._at(40 * HOUR + timedelta(minutes=1)), ["cas@example.com"])
        self.assertIn("Your on-call shift is over", self.last[0].subject)
        self.assertIn("is on call now", self.last[0].body)
        self.assertEqual(self._at(41 * HOUR), [])

    def test_the_times_are_those_of_the_reader(self):
        self.user.profile.prefs = {"timezone": "Asia/Tokyo"}
        self.user.profile.save()
        self._plan(20 * HOUR, 30 * HOUR)
        self.assertEqual(self._at(HOUR), ["cas@example.com"])
        start = (self.now + 20 * HOUR).astimezone(ZoneInfo("Asia/Tokyo"))
        self.assertIn(f"{start:%H:%M} JST", self.last[0].subject)

    def test_everybody_chooses(self):
        user_prefs.set_user(self.user, "notify_oncall_before", False)
        user_prefs.set_user(self.user, "notify_oncall_end", False)
        self._plan(20 * HOUR, 30 * HOUR)
        self.assertEqual(self._at(HOUR), [])
        self.assertEqual(self._at(20 * HOUR + timedelta(minutes=1)), ["cas@example.com"])
        self.assertEqual(self._at(30 * HOUR + timedelta(minutes=1)), [])

    def test_only_accounts_get_them(self):
        self.assertEqual(self._at(timedelta(minutes=1)), [])
        self.assertEqual(OnCallTeam.objects.count(), 1)

    def test_old_news_is_not_sent(self):
        self._plan(2 * HOUR, 4 * HOUR)
        self.assertEqual(self._at(3 * HOUR + timedelta(minutes=5)), [])
        self.assertEqual(self._at(6 * HOUR), [])

    def test_a_shift_runs_on_over_the_hours_of_the_team(self):
        """One shift for a week of working days, not five."""
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", {
            "hours_days": [0, 1, 2, 3, 4, 5, 6], "hours_from": "08:00", "hours_to": "18:00",
            "rotations": [{**self._body()["rotations"][0],
                           "member_ids": [str(self.cas.pk), str(self.bob.pk)],
                           "starts_on": self.now.date().isoformat()}]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        OnCallTeam.objects.update(recorded_until=self.now)
        got = []
        for hour in range(0, 24 * 8):
            got += self._at(hour * HOUR)
        kinds = list(OnCallShiftMail.objects.order_by("shift_at").values_list("kind", flat=True))
        self.assertEqual(kinds.count("end"), 1)
        self.assertEqual(kinds.count("before") + kinds.count("start"), len(got) - 1)
        self.assertLessEqual(len(got), 4)

    def test_a_week_of_nights_is_one_shift(self):
        always = {"hours_days": [0, 1, 2, 3, 4, 5, 6]}
        base = {**self._body()["rotations"][0], "starts_on": self.now.date().isoformat(),
                "turn_days": 3}
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", {"rotations": [
            {**base, **always, "name": "Day", "hours_from": "08:00", "hours_to": "20:00",
             "member_ids": [str(self.ann.pk)]},
            {**base, **always, "name": "Night", "hours_from": "20:00", "hours_to": "08:00",
             "member_ids": [str(self.cas.pk), str(self.bob.pk)]}]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        OnCallTeam.objects.update(recorded_until=self.now)
        got = []
        for hour in range(1, 24 * 4):
            got += [m.subject.split(" from")[0].split(":")[0] for m in self._mails(hour * HOUR)]
        self.assertEqual(got, ["On call", "You are on call now", "Your on-call shift is over"])

    def test_without_mail_nothing_is_marked_as_sent(self):
        self._plan(20 * HOUR, 30 * HOUR)
        dep = DeploymentSettings.load()
        dep.email_enabled = False
        dep.save()
        self.assertEqual(self._at(HOUR), [])
        self.assertFalse(OnCallShiftMail.objects.exists())

    def test_a_mail_that_fails_is_tried_again(self):
        self._plan(20 * HOUR, 30 * HOUR)
        with mock.patch("core.email.send_mail", return_value=False):
            self.assertEqual(self._at(HOUR), [])
        self.assertEqual(self._at(HOUR), ["cas@example.com"])

    def test_an_account_without_access_to_the_tenant_gets_nothing(self):
        self._plan(20 * HOUR, 30 * HOUR)
        self.user.profile.tenants.clear()
        self.assertEqual(self._at(HOUR), [])

    def test_a_deactivated_account_gets_nothing(self):
        self._plan(20 * HOUR, 30 * HOUR)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self._at(HOUR), [])


class OpenAlertsTests(_Shifts):
    def test_the_open_alerts_come_with_the_start(self):
        a, b = self._alert(), self._alert()
        for alert in (a, b):
            notify.notify_alert(alert, "firing")
        self._got()
        self._resolve(b)
        self._got()
        self._plan(timedelta(0), 5 * HOUR)
        with mock.patch("oncall.alerting.log"):
            run_alert_maintenance(timezone.now())
        self.assertEqual(self._got(), ["cas@example.com"])
        said = self.last[0].body
        self.assertIn("1 alert is open", said)
        self.assertIn("10.0.0.1", said)
        self.assertNotIn("10.0.0.2", said)
        row = OnCallNotice.objects.get(contact=self.cas)
        self.assertEqual((row.alert, row.reason, row.event), (a, "start", "shift"))
        # So the end of it reaches them too.
        self._resolve(a)
        self.assertIn("cas@example.com", self._got())


class HistoryTests(_Shifts):
    def _history(self, alert, user=None):
        if user:
            self._as(user)
        r = self.client.get(f"/api/monitoring/alerts/{alert.pk}/history/")
        self._as(self.admin)
        return r

    def test_who_when_and_why(self):
        alert = self._alert()
        notify.notify_alert(alert, "firing")
        self.client.post(f"/api/monitoring/alerts/{alert.pk}/ack/", {"note": "On it"},
                         format="json")
        alert.refresh_from_db()
        self._resolve(alert)
        rows = self._history(alert).json()["events"]
        self.assertEqual([r["what"] for r in rows if r["what"] != "emailed"],
                         ["opened", "acknowledged", "resolved"])
        ann, listed = sorted((r for r in rows if r["about"] == "firing"),
                             key=lambda r: r["addresses"])
        self.assertEqual((ann["person"], ann["reasons"]),
                         ("Ann", [{"team": "Network", "reason": "on"}]))
        self.assertEqual((listed["addresses"], listed["channel"], listed["person"]),
                         (1, "On-call mail", ""))
        ack = next(r for r in rows if r["what"] == "acknowledged")
        self.assertEqual((ack["person"], ack["note"]), ("admin", "On it"))
        self.assertNotIn("list@example.com", str(rows))

    def test_one_that_waits(self):
        self._off("wait")
        alert = self._alert()
        notify.notify_alert(alert, "firing")
        rows = self._history(alert).json()["events"]
        self.assertIn(("waiting", "Network"),
                      [(r["what"], r["reasons"][0]["team"]) for r in rows if r["reasons"]])

    def test_only_who_sees_the_alert_and_names_only_who_sees_the_team(self):
        alert = self._alert()
        notify.notify_alert(alert, "firing")
        self.assertEqual(self._history(alert, self._user("dan")).status_code, 404)
        rows = self._history(alert, self._user("eve", ["ipaddress"])).json()["events"]
        self.assertEqual(sum(r["what"] == "emailed" for r in rows), 2)
        self.assertNotIn("Ann", str(rows))
        self.assertNotIn("Network", str(rows))
        self.assertNotIn("On-call mail", str(rows))
        rows = self._history(alert, self._user("fay", ["ipaddress", "oncallteam"])).json()
        self.assertIn("Ann", str(rows))

"""The on-call API: planning, who is on call, the kept past, and who may."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.utils import timezone
from rest_framework.test import APITestCase

from api.contact_people import contact_for_user
from api.models import Contact
from audit.models import ChangeLogEntry
from auth_api.models import ObjectPermission, UserProfile
from core.models import Organization, Tenant
from core.tenant_delete import force_delete_tenant
from monitoring.models import HolidayCalendar, MonitoringSettings

from .models import OnCallTeam, OnCallTurn
from .planning import segments, with_plan

TEAMS, SHIFTS, AWAY = "/api/oncall/teams/", "/api/oncall/shifts/", "/api/oncall/time-away/"
CURRENT = "/api/oncall/current/"
SCHEDULE = "/api/oncall/schedule/"


class _Base(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme", slug="acme")
        self.tenant = Tenant.objects.create(org=self.org, name="Acme", slug="acme")
        self.other = Tenant.objects.create(org=self.org, name="Other", slug="other")
        self.admin = User.objects.create_superuser("admin", "admin@example.com", "x")
        self._as(self.admin)
        self.noc, self.ann, self.bob = (
            Contact.objects.create(tenant=self.tenant, name=n, email=f"{n.lower()}@example.com",
                                   phone="+31 20 555 0100")
            for n in ("NOC", "Ann", "Bob")
        )
        self.now = timezone.now()

    def _as(self, user):
        self.client.force_login(user)
        s = self.client.session
        s["current_tenant_id"] = str(self.tenant.id)
        s.save()

    def _user(self, name, types=None, actions=("view",)):
        user = User.objects.create_user(name, f"{name}@example.com", "x", first_name=name.title())
        UserProfile.objects.get_or_create(user=user)[0].tenants.add(self.tenant)
        if types:
            perm = ObjectPermission.objects.create(
                name=name, object_types=list(types), actions=list(actions))
            perm.users.add(user)
            perm.tenants.add(self.tenant)
        return user

    def _body(self, **kw):
        return {
            "name": "Network", "time_zone": "Europe/Amsterdam", "fallback_id": str(self.noc.pk),
            "rotations": [{
                "member_ids": [str(self.ann.pk), str(self.bob.pk)], "turn_days": 7,
                "starts_on": (self.now - timedelta(days=2)).date().isoformat(),
                "handover_at": "00:00",
            }], **kw,
        }

    def _team(self, **kw):
        r = self.client.post(TEAMS, self._body(**kw), format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def _shift(self, team, contact, start, end, **kw):
        return self.client.post(SHIFTS, {
            "team_id": team["id"], "contact_id": str(contact.pk),
            "starts_at": start.isoformat(), "ends_at": end.isoformat(), **kw,
        }, format="json")

    def _current(self):
        r = self.client.get(CURRENT)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()


class PlanningTests(_Base):
    def test_a_team_with_its_rotation(self):
        team = self._team()
        self.assertEqual([m["name"] for m in team["rotations"][0]["members"]], ["Ann", "Bob"])
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": [{
            **self._body()["rotations"][0], "member_ids": [str(self.bob.pk), str(self.ann.pk)],
        }]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([m["name"] for m in r.json()["rotations"][0]["members"]], ["Bob", "Ann"])
        log = ChangeLogEntry.objects.filter(
            object_type="oncall.oncallteam", changes__has_key="rotations").latest("timestamp")
        self.assertTrue(log.changes["rotations"]["new"].startswith("Bob, Ann; 7 days each"))
        r2 = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": [{"name": "Night"}]},
                               format="json")
        self.assertEqual(r2.status_code, 400)
        # A save without rotations leaves them; an empty list takes them away.
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"name": "Net"}, format="json")
        self.assertEqual(len(r.json()["rotations"][0]["members"]), 2)
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": []}, format="json")
        self.assertEqual(r.json()["rotations"], [])

    def _day_and_night(self):
        one = {**self._body()["rotations"][0], "hours_days": [0, 1, 2, 3, 4, 5, 6]}
        return self._team(rotations=[
            {**one, "name": "Day", "hours_from": "08:00", "hours_to": "20:00",
             "member_ids": [str(self.ann.pk)]},
            {**one, "name": "Night", "hours_from": "20:00", "hours_to": "08:00",
             "member_ids": [str(self.bob.pk)]}])

    def test_day_and_night(self):
        team = self._day_and_night()
        day, night = team["rotations"]
        now = self._current()["teams"][0]
        self.assertIn((now["contact"]["name"], now["rotation"]), [("Ann", "Day"), ("Bob", "Night")])
        self.assertEqual([r["name"] for r in now["team"]["rotations"]], ["Day", "Night"])
        # They can swap names and places, and stay who they are.
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": [
            {**night, "name": "Day", "member_ids": [str(self.bob.pk)]},
            {**day, "name": "Night", "member_ids": [str(self.ann.pk)]}]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([(x["id"], x["name"]) for x in r.json()["rotations"]],
                         [(night["id"], "Day"), (day["id"], "Night")])

    def test_a_cover_of_only_the_nights(self):
        team = self._day_and_night()
        start = self.now + timedelta(days=1)
        end = start + timedelta(days=2)
        r = self._shift(team, self.noc, start, end, rotation_id=team["rotations"][1]["id"])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.json()["is_cover"])
        r = self.client.get(SCHEDULE, {"start": start.isoformat(), "end": end.isoformat()})
        got = {(s["rotation"], s["contact"]["name"]) for s in r.json()["teams"][0]["segments"]
               if s["starts_at"] >= start.isoformat()[:19] and s["ends_at"] <= end.isoformat()[:19]}
        self.assertEqual(got, {("Day", "Ann"), ("Night", "NOC")})
        other = self._team(name="Other")
        r = self._shift(other, self.noc, start, end, rotation_id=team["rotations"][1]["id"])
        self.assertEqual(r.status_code, 400)

    def test_what_a_team_refuses(self):
        for body, field in (
            ({"time_zone": "Mars/Base"}, "time_zone"),
            ({"fallback_id": None}, "fallback_id"),
            ({"color": "red"}, "color"),
            ({"hours_days": [1]}, "hours_from"),
            ({"rotations": [{**self._body()["rotations"][0],
                             "member_ids": [str(self.ann.pk)] * 2}]}, "rotations"),
            ({"rotations": self._body()["rotations"] * 2}, "rotations"),
            ({"rotations": [{"name": "Night"}]}, "rotations"),
            ({"rotations": [{**self._body()["rotations"][0], "hours_days": [1]}]}, "rotations"),
            ({"rotations": [{**self._body()["rotations"][0], "id": str(self.ann.pk)}]},
             "rotations"),
        ):
            with self.subTest(body=body):
                r = self.client.post(TEAMS, self._body(**body), format="json")
                self.assertEqual(r.status_code, 400, r.content)
                self.assertIn(field, r.json())
        self.assertFalse(OnCallTeam.objects.exists())

    def test_another_tenants_contact_is_refused(self):
        theirs = Contact.objects.create(tenant=self.other, name="Eve")
        team = self._team()
        r = self.client.post(TEAMS, self._body(name="X", fallback_id=str(theirs.pk)), format="json")
        self.assertEqual(r.status_code, 400)
        rotation = {**self._body()["rotations"][0], "member_ids": [str(theirs.pk)]}
        r = self.client.post(TEAMS, self._body(name="X", rotations=[rotation]), format="json")
        self.assertEqual(r.status_code, 400)
        r = self._shift(team, theirs, self.now, self.now + timedelta(days=1))
        self.assertEqual(r.status_code, 400)
        foreign = OnCallTeam.objects.create(
            tenant=self.other, name="Theirs", time_zone="UTC", fallback=theirs)
        r = self._shift({"id": str(foreign.pk)}, self.ann, self.now, self.now + timedelta(days=1))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(f"{TEAMS}{foreign.pk}/").status_code, 404)
        self.assertNotIn("Theirs", str(self._current()))

    def test_a_shift_over_somebody_is_a_cover(self):
        team = self._team()
        r = self._shift(team, self.bob, self.now, self.now + timedelta(hours=4))
        self.assertEqual((r.status_code, r.json()["is_cover"]), (201, True))
        empty = self._team(name="OT", rotations=[])
        r = self._shift(empty, self.bob, self.now, self.now + timedelta(hours=4))
        self.assertEqual((r.status_code, r.json()["is_cover"]), (201, False))

    def test_the_lists_filter(self):
        team, other = self._team(), self._team(name="OT")
        self._shift(team, self.bob, self.now, self.now + timedelta(days=1))
        self._shift(other, self.ann, self.now, self.now + timedelta(days=5))
        for query, n in (("", 2), (f"?team={team['id']}", 1),
                         (f"?ends_after={(self.now + timedelta(days=2)).date()}", 1)):
            self.assertEqual(self.client.get(SHIFTS + query).json()["count"], n, query)
        for query in ("?team=x", "?ends_after=x"):
            self.assertEqual(self.client.get(SHIFTS + query).status_code, 400, query)

    def test_a_shift_right_after_another_is_no_cover(self):
        team = self._team(rotations=[])
        until = self.now + timedelta(days=1)
        self._shift(team, self.ann, self.now, until)
        r = self._shift(team, self.bob, until.replace(microsecond=0), until + timedelta(days=1))
        self.assertFalse(r.json()["is_cover"])

    def test_the_past_cannot_be_planned(self):
        team = self._team()
        r = self._shift(team, self.bob, self.now - timedelta(days=1), self.now + timedelta(days=1))
        self.assertIn("starts_at", r.json())
        r = self._shift(team, self.bob, self.now + timedelta(days=1), self.now)
        self.assertIn("ends_at", r.json())
        shift = self._shift(team, self.bob, self.now, self.now + timedelta(hours=1)).json()
        with mock.patch("oncall.serializers.timezone") as clock:
            clock.now.return_value = self.now + timedelta(days=1)
            r = self.client.patch(f"{SHIFTS}{shift['id']}/", {"note": "x"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_dates_too_far_away_are_refused(self):
        team = self._team()
        r = self._shift(team, self.bob, self.now, self.now + timedelta(days=6 * 365))
        self.assertEqual(r.status_code, 400)
        self.assertIn("ends_at", r.json())
        for start, end in (("9999-12-20", "9999-12-31"), ("0001-01-01", "0001-01-05")):
            r = self.client.get(f"/api/oncall/schedule/?start={start}&end={end}")
            self.assertEqual(r.status_code, 400, start)

    def test_a_contact_in_use_stays(self):
        self._team()
        self.assertEqual(self.client.delete(f"/api/contacts/{self.ann.pk}/").status_code, 409)
        self.assertTrue(Contact.objects.filter(pk=self.ann.pk).exists())

    def test_the_coming_turns_of_a_rotation_not_saved(self):
        self.client.post(AWAY, {
            "contact_id": str(self.ann.pk), "cover_id": str(self.noc.pk),
            "starts_at": self.now.isoformat(),
            "ends_at": (self.now + timedelta(days=30)).isoformat(),
        }, format="json")
        r = self.client.post(f"{TEAMS}preview/", {
            "time_zone": "Europe/Amsterdam", **self._body()["rotations"][0],
            "member_ids": [None, str(self.ann.pk), str(self.bob.pk)],
        }, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        turns = r.json()["turns"]
        self.assertEqual([t["member"] for t in turns], [0, None, 2, 0])
        self.assertEqual((turns[1]["instead"], turns[1]["contact"]["name"], turns[1]["reason"]),
                         (1, "NOC", "away"))
        r = self.client.post(f"{TEAMS}preview/", {
            "time_zone": "UTC", **self._body()["rotations"][0], "member_ids": [str(self.bob.pk)],
        }, format="json")
        self.assertEqual([t["ends_at"] for t in r.json()["turns"]], [None])  # nobody to hand over to
        self.assertFalse(OnCallTeam.objects.exists())

    def test_a_user_becomes_a_contact(self):
        user = self._user("zoe")
        r = self.client.post("/api/oncall/people/", {"user_id": user.pk}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Contact.objects.get(pk=r.json()["id"]).user, user)
        stranger = User.objects.create_user("stranger")
        r = self.client.post("/api/oncall/people/", {"user_id": stranger.pk}, format="json")
        self.assertEqual(r.status_code, 400)


class CurrentTests(_Base):
    def test_who_is_on_call_until_when_and_who_is_next(self):
        self._team()
        body = self._current()
        row = body["teams"][0]
        self.assertTrue(body["active"])
        self.assertEqual((row["state"], row["contact"]["name"]), ("on", "Ann"))
        self.assertEqual(row["contact"]["phone"], "+31 20 555 0100")
        self.assertEqual(row["next"]["contact"]["name"], "Bob")
        self.assertEqual(row["next"]["starts_at"], row["ends_at"])
        self.assertFalse(row["use_fallback"])

    def test_nobody_names_the_fallback(self):
        self._team(rotations=[])
        body = self._current()
        row = body["teams"][0]
        self.assertFalse(body["active"])
        self.assertEqual((row["state"], row["contact"], row["ends_at"]), ("nobody", None, None))
        self.assertEqual((row["use_fallback"], row["fallback"]["name"]), (True, "NOC"))

    def test_a_cover_and_time_away(self):
        team = self._team()
        r = self.client.post(AWAY, {
            "contact_id": str(self.ann.pk), "starts_at": self.now.isoformat(),
            "ends_at": (self.now + timedelta(days=1)).isoformat(),
        }, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        row = self._current()["teams"][0]
        self.assertEqual((row["contact"]["name"], row["instead"]["name"], row["reason"]),
                         ("Bob", "Ann", "away"))
        self._shift(team, self.noc, self.now, self.now + timedelta(hours=1))
        row = self._current()["teams"][0]
        self.assertEqual((row["contact"]["name"], row["source"]), ("NOC", "cover"))

    def test_the_badge_follows_the_settings(self):
        self.assertFalse(self._current()["badge"]["show"])  # no team yet
        self._team()
        self.assertTrue(self._current()["badge"]["show"])
        ms = MonitoringSettings.for_tenant(self.tenant)
        ms.oncall_badge = False
        ms.save()
        self.assertFalse(self._current()["badge"]["show"])

    def test_the_schedule_of_a_window(self):
        self._team()
        start = self.now.date()
        r = self.client.get(f"/api/oncall/schedule/?start={start}&end={start + timedelta(days=20)}")
        self.assertEqual(r.status_code, 200, r.content)
        names = [s["contact"]["name"] for s in r.json()["teams"][0]["segments"] if s["contact"]]
        self.assertEqual(names[:3], ["Ann", "Bob", "Ann"])
        # The first and the last turn keep their own start and end.
        turns = r.json()["teams"][0]["segments"]
        self.assertGreater(turns[-1]["ends_at"], (start + timedelta(days=20)).isoformat())
        r = self.client.get(f"/api/oncall/schedule/?start={start + timedelta(days=8)}"
                            f"&end={start + timedelta(days=9)}")
        self.assertEqual(r.json()["teams"][0]["segments"], [
            next(t for t in turns if t["contact"] and t["contact"]["name"] == "Bob")])
        self._team(name="Empty", rotations=[])
        r = self.client.get(f"/api/oncall/schedule/?start={start}&end={start + timedelta(days=2)}")
        self.assertEqual([t["ends_at"] for t in r.json()["teams"][0]["segments"]], [None])
        for query in ("", "?start=x&end=y", f"?start={start}&end={start}",
                      f"?start={start}&end={start + timedelta(days=200)}"):
            self.assertEqual(self.client.get(f"/api/oncall/schedule/{query}").status_code, 400)

    def test_queries_do_not_grow_with_the_teams(self):
        self._team()
        self._current()
        with self.assertNumQueries(FuzzyLess(40)) as one:
            self._current()
        alone = len(one.captured_queries)
        for i in range(5):
            self._team(name=f"T{i}")
        with self.assertNumQueries(FuzzyLess(alone + 1)):
            self._current()


class FuzzyLess(int):
    """Equal to any number up to itself, for ``assertNumQueries``."""

    def __eq__(self, other):
        return other <= int(self)

    __hash__ = int.__hash__


class PastTests(_Base):
    """What was stays as it was, whatever changes later."""

    def _later(self, days):
        return mock.patch("django.utils.timezone.now", return_value=self.now + timedelta(days=days))

    def _names(self, team, days):
        qs = with_plan(OnCallTeam.objects.filter(pk=team["id"]))
        rows = segments(qs, self.now, self.now + timedelta(days=days))
        return [Contact.objects.filter(pk=s.contact).values_list("name", flat=True).first()
                for s, _ in next(iter(rows.values()))]

    def test_a_holiday_calendar(self):
        """Taking a day out of it, or the calendar away, leaves the past."""
        today = self.now.date()
        cal = HolidayCalendar.objects.create(
            tenant=self.tenant, name="NL",
            dates=[{"date": (today + timedelta(days=n)).isoformat(), "name": "", "yearly": False}
                   for n in range(-3, 4)])
        team = self._team(hours_days=[7], hours_from="00:00", hours_to="00:00",
                          time_zone="UTC", holiday_calendar_id=str(cal.pk))
        self.assertEqual(team["holiday_calendar"], {"id": str(cal.pk), "name": "NL"})
        self.assertEqual(self._current()["teams"][0]["state"], "on")
        begin = self.now - timedelta(hours=30)
        OnCallTeam.objects.update(recorded_until=begin)
        cal.dates = []
        cal.save()
        self.assertEqual(self._current()["teams"][0]["state"], "off")
        self.assertEqual(OnCallTurn.objects.exclude(contact=None).count(), 1)
        cal.delete()
        self.assertIsNone(OnCallTeam.objects.get().holiday_calendar)
        theirs = HolidayCalendar.objects.create(tenant=self.other, name="DK")
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"holiday_calendar_id": str(theirs.pk)},
                              format="json")
        self.assertEqual(r.status_code, 400)

    def test_a_new_rotation_does_not_rewrite_the_past(self):
        team = self._team()
        self.assertEqual(self._names(team, 9), ["Ann", "Bob"])
        with self._later(9):
            self._as(self.admin)  # the first session has ended by then
            r = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": [{
                **self._body()["rotations"][0], "member_ids": [str(self.noc.pk)]}]}, format="json")
            self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self._names(team, 12), ["Ann", "Bob", "NOC"])

    def test_a_deactivated_account_keeps_its_past_and_leaves_a_gap(self):
        user = self._user("zoe")
        zoe, _ = contact_for_user(self.tenant, user)
        team = self._team(rotations=[
            {**self._body()["rotations"][0], "member_ids": [str(zoe.pk)]}])
        with self._later(3):
            user.is_active = False
            user.save()
        self.assertEqual(self._names(team, 5), ["Zoe", None])
        row = self._current()["teams"][0]
        self.assertEqual((row["state"], row["instead"]["name"], row["reason"]),
                         ("nobody", "Zoe", "account"))
        # The team can still be saved, but nobody new without an account.
        r = self.client.patch(f"{TEAMS}{team['id']}/", {"rotations": [{
            **self._body()["rotations"][0], "member_ids": [str(zoe.pk), str(self.ann.pk)]}]},
            format="json")
        self.assertEqual(r.status_code, 200, r.content)
        r = self._shift(team, zoe, self.now, self.now + timedelta(days=1))
        self.assertIn("contact_id", r.json())

    def test_a_deleted_contact_keeps_its_name_in_the_past(self):
        team = self._team(rotations=[])
        self._shift(team, self.bob, self.now, self.now + timedelta(days=2))
        with self._later(1):
            self._as(self.admin)
            self.assertEqual(self.client.delete(f"/api/contacts/{self.bob.pk}/").status_code, 204)
        turn = OnCallTurn.objects.get(contact_name="Bob")
        self.assertIsNone(turn.contact_id)
        start = self.now.date()
        r = self.client.get(f"/api/oncall/schedule/?start={start}&end={start + timedelta(days=3)}")
        self.assertIn("Bob", [s["contact"]["name"] for s in r.json()["teams"][0]["segments"]
                              if s["contact"]])


    def test_a_team_goes_with_its_past(self):
        team = self._team()
        self._shift(team, self.bob, self.now, self.now + timedelta(days=2))
        with self._later(1):
            self._as(self.admin)
            r = self.client.delete(f"{TEAMS}{team['id']}/")
        self.assertEqual(r.status_code, 204, r.content)
        connection.check_constraints()
        self.assertFalse(OnCallTurn.objects.exists())

    def test_a_tenant_goes_with_its_teams(self):
        team = self._team()
        self._shift(team, self.bob, self.now, self.now + timedelta(days=2))
        with self._later(1):
            force_delete_tenant(self.tenant)
        connection.check_constraints()
        self.assertFalse(OnCallTeam.objects.exists())


class AccessTests(_Base):
    def test_reading_and_writing_need_their_grants(self):
        team = self._team()
        self._as(self._user("nobody"))
        for url in (CURRENT, TEAMS, SHIFTS, AWAY, "/api/oncall/schedule/?start=2026-01-01&end=2026-01-02"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self._as(self._user("reader", ["oncallteam", "oncallshift"]))
        self.assertEqual(self.client.get(CURRENT).status_code, 200)
        r = self._shift(team, self.bob, self.now, self.now + timedelta(days=1))
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/oncall/people/", {"user_id": self.admin.pk}, format="json")
        self.assertEqual(r.status_code, 403)
        self._as(self._user("planner", ["oncallteam", "oncallshift"], ["view", "add"]))
        r = self._shift(team, self.bob, self.now, self.now + timedelta(days=1))
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.client.delete(f"{TEAMS}{team['id']}/").status_code, 403)

    def test_nothing_without_signing_in(self):
        self.client.logout()
        for url in (CURRENT, TEAMS, "/api/oncall/schedule/"):
            self.assertIn(self.client.get(url).status_code, (401, 403))

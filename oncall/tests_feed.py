"""The calendar link of a team."""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from api.contact_people import contact_for_user

from .models import OnCallFeed, OnCallTeam
from .tests import TEAMS, _Base


class FeedTests(_Base):
    def setUp(self):
        super().setUp()
        self.team = self._team()
        self.url = f"{TEAMS}{self.team['id']}/calendar-link/"

    def _link(self, user=None):
        if user:
            self._as(user)
        r = self.client.post(self.url)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def _read(self, path):
        self.client.logout()
        r = self.client.get(path)
        return r.status_code, r.content.decode().replace("\r\n ", "")

    def test_it_needs_no_sign_in_and_has_the_shifts(self):
        self.assertIsNone(self.client.get(self.url).json()["created_at"])
        status, body = self._read(self._link()["path"])
        self.assertEqual(status, 200)
        self.assertIn("SUMMARY:Ann is on call: Network", body)
        self.assertIn("SUMMARY:Bob is on call: Network", body)
        self.assertEqual(body.count("BEGIN:VEVENT"), body.count("DTSTAMP:"))
        ids = [line for line in body.splitlines() if line.startswith("UID:")]
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_cover_and_an_empty_shift(self):
        soon = self.now + timedelta(hours=1)
        self._shift(self.team, self.noc, soon, soon + timedelta(hours=2))
        _, body = self._read(self._link()["path"])
        self.assertIn("SUMMARY:NOC is on call: Network", body)
        self.assertIn("DESCRIPTION:Instead of Ann", body)
        self._as(self.admin)
        self.client.patch(f"{TEAMS}{self.team['id']}/", {"rotation": None}, format="json")
        _, body = self._read(self._link()["path"])
        self.assertIn("SUMMARY:Nobody is on call: Network", body)

    def test_a_name_cannot_add_lines(self):
        OnCallTeam.objects.update(name="Net\rEND:VCALENDAR")
        _, body = self._read(self._link()["path"])
        self.assertNotIn("\r", body.replace("\r\n", ""))

    def test_only_my_shifts(self):
        user = self._user("cas", ["oncallteam"])
        me, _ = contact_for_user(self.tenant, user)
        soon = timezone.now() + timedelta(hours=1)
        self._shift(self.team, me, soon, soon + timedelta(hours=2))
        _, body = self._read(self._link(user)["mine"])
        self.assertEqual(body.count("BEGIN:VEVENT"), 1)
        self.assertIn("SUMMARY:On call: Network", body)

    def test_a_new_link_ends_the_last_and_it_can_be_taken_away(self):
        first = self._link()["path"]
        second = self._link()["path"]
        self.assertEqual(self._read(first)[0], 404)
        self.assertEqual(self._read(second)[0], 200)
        self._as(self.admin)
        self.assertIsNotNone(self.client.get(self.url).json()["created_at"])
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertEqual(self._read(second)[0], 404)
        self.assertEqual(self._read("/api/oncall/calendar.ics")[0], 404)

    def test_the_key_is_not_kept(self):
        path = self._link()["path"]
        self.assertNotIn(OnCallFeed.objects.get().key_hash, path)

    def test_it_ends_with_the_right_to_see_the_team(self):
        self.assertEqual((self._as(self._user("dan")), self.client.post(self.url).status_code)[1],
                         403)
        user = self._user("eve", ["oncallteam"])
        path = self._link(user)["path"]
        self.assertEqual(self._read(path)[0], 200)
        perm = user.object_permissions.get()
        perm.enabled = False
        perm.save()
        self.assertEqual(self._read(path)[0], 404)
        perm.enabled = True
        perm.save()
        user.is_active = False
        user.save()
        self.assertEqual(self._read(path)[0], 404)

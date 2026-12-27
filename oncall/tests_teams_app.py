"""On-call in Microsoft Teams: mentions, the button, and shift changes."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from api.contact_people import contact_for_user
from core.models import DeploymentSettings
from monitoring import notify
from monitoring.models import NotificationChannel

from .models import OnCallShiftPost, OnCallTeam
from .teams_app import post_shift_changes
from .tests import TEAMS
from .tests_alerting import CHANNELS, _Alerting

HOUR = timedelta(hours=1)


class _Teams(_Alerting):
    def setUp(self):
        super().setUp()
        self.channel.delete()
        dep = DeploymentSettings.load()
        dep.public_base_url = "https://danbyte.example.com"
        dep.save()
        self.sent = []
        patch = mock.patch("monitoring.notify._post",
                           side_effect=lambda url, json, **kw: self.sent.append(json))
        self.post = patch.start()
        self.addCleanup(patch.stop)
        r = self.client.post(CHANNELS, {
            "name": "Ops", "kind": "teams", "config": {"url": "https://hook.example.com/x"},
            "oncall_team_ids": [self.team["id"]], "oncall_shift_changes": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.teams = NotificationChannel.objects.get(pk=r.json()["id"])

    def _card(self):
        card = self.sent[-1]["attachments"][0]["content"]
        said = " ".join(b["text"] for b in card["body"])
        who = [e["mentioned"]["id"] for e in card.get("msteams", {}).get("entities", [])]
        for e in card.get("msteams", {}).get("entities", []):
            self.assertIn(e["text"], said)
        return said, who, {a["title"]: a["url"] for a in card.get("actions", [])}


class MentionTests(_Teams):
    def test_who_is_on_call_and_a_button_to_acknowledge(self):
        alert = self._alert()
        notify.notify_alert(alert, "firing")
        said, who, buttons = self._card()
        self.assertIn("On call: <at>Ann</at> (Network)", said)
        self.assertEqual(who, ["ann@example.com"])
        self.assertEqual(list(buttons), ["Acknowledge", "View in Danbyte"])
        self.assertEqual(buttons["Acknowledge"],
                         f"https://danbyte.example.com/alerts?ack_ids={alert.pk}")
        self._resolve(alert)
        said, who, buttons = self._card()
        self.assertEqual((who, list(buttons)), ([], ["View in Danbyte"]))

    def test_a_name_is_no_link(self):
        self.ann.name = "Ann [here](https://evil.example)</at>"
        self.ann.save()
        OnCallTeam.objects.update(name="[Net](https://evil.example)")
        notify.notify_alert(self._alert(), "firing")
        said = self._card()[0].split("On call:")[1]
        self.assertNotIn("](", said)
        self.assertEqual(said.count("</at>"), 1)

    def test_the_address_somebody_filled_in(self):
        user = self._user("cas")
        contact, _ = contact_for_user(self.tenant, user)
        self._shift(self.team, contact, self.now, self.now + HOUR)
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._card()[1], ["cas@example.com"])
        self._as(user)
        put = lambda v: self.client.put(  # noqa: E731
            "/api/me/prefs/", {"teams_address": v}, format="json").status_code
        self.assertEqual(put("nonsense"), 400)
        self.assertEqual(put("cas@corp.example"), 200)
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._card()[1], ["cas@corp.example"])

    def test_one_message_for_many(self):
        alerts = [self._alert() for _ in range(3)]
        notify.notify_alert_group(self.tenant.pk, alerts, "firing")
        _, who, buttons = self._card()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(who, ["ann@example.com"])
        ids = buttons["Acknowledge"].split("ack_ids=")[1]
        r = self.client.get(f"/api/monitoring/alerts/?status=all&ids={ids}")
        self.assertEqual(len(r.json()["results"]), 3)
        r = self.client.get(f"/api/monitoring/alerts/?ids={alerts[0].pk}")
        self.assertEqual([a["id"] for a in r.json()["results"]], [str(alerts[0].pk)])
        self.assertEqual(self.client.get("/api/monitoring/alerts/?ids=x").status_code, 400)

    def test_the_fallback_or_nobody(self):
        self._off("fallback")
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._card()[1], ["noc@example.com"])
        self._off("wait")
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._card()[1], [])

    def test_two_teams(self):
        two = self._team(name="Servers", rotations=[{
            **self._body()["rotations"][0], "member_ids": [str(self.bob.pk)]}])
        self.teams.oncall_teams.add(two["id"])
        notify.notify_alert(self._alert(), "firing")
        said, who, _ = self._card()
        self.assertEqual(set(who), {"ann@example.com", "bob@example.com"})
        self.assertIn("<at>Bob</at> (Servers)", said)

    def test_only_for_teams_and_email(self):
        r = self.client.patch(f"{CHANNELS}{self.teams.pk}/", {
            "kind": "slack", "config": {"url": "https://hook.example.com/x"}}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["oncall_teams"], r.json()["oncall_shift_changes"]), ([], False))
        for more in ({"oncall_team_ids": [self.team["id"]]}, {"oncall_shift_changes": True}):
            r = self.client.patch(f"{CHANNELS}{self.teams.pk}/", more, format="json")
            self.assertEqual(r.status_code, 400)


class ShiftChangeTests(_Teams):
    def _at(self, after):
        self.sent.clear()
        post_shift_changes(self.now + after)
        return len(self.sent)

    def test_once_for_each_change(self):
        self._at(timedelta(0))  # the team was just made
        self._shift(self.team, self.bob, self.now + 10 * HOUR, self.now + 12 * HOUR)
        self.assertEqual(self._at(9 * HOUR), 0)
        self.assertEqual(self._at(10 * HOUR + timedelta(minutes=1)), 1)
        said, who, buttons = self._card()
        self.assertIn("The on-call shift of Network changed", said)
        self.assertIn("Before this it was Ann", said)
        self.assertEqual((who, list(buttons)), (["bob@example.com"], ["Open On-call"]))
        self.assertEqual(self._at(10 * HOUR + timedelta(minutes=2)), 0)
        self.assertEqual(self._at(12 * HOUR + timedelta(minutes=1)), 1)
        self.assertEqual(self._card()[1], ["ann@example.com"])

    def test_when_nobody_takes_over(self):
        self._shift(self.team, self.bob, self.now, self.now + 2 * HOUR)
        self.client.patch(f"{TEAMS}{self.team['id']}/", {"rotations": []}, format="json")
        self.assertEqual(self._at(2 * HOUR + timedelta(minutes=1)), 1)
        said, who, _ = self._card()
        self.assertIn("Nobody is on call for Network now. Contact NOC.", said)
        self.assertEqual(who, [])

    def test_only_when_asked_for(self):
        self._shift(self.team, self.bob, timezone.now(), self.now + 2 * HOUR)
        NotificationChannel.objects.update(oncall_shift_changes=False)
        self.assertEqual(self._at(timedelta(minutes=5)), 0)

    def test_one_that_fails_is_tried_again(self):
        self._shift(self.team, self.bob, self.now + 2 * HOUR, self.now + 4 * HOUR)
        self.post.side_effect = OSError("away")
        with self.assertLogs("oncall.teams", "ERROR"):
            self._at(2 * HOUR + timedelta(minutes=1))
        self.assertFalse(OnCallShiftPost.objects.filter(shift_at__gt=self.now + HOUR).exists())

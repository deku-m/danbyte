"""Alerts to the person on call: who gets them, when, and why."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.core import mail
from django.utils import timezone

from api.contact_people import contact_for_user
from api.models import IPAddress, Prefix
from api.test_utils import status_for
from audit.models import ChangeLogEntry
from core.models import DeploymentSettings
from core.tenant_delete import force_delete_tenant
from monitoring import notify
from monitoring.escalation import run_alert_maintenance
from monitoring.models import Alert, NotificationChannel

from .models import OnCallNotice, OnCallTeam
from .tests import TEAMS, _Base

CHANNELS = "/api/monitoring/channels/"


class _Alerting(_Base):
    def setUp(self):
        super().setUp()
        dep = DeploymentSettings.load()
        dep.email_enabled = True
        dep.save()
        self.prefix = Prefix.objects.create(
            tenant=self.tenant, cidr="10.0.0.0/24", status=status_for(self.tenant, "container"))
        self.team = self._team()
        self.channel = self._channel()
        self.count = 0

    def _channel(self, teams=None, recipients=("list@example.com",), **kw):
        r = self.client.post(CHANNELS, {
            "name": "On-call mail", "kind": "email", "config": {"recipients": list(recipients)},
            "oncall_team_ids": [t["id"] for t in (teams or [self.team])], **kw}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return NotificationChannel.objects.get(pk=r.json()["id"])

    def _alert(self, **kw):
        self.count += 1
        ip = IPAddress.objects.create(
            tenant=self.tenant, ip_address=f"10.0.0.{self.count}", prefix=self.prefix)
        return Alert.objects.create(**{
            "tenant": self.tenant, "target_ip": ip, "kind": "icmp", "severity": "critical",
            "check_status": "down", "dedup_key": f"k{self.count}", **kw})

    def _resolve(self, alert):
        alert.status, alert.resolved_at = "resolved", timezone.now()
        alert.save()
        notify.notify_alert(alert, "resolved")

    def _got(self) -> list[str]:
        """Who was mailed since the last time."""
        to = sorted(a for m in mail.outbox for a in m.to)
        self.last = list(mail.outbox)
        mail.outbox.clear()
        return to

    def _off(self, how):
        """Only on call on a day that isn't today or a neighbour of it."""
        day = (timezone.now() + timedelta(days=3)).weekday()
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", {
            "hours_days": [day], "hours_from": "08:00", "hours_to": "18:00",
            "off_hours_alerts": how}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def _on(self):
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", {"hours_days": []}, format="json")
        self.assertEqual(r.status_code, 200, r.content)


class WhoTests(_Alerting):
    def test_the_person_on_call_and_the_listed_addresses(self):
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["ann@example.com", "list@example.com"])
        said = {m.to[0]: m.body for m in self.last}
        self.assertIn("you are on call for Network", said["ann@example.com"])
        self.assertIn("On-call mail", said["ann@example.com"])
        self.assertNotIn("on call for", said["list@example.com"])
        row = OnCallNotice.objects.get()
        self.assertEqual((row.contact, row.reason, row.event), (self.ann, "on", "firing"))

    def test_one_mail_for_somebody_who_is_also_listed(self):
        self.channel.config = {"recipients": ["ANN@example.com"]}
        self.channel.save()
        second = self._team(name="Servers")
        self.channel.oncall_teams.add(second["id"])
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["ann@example.com"])
        self.assertIn("on call for Network and you are on call for Servers", self.last[0].body)
        self.assertEqual(OnCallNotice.objects.count(), 2)

    def test_the_fallback(self):
        r = self.client.patch(f"{TEAMS}{self.team['id']}/", {"rotation": None}, format="json")
        self.assertEqual(r.status_code, 200)
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["list@example.com", "noc@example.com"])
        self.assertIn("nobody is on call for Network and you are its fallback",
                      "".join(m.body for m in self.last))

    def test_without_an_address_the_fallback(self):
        self.ann.email = ""
        self.ann.save()
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["list@example.com", "noc@example.com"])
        self.assertIn("can't be mailed", "".join(m.body for m in self.last))

    def test_an_account_without_access_to_the_tenant_gets_nothing(self):
        user = self._user("eva")
        contact, _ = contact_for_user(self.tenant, user)
        self._shift(self.team, contact, self.now, self.now + timedelta(days=1), is_cover=True)
        notify.notify_alert(self._alert(), "firing")
        self.assertIn("eva@example.com", self._got())
        user.profile.tenants.clear()
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["list@example.com", "noc@example.com"])

    def test_a_fallback_whose_account_is_gone_gets_nothing(self):
        user = self._user("cas")
        contact, _ = contact_for_user(self.tenant, user)
        self.client.patch(f"{TEAMS}{self.team['id']}/",
                          {"rotation": None, "fallback_id": str(contact.pk)}, format="json")
        user.is_active = False
        user.save()
        with self.assertLogs("oncall.alerting", "WARNING"):
            notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["list@example.com"])

    def test_the_filters_of_the_channel_count(self):
        notify.notify_alert(self._alert(severity="info"), "firing")
        self.assertEqual(len(self._got()), 2)
        self.channel.min_severity = "critical"
        self.channel.save()
        notify.notify_alert(self._alert(severity="info"), "firing")
        self.assertEqual(self._got(), [])

    def test_after_a_handover(self):
        """Reminders go to who is on call now; the end to everybody told."""
        alert = self._alert()
        notify.notify_alert(alert, "firing")
        self._got()
        self._shift(self.team, self.bob, self.now, self.now + timedelta(days=1), is_cover=True)
        notify.notify_alert(alert, "reminder")
        self.assertEqual(self._got(), ["bob@example.com", "list@example.com"])
        self._resolve(alert)
        self.assertEqual(self._got(), ["ann@example.com", "bob@example.com", "list@example.com"])

    def test_a_burst_is_one_mail(self):
        alerts = [self._alert(), self._alert()]
        notify.notify_alert_group(self.tenant.pk, alerts, "firing")
        self.assertEqual(self._got(), ["ann@example.com", "list@example.com"])
        self.assertEqual(OnCallNotice.objects.count(), 2)

    def test_other_messages_and_the_test(self):
        notify.notify_event(self.tenant.pk, "Nearly full", "10.0.0.0/24", {})
        self.assertEqual(self._got(), ["ann@example.com", "list@example.com"])
        notify.send_test(self.channel)
        self.assertEqual(self._got(), ["ann@example.com", "list@example.com"])
        self.assertFalse(OnCallNotice.objects.exists())

    def test_one_address_that_fails_does_not_stop_the_other(self):
        real = notify.build_email_connection

        def conn(dep):
            c = real(dep)
            send = c.send_messages

            def only_ann(messages):
                if messages[0].to != ["ann@example.com"]:
                    raise OSError("refused")
                return send(messages)
            c.send_messages = only_ann
            return c

        with mock.patch("monitoring.notify.build_email_connection", conn), \
                self.assertRaises(OSError):
            notify.send_test(self.channel)
        self.assertEqual(self._got(), ["ann@example.com"])


class OffHoursTests(_Alerting):
    def test_to_the_fallback(self):
        self._off("fallback")
        notify.notify_alert(self._alert(), "firing")
        self.assertEqual(self._got(), ["list@example.com", "noc@example.com"])
        self.assertIn("outside the on-call hours of Network", "".join(m.body for m in self.last))

    def test_waiting(self):
        self._off("wait")
        first, second, fixed, taken = (self._alert() for _ in range(4))
        for a in (first, second, fixed, taken):
            notify.notify_alert(a, "firing")
        notify.notify_alert(first, "reminder")
        self.assertEqual(set(self._got()), {"list@example.com"})
        self.assertEqual(OnCallNotice.objects.filter(waiting=True).count(), 4)
        # Resolved before anybody of the team knew.
        self._resolve(fixed)
        self.assertEqual(self._got(), ["list@example.com"])
        taken.acknowledged_at = timezone.now()
        taken.save()

        run_alert_maintenance()
        self.assertEqual(self._got(), [])
        self._on()
        run_alert_maintenance()
        self.assertEqual(self._got(), ["ann@example.com"])
        body = self.last[0].body
        self.assertIn("It waited until the on-call hours began", body)
        for a, there in ((first, True), (second, True), (fixed, False), (taken, False)):
            self.assertEqual(f"{a.target_ip.ip_address}" in body, there)
        run_alert_maintenance()
        self.assertEqual(self._got(), [])
        self.assertFalse(OnCallNotice.objects.filter(waiting=True).exists())
        self._resolve(first)
        self.assertEqual(self._got(), ["ann@example.com", "list@example.com"])

    def test_a_mail_that_fails_is_tried_again(self):
        self._off("wait")
        notify.notify_alert(self._alert(), "firing")
        self._got()
        self._on()
        with mock.patch("monitoring.notify.build_email_connection", side_effect=OSError("down")):
            run_alert_maintenance()
        self.assertEqual(self._got(), [])
        run_alert_maintenance()
        self.assertEqual(self._got(), ["ann@example.com"])

    def test_a_channel_that_left_the_team(self):
        self._off("wait")
        notify.notify_alert(self._alert(), "firing")
        self._got()
        self.channel.oncall_teams.clear()
        run_alert_maintenance()
        self.assertEqual(self._got(), [])
        self.assertFalse(OnCallNotice.objects.exists())

    def test_no_alert_goes_to_who_is_next(self):
        self._off("wait")
        notify.notify_event(self.tenant.pk, "Backup failed", "", {})
        got = self._got()
        self.assertEqual(len(got), 2)
        self.assertNotIn("noc@example.com", got)
        self.assertIn("next on call for Network", "".join(m.body for m in self.last))


class ChannelTests(_Alerting):
    def _refused(self, field, **kw):
        r = self.client.post(CHANNELS, {"name": "X", "kind": "email", "config": {}, **kw},
                             format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn(field, r.json())

    def test_what_a_channel_accepts(self):
        self._channel(name="Only on-call", recipients=())
        self._refused("config")
        self._refused("oncall_team_ids", kind="webhook", config={"url": "https://x.test/h"},
                      oncall_team_ids=[self.team["id"]])
        self.noc.email = ""
        self.noc.save()
        self._refused("oncall_team_ids", oncall_team_ids=[self.team["id"]])
        theirs = OnCallTeam.objects.create(
            tenant=self.other, name="Theirs", time_zone="UTC",
            fallback=self.other.contacts.create(name="T", email="t@example.com"))
        self._refused("oncall_team_ids", oncall_team_ids=[str(theirs.pk)])

    def test_changes_are_logged_and_read_back(self):
        url = f"{CHANNELS}{self.channel.pk}/"
        self.assertEqual([t["name"] for t in self.client.get(url).json()["oncall_teams"]],
                         ["Network"])
        # Left out, they stay.
        self.client.patch(url, {"name": "Renamed"}, format="json")
        self.assertEqual(self.channel.oncall_teams.count(), 1)
        self.client.patch(url, {"kind": "slack", "config": {"url": "https://x.test/h"}},
                          format="json")
        self.assertEqual(self.channel.oncall_teams.count(), 0)
        log = ChangeLogEntry.objects.filter(changes__has_key="oncall_teams").latest("timestamp")
        self.assertEqual(log.changes["oncall_teams"], {"old": "Network", "new": None})

    def test_a_team_in_use(self):
        url = f"{TEAMS}{self.team['id']}/"
        r = self.client.delete(url)
        self.assertEqual(r.status_code, 400)
        self.assertIn("On-call mail", r.json()["detail"][0] if isinstance(
            r.json()["detail"], list) else r.json()["detail"])
        silent = self.noc.__class__.objects.create(tenant=self.tenant, name="Silent")
        r = self.client.patch(url, {"fallback_id": str(silent.pk)}, format="json")
        self.assertIn("fallback_id", r.json())
        self.channel.delete()
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_a_user_sees_why(self):
        user = self._user("dee")
        contact, _ = contact_for_user(self.tenant, user)
        self._as(user)
        self.assertEqual(self.client.get("/api/monitoring/notifications/me/").json()["subscriptions"], [])
        self._as(self.admin)
        self.client.patch(f"{TEAMS}{self.team['id']}/", {"fallback_id": str(contact.pk)},
                          format="json")
        self._as(user)
        [row] = self.client.get("/api/monitoring/notifications/me/").json()["subscriptions"]
        self.assertEqual((row["source"], row["can_unsubscribe"]), ("oncall:Network", False))

    def test_the_tenant_can_go(self):
        notify.notify_alert(self._alert(), "firing")
        force_delete_tenant(self.tenant)
        self.assertFalse(OnCallNotice.objects.exists())

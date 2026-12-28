"""A new backup by Oxidized before a software upgrade (#395)."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from integrations import upgrade_backup as B
from integrations.models import IntegrationSettings, UpgradeDevice
from integrations.tests_upgrade_checks import _Seen
from integrations.tests_upgrades import URL, _Base
from oxidized.client import OxidizedUnreachable
from oxidized.models import OxidizedConnection, OxidizedNodeLink

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
OLD, NEW = "2026-10-01 10:00:00 UTC", "2026-10-02 10:00:00 UTC"


class _Ox:
    """``self.node``: ``(time, status)`` of every node in Oxidized's list."""

    def setUp(self):
        super().setUp()
        cache.clear()
        IntegrationSettings.objects.update(oxidized_enabled=True)
        self.conn = OxidizedConnection.objects.create(
            tenant=self.tenant, name="ox", url="http://ox.example")
        for d in self.devs[:2]:
            OxidizedNodeLink.objects.create(
                tenant=self.tenant, connection=self.conn, device=d, full_name=f"g/{d.name}",
                node_name=d.name, node_group="g", matched_by="name")
        self.node, self.asked = (OLD, "success"), []
        for name, what in (("nodes", self.nodes), ("next", self.next_)):
            p = mock.patch(f"oxidized.client.OxidizedClient.{name}", side_effect=what)
            p.start()
            self.addCleanup(p.stop)

    def nodes(self):
        if isinstance(self.node, Exception):
            raise self.node
        return [{"name": d.name, "full_name": f"g/{d.name}", "group": "g",
                 "time": self.node[0], "status": self.node[1]} for d in self.devs[:2]]

    def next_(self, name, group="", **kw):
        self.asked.append((name, group, kw["user"]))
        self.node = ("never", "never")

    def later(self, job):
        """A minute on."""
        cache.clear()
        for row in UpgradeDevice.objects.filter(phase="before", status="running"):
            row.backup["looked"] = (timezone.now() - timedelta(minutes=1)).isoformat()
            row.save()
        self.tick(job)
        return job.devices.order_by("position").first()


@override_settings(CACHES=LOCMEM)
class Backup(_Ox, _Base):
    def begin(self, **kw):
        return self.go(self.devs[:1], backup_config=True, check_devices=False, **kw)

    def test_installs_only_after_a_new_one(self):
        job = self.begin()
        self.assertEqual((self.asked, self.launch), ([("sw0", "g", "maker")], []))
        r = self.client.get(f"{URL}{job.pk}/").json()["devices"][0]
        self.assertEqual(r["phase_display"], "Backing up the config")
        self.assertEqual([(s["key"], s["state"]) for s in r["steps"]][:2],
                         [("backup", "busy"), ("copy", "waiting")])
        self.later(job)
        self.assertEqual(self.launch, [])
        self.node = (OLD, "success")  # not a new one
        self.later(job)
        self.assertEqual(self.launch, [])
        self.node = (NEW, "success")
        row = self.later(job)
        self.assertEqual((row.phase, len(self.launch), len(self.asked)), ("install", 1, 1))
        self.assertEqual(row.backup["at"][:10], "2026-10-02")
        self.end(job)
        self.assertEqual(job.status, "succeeded")

    def test_not_looked_for_all_the_time(self):
        job = self.begin()
        with mock.patch.object(B, "fetch") as fetch:
            self.tick(job)
        fetch.assert_not_called()

    def test_none_in_time(self):
        job = self.begin()
        self.node = (NEW, "no_connection")
        row = self.later(job)
        self.assertEqual(row.status, "running")
        UpgradeDevice.objects.update(started_at=timezone.now() - timedelta(minutes=16))
        row = self.later(job)
        self.assertEqual((row.status, self.launch), ("failed", []))
        self.assertIn("nothing was installed. Oxidized said: no_connection.", row.detail)
        self.act(job, "retry")
        self.node = ("2026-10-02 10:20:00 UTC", "success")
        self.later(job)
        self.assertEqual((len(self.launch), len(self.asked)), (1, 2))

    def test_oxidized_is_away_for_a_while(self):
        self.node = OxidizedUnreachable("refused")
        job = self.begin()
        self.assertEqual((job.status, self.asked), ("running", []))
        self.node = (OLD, "success")
        self.later(job)
        self.assertEqual(len(self.asked), 1)
        self.node = (NEW, "success")
        self.later(job)
        self.assertEqual(len(self.launch), 1)

    def test_every_device_must_be_in_it(self):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(self.devs[:3], backup_config=True), format="json")
        self.assertEqual((r.status_code, list(r.json())), (400, ["backup_config"]))
        self.assertIn("sw2", str(r.json()))
        OxidizedNodeLink.objects.update(proposed=True)
        r = self.client.post(URL, self.body(self.devs[:1], backup_config=True), format="json")
        self.assertEqual(r.status_code, 400)
        IntegrationSettings.objects.update(oxidized_enabled=False)
        r = self.client.post(URL, self.body(self.devs[:1], backup_config=True), format="json")
        self.assertIn("turned off", str(r.json()))

    def test_gone_from_oxidized_meanwhile(self):
        job = self.make(self.devs[:1], backup_config=True, check_devices=False)
        self.act(job, "approve", self.boss)
        OxidizedNodeLink.objects.all().delete()
        self.act(job, "start")
        self.assertEqual((job.status, self.launch), ("failed", []))
        self.assertIn("doesn't have this device", job.devices.get().detail)

    def test_pause_stops_it(self):
        job = self.begin()
        self.act(job, "pause")
        self.node = (NEW, "success")
        self.later(job)
        self.assertEqual((job.status, self.rows(job), self.launch), ("paused", "p", []))


@override_settings(CACHES=LOCMEM)
class WithChecks(_Ox, _Seen):
    def test_both(self):
        job, row = self.one(backup_config=True)
        self.assertEqual((row.phase, self.launch), ("before", []))
        self.node = (NEW, "success")
        row = self.later(job)
        self.assertEqual((row.phase, len(self.launch)), ("install", 1))
        self.assertTrue(row.before["snmp"])

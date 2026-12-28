"""The checks before and after a software upgrade (#395): what holds a device
back, what must be as it was, and what is only said."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from api.models import Device, Interface, IPAddress, Prefix, Site
from integrations import upgrade_checks as C
from integrations.models import UpgradeDevice
from integrations.tests_pipelines import grant
from integrations.tests_upgrades import URL, _Base
from monitoring.models import (
    CheckState,
    CheckTemplate,
    DeviceSnmp,
    InterfaceLink,
    NetworkNeighbor,
)


class _Seen(_Base):
    """One device with a ping check, two ports with a link and a neighbour.
    ``self.now`` is what the device answers when it is asked."""

    checks = True

    def setUp(self):
        super().setUp()
        self.dev = self.devs[0]
        prefix = Prefix.objects.create(tenant=self.tenant, cidr="10.0.0.0/24")
        ip = IPAddress.objects.create(tenant=self.tenant, prefix=prefix, ip_address="10.0.0.1",
                                      assigned_device=self.dev)
        Device.objects.filter(pk=self.dev.pk).update(primary_ip=ip)
        ping = CheckTemplate.objects.create(tenant=self.tenant, name="Ping", kind="icmp")
        self.check = CheckState.objects.create(
            tenant=self.tenant, target_ip=ip, template=ping, kind="icmp", status="up",
            next_run=timezone.now(), last_checked=timezone.now())
        self.up1, self.up2 = (Interface.objects.create(device=self.dev, name=n)
                              for n in ("Gi1/0/1", "Gi1/0/2"))
        self.now = {"status": "up", "reachable": True, "descr": "1", "down": (), "gone": False}
        for name, what in (("_read_snmp", self.read),
                           ("_read_routing", lambda device: self.now.get("routing"))):
            p = mock.patch.object(C, name, side_effect=what)
            p.start()
            self.addCleanup(p.stop)

    def read(self, device):
        at, n = timezone.now(), self.now
        if n.get("silent"):
            return True
        CheckState.objects.filter(pk=self.check.pk).update(
            status=n["status"], last_checked=at, consecutive_fail=int(n["status"] != "up"))
        snmp, _ = DeviceSnmp.objects.get_or_create(device=device, defaults={"tenant": self.tenant})
        snmp.reachable, snmp.polled_at = n["reachable"], at
        if n["reachable"]:
            snmp.data = {"sys_descr": f"Cisco IOS Software [X], Version {n['descr']}"}
            for i in (self.up1, self.up2):
                InterfaceLink.objects.update_or_create(interface=i, defaults={
                    "tenant": self.tenant, "snmp": snmp, "host_id": device.pk, "name": i.name,
                    "up": i.name not in n["down"], "since": at})
            NetworkNeighbor.objects.update_or_create(
                polled_device=device, port_key="1", remote_key="a", defaults={
                    "tenant": self.tenant, "device": device, "port_name": "Gi1/0/1",
                    "name": "secret-core", "kind": "switch", "first_seen": at,
                    **({"gone_at": at} if n["gone"] else {"last_seen": at, "gone_at": None})})
        snmp.save()
        return True

    def one(self, **kw):
        job = self.go([self.dev], **kw)
        return job, job.devices.get()

    def cable(self, *ports):
        from api.models import Cable, CableTermination

        for i in ports:
            CableTermination.objects.create(
                cable=Cable.objects.create(tenant=self.tenant), end="A", interface=i)

    def again(self, job):
        UpgradeDevice.objects.update(probed_at=timezone.now() - timedelta(minutes=2))
        self.tick(job)
        return job.devices.get()

    def late(self, job):
        UpgradeDevice.objects.update(installed_at=timezone.now() - timedelta(hours=1))
        self.tick(job)
        return job.devices.get()


class Before(_Seen):
    def test_looks_then_installs(self):
        self.cable(self.up1)
        job, row = self.one()
        self.assertEqual((row.status, row.phase, len(self.launch)), ("running", "install", 1))
        self.assertEqual(row.before["checks"], [str(self.check.pk)])
        self.assertEqual(row.before["ports"], [str(self.up1.pk)])
        self.assertEqual(row.before["loose"], [str(self.up2.pk)])
        self.assertEqual(len(row.before["neighbors"]), 1)

    def test_down_is_left_alone(self):
        self.now |= {"status": "down", "reachable": False}
        job, row = self.one()
        self.assertEqual((job.status, row.status, self.launch), ("failed", "failed", []))
        self.assertIn("Nothing was installed", row.detail)

    def test_waits_for_the_reading_but_not_forever(self):
        self.now["silent"] = True
        job, row = self.one()
        self.assertEqual((row.phase, self.launch), ("before", []))
        self.tick(job)
        self.assertEqual(self.launch, [])
        # The check was up before it was asked: that says nothing about now.
        UpgradeDevice.objects.update(started_at=timezone.now() - timedelta(minutes=6))
        CheckState.objects.update(last_checked=timezone.now() - timedelta(minutes=7))
        self.tick(job)
        row = job.devices.get()
        self.assertEqual((row.status, self.launch), ("failed", []))
        self.assertIn("didn't answer SNMP", row.detail)

    def test_an_old_result_of_a_check_is_no_reading(self):
        self.now["silent"] = True
        job, _row = self.one()
        UpgradeDevice.objects.update(started_at=timezone.now() - timedelta(minutes=6), snmp=False)
        CheckState.objects.update(last_checked=timezone.now() - timedelta(minutes=7))
        self.tick(job)
        self.assertIn("no new result", job.devices.get().detail)
        self.assertEqual(self.launch, [])

    def test_pause_and_cancel_put_it_back(self):
        self.now["silent"] = True
        job, _ = self.one()
        self.act(job, "pause")
        row = job.devices.get()
        self.assertEqual((row.status, row.phase, row.attempt), ("pending", "", 0))
        self.act(job, "start")
        self.assertEqual(job.devices.get().phase, "before")
        self.act(job, "cancel")
        self.assertEqual((job.status, self.rows(job), self.launch), ("cancelled", "s", []))

    def test_asks_again_what_may_be_done(self):
        self.now["silent"] = True
        job, _ = self.one()
        self.image.status = "blocked"
        self.image.save()
        UpgradeDevice.objects.update(started_at=timezone.now() - timedelta(minutes=6))
        self.tick(job)
        self.assertEqual((self.rows(job), self.launch), ("f", []))

    def test_turned_off_meanwhile(self):
        self.now["silent"] = True
        job, _ = self.one()
        self.switch.upgrades_enabled = False
        self.switch.save()
        UpgradeDevice.objects.update(started_at=timezone.now() - timedelta(minutes=6))
        self.tick(job)
        self.assertEqual((job.status, self.rows(job), self.launch), ("paused", "p", []))

    def test_without_checks(self):
        self.now |= {"status": "down", "reachable": False}
        job, row = self.one(check_devices=False)
        self.assertEqual((row.phase, len(self.launch)), ("install", 1))
        self.end(job)
        self.assertEqual((job.status, job.devices.get().findings), ("succeeded", []))


class After(_Seen):
    def test_all_as_it_was(self):
        self.cable(self.up1)
        job, _ = self.one()
        self.now["descr"] = "2"
        self.end(job)
        row = job.devices.get()
        self.assertEqual((job.status, row.status), ("succeeded", "succeeded"), row.detail)
        self.assertIn("It reports 2.", row.detail)
        self.assertEqual({f["key"]: f["ok"] for f in row.findings},
                         {"version": True, "checks": True, "ports": True, "neighbors": True})

    def test_waits_until_it_is_back(self):
        job, _ = self.one()
        self.now |= {"status": "down", "reachable": False}
        self.end(job)
        row = job.devices.get()
        self.assertEqual((job.status, row.status, row.phase), ("running", "running", "after"))
        self.now |= {"status": "up", "reachable": True, "descr": "2"}
        self.assertEqual(self.again(job).status, "succeeded")

    def test_an_old_reading_says_nothing(self):
        job, _ = self.one()
        self.now["silent"] = True
        self.end(job)
        self.assertEqual(job.devices.get().status, "running")
        self.assertEqual(self.late(job).status, "failed")

    def test_each_thing_that_can_be_wrong(self):
        self.cable(self.up1)
        for wrong, text in (({"descr": "1"}, "reports 1, not 2"),
                            ({"status": "down"}, "check is not up again"),
                            ({"down": ("Gi1/0/1",)}, "cabled port is down"),
                            ({"gone": True}, "neighbour is not seen again")):
            with self.subTest(text):
                self.now = {"status": "up", "reachable": True, "descr": "1", "down": (),
                            "gone": False}
                job, _ = self.one()
                self.now |= {"descr": "2", **wrong}
                self.end(job)
                self.assertEqual(job.devices.get().status, "running")
                row = self.late(job)
                self.assertEqual((job.status, row.status), ("failed", "failed"))
                self.assertIn(text, row.detail)
                self.assertTrue(row.detail.startswith("Installed, but"))
                job.delete()

    def test_routing_neighbours(self):
        had = {"bgp": ["10.0.0.9", "2001:db8::9"], "ospf": ["10.0.0.8"]}
        self.now["routing"] = had
        job, row = self.one()
        self.assertEqual((row.before["bgp"], row.before["ospf"]), (had["bgp"], had["ospf"]))
        # Up again later than the device itself.
        self.now |= {"descr": "2", "routing": {"bgp": ["10.0.0.9"], "ospf": []}}
        self.end(job)
        row = job.devices.get()
        self.assertEqual(row.status, "running")
        found = {f["key"]: f for f in row.findings}
        self.assertEqual(found["bgp"]["names"], ["2001:db8::9"])
        self.assertIn("1 OSPF neighbour is not up again", found["ospf"]["text"])
        # A reading that failed is not the last one, nor a good one.
        self.now["routing"] = None
        UpgradeDevice.objects.update(routing={})
        row = self.again(job)
        self.assertIn("aren't read again yet",
                      {f["key"]: f for f in row.findings}["bgp"]["text"])
        # More than before is fine.
        self.now["routing"] = {"bgp": [*had["bgp"], "10.0.0.7"], "ospf": had["ospf"]}
        row = self.again(job)
        self.assertEqual(row.status, "succeeded", row.detail)
        self.assertIn("2 BGP neighbours are up again.", row.detail)

    def test_routing_neighbours_stay_away(self):
        self.now["routing"] = {"bgp": ["10.0.0.9"], "ospf": []}
        job, _ = self.one()
        self.now |= {"descr": "2", "routing": {"bgp": [], "ospf": []}}
        self.end(job)
        row = self.late(job)
        self.assertEqual(row.status, "failed")
        self.assertIn("1 BGP neighbour is not up again", row.detail)

    def test_a_loose_port_is_only_said(self):
        self.cable(self.up1)
        job, _ = self.one()
        self.now |= {"descr": "2", "down": ("Gi1/0/2",)}
        self.end(job)
        row = job.devices.get()
        self.assertEqual(row.status, "succeeded")
        self.assertIn("1 other port is down", row.detail)

    def test_retry_only_checks_what_is_installed(self):
        job, _ = self.one()
        self.now |= {"descr": "2", "status": "down"}
        self.end(job)
        self.late(job)
        self.now["status"] = "up"
        self.act(job, "retry")
        self.tick(job)
        self.assertEqual((job.status, len(self.launch)), ("succeeded", 1))

    def test_retry_installs_again_on_the_old_version(self):
        job, _ = self.one()
        self.end(job)
        self.late(job)
        self.act(job, "retry")
        self.assertEqual(len(self.launch), 2)

    def test_names_are_for_who_may_see_them(self):
        self.cable(self.up1)
        job, _ = self.one()
        self.now |= {"descr": "2", "down": ("Gi1/0/1",), "gone": True}
        self.end(job)
        self.late(job)
        names = lambda: [n for f in self.client.get(  # noqa: E731
            f"{URL}{job.pk}/").json()["devices"][0]["findings"] for n in f["names"]]
        self.assertEqual(names(), [])
        # The right for another site is not the right for this device.
        far = Site.objects.create(tenant=self.tenant, name="NYC")
        grant(self.maker, self.tenant, "interface", ["view"]).sites.add(far)
        self.assertEqual(names(), [])
        grant(self.maker, self.tenant, "interface", ["view"])
        self.assertEqual(sorted(names()), ["Gi1/0/1", "On Gi1/0/1"])
        self.assertNotIn("secret-core", self.client.get(f"{URL}{job.pk}/").content.decode())


class Reading(_Base):
    def test_one_without_monitoring_is_left_alone(self):
        job = self.go(self.devs[:1], check_devices=True)
        row = job.devices.get()
        self.assertEqual((row.status, self.launch), ("failed", []))
        self.assertIn("doesn't monitor this device", row.detail)

    def test_versions(self):
        for reported, wanted, same in (("17.9.5", "17.9.5", True), ("17.09.05", "17.9.5", True),
                                       ("17.9.5", "17.9", True), ("17.9.5", "17.9.5a", False),
                                       ("17.9.4a", "17.9.5", False)):
            self.assertEqual(C.same_version(reported, wanted), same, (reported, wanted))

"""Devices that back each other up aren't upgraded at the same time, and the
readiness check before an upgrade (#395)."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from api.models import (
    Cable,
    CableTermination,
    Device,
    DeviceDependency,
    FHRPGroup,
    FHRPGroupAssignment,
    Interface,
    IPAddress,
    Prefix,
    VirtualChassis,
)
from integrations import upgrade_pairs as P
from integrations import upgrade_ready as R
from integrations import upgrades as U
from integrations.models import DeployRun, UpgradeJob
from integrations.tests_upgrades import URL, _Base, _Resp
from monitoring.models import DeviceSnmp


class _Pairs(_Base):
    def peer(self, a, b, tenant=None):
        return DeviceDependency.objects.create(
            tenant=tenant or self.tenant, upstream=a, downstream=b, kind="peer")

    def partners(self, *devices):
        got = P.partners_of(self.tenant.pk, [d.pk for d in devices])
        names = {d.pk: d.name for d in Device.objects.all()}
        return {names[k]: sorted(names[p] for p in v) for k, v in got.items()}

    def down(self, device, reachable=False):
        DeviceSnmp.objects.update_or_create(device=device, defaults={
            "tenant": self.tenant, "reachable": reachable, "polled_at": timezone.now()})


class WhoBacksWhom(_Pairs):
    def test_nothing_known(self):
        self.assertEqual(self.partners(*self.devs), {})
        self.assertEqual(P.partners_of(self.tenant.pk, []), {})

    def test_gateway_group(self):
        a, b, c = self.devs[:3]
        for protocol, pair in (("vrrp3", (a, b)), ("anycast", (b, c))):
            g = FHRPGroup.objects.create(tenant=self.tenant, group_id=1, protocol=protocol,
                                         name=protocol)
            for d in pair:
                port, _ = Interface.objects.get_or_create(device=d, name=f"v{protocol}")
                FHRPGroupAssignment.objects.create(fhrp_group=g, interface=port)
        # The same anycast gateway is on every leaf: that is no pair.
        self.assertEqual(self.partners(a, b, c), {"sw0": ["sw1"], "sw1": ["sw0"]})
        self.assertEqual(self.partners(a), {"sw0": ["sw1"]})

    def test_peers_and_redundancy_groups(self):
        a, b, c, d, e = self.devs[:5]
        self.peer(a, b)
        for up, group in ((c, "core"), (d, "core"), (a, ""), (e, "other")):
            DeviceDependency.objects.create(
                tenant=self.tenant, upstream=up, downstream=self.devs[5], redundancy_group=group)
        self.assertEqual(self.partners(*self.devs), {
            "sw0": ["sw1"], "sw1": ["sw0"], "sw2": ["sw3"], "sw3": ["sw2"]})

    def test_a_lag_to_two_devices(self):
        a, b, low, other = self.devs[:4]
        lag = Interface.objects.create(device=low, name="Po1", type="lag")
        for n, d in enumerate((a, b)):
            self.cable(Interface.objects.create(device=low, name=f"e{n}", lag=lag),
                       Interface.objects.create(device=d, name="e1"))
        # Two cables without a LAG say nothing.
        for n, d in enumerate((a, other)):
            self.cable(Interface.objects.create(device=low, name=f"x{n}"),
                       Interface.objects.create(device=d, name="x1"))
        self.assertEqual(self.partners(a, b, low, other), {"sw0": ["sw1"], "sw1": ["sw0"]})

    def cable(self, x, y):
        c = Cable.objects.create(tenant=self.tenant)
        for end, i in (("A", x), ("B", y)):
            CableTermination.objects.create(cable=c, end=end, interface=i)

    def test_a_stack_is_its_master(self):
        a, a2, b = self.devs[:3]
        vc = VirtualChassis.objects.create(tenant=self.tenant, name="st", master=a)
        for n, d in enumerate((a, a2)):
            Device.objects.filter(pk=d.pk).update(virtual_chassis=vc, vc_position=n + 1)
        self.peer(a2, b)
        self.peer(a, a2)  # In one stack, so not each other's backup.
        self.assertEqual(self.partners(a, b), {"sw0": ["sw2"], "sw2": ["sw0"]})

    def test_not_of_another_tenant(self):
        foreign = Device.objects.create(tenant=self.other, name="f", device_type=self.dt)
        self.peer(self.devs[0], foreign, self.other)
        self.assertEqual(self.partners(self.devs[0]), {})


class NotTogether(_Pairs):
    def setUp(self):
        super().setUp()
        self.pair = self.devs[:2]
        self.peer(*self.pair)

    def go4(self, devices=None, **kw):
        return self.go(devices or self.devs[:3], **{
            "first_devices": 0, "batch_size": 5, "check_devices": False, **kw})

    def test_one_after_the_other(self):
        job = self.go4()
        self.assertEqual(self.rows(job), "rpr")
        self.assertEqual(job.devices.get(position=1).detail, P.WAITS)
        self.end(job)
        self.assertEqual(self.rows(job), "srs")
        self.assertEqual(job.devices.get(position=1).detail, "")
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("succeeded", "sss"))

    def test_turned_off(self):
        self.assertEqual(self.rows(self.go4(keep_pairs=False)), "rrr")

    def test_with_the_checks_before(self):
        with mock.patch("integrations.upgrade_checks.snapshot", return_value=({}, "")):
            self.assertEqual(self.rows(self.go4(check_devices=True)), "rpr")

    def test_over_two_upgrades(self):
        one = self.go4([self.pair[0]])
        two = self.go4([self.pair[1]])
        self.assertEqual((self.rows(one), self.rows(two), two.status), ("r", "p", "running"))
        self.tick(two)
        self.assertEqual(self.rows(two), "p")
        self.end(one)
        self.tick(two)
        self.assertEqual((self.rows(one), self.rows(two)), ("s", "r"))

    def test_not_after_the_other_failed(self):
        job = self.go4(max_failures=5)
        self.end(job, "failed")
        self.assertEqual(self.rows(job), "ffs")
        self.assertIn("failed in this upgrade", job.devices.get(position=1).detail)
        self.assertEqual(len(self.launch), 2)
        # Tried again, they are done one by one.
        self.act(job, "retry")
        self.assertEqual(self.rows(job), "rps")
        self.end(job)
        self.end(job)
        self.assertEqual(self.rows(job), "sss")

    def test_not_while_the_other_is_down(self):
        self.down(self.pair[0])
        job = self.go4([self.pair[1]])
        self.assertEqual((job.status, self.rows(job)), ("failed", "f"))
        self.assertIn("doesn't answer", job.devices.get().detail)
        self.assertEqual(self.launch, [])

    def test_the_other_was_just_upgraded(self):
        """Monitoring still says down: that is given the time of the checks."""
        job = self.go4()
        self.down(self.pair[0])
        self.end(job)
        self.assertEqual(self.rows(job), "sps")
        self.down(self.pair[0], True)
        self.tick(job)
        self.assertEqual(self.rows(job), "srs")

    def test_no_name_that_somebody_may_not_see(self):
        self.go4([self.pair[1]])
        self.as_(self.maker)
        job = UpgradeJob.objects.get()
        read = lambda: self.client.get(f"{URL}{job.pk}/").json()["devices"][0]["partners"]  # noqa: E731
        self.assertEqual([p["name"] for p in read()], ["sw0"])
        with mock.patch("integrations.upgrades_api._devices",
                        side_effect=lambda user, tenant, what: Device.objects.filter(
                            pk=self.pair[1].pk)):
            self.assertEqual(read(), [])


class Ready(_Pairs):
    def setUp(self):
        super().setUp()
        self.dev = self.devs[0]
        self.head = _Resp(200)
        self.head.headers, self.head.close = {}, lambda: None
        p = mock.patch("core.ssrf.safe_request", side_effect=lambda *a, **k: self.head)
        p.start()
        self.addCleanup(p.stop)
        type(self.image).objects.update(source_url="https://img.example/two.bin", size_bytes=10)

    def address(self, device):
        prefix, _ = Prefix.objects.get_or_create(tenant=self.tenant, cidr="10.0.0.0/24")
        ip = IPAddress.objects.create(tenant=self.tenant, prefix=prefix,
                                      ip_address=f"10.0.0.{self.devs.index(device) + 1}",
                                      assigned_device=device)
        Device.objects.filter(pk=device.pk).update(primary_ip=ip)

    def check(self, devices=None, **kw):
        job = self.make(devices or [self.dev], **kw)
        self.act(job, "ready")
        return job

    def found(self, job, n=0):
        return {f["key"]: f["ok"] for f in job.devices.get(position=n).ready}

    def test_what_danbyte_sees(self):
        self.address(self.dev)
        self.down(self.dev, True)
        job = self.check()
        self.assertEqual(self.found(job), {
            "device": True, "serial": None, "answers": True, "image": True, "back": None})
        row = job.devices.get()
        self.assertEqual((row.ready_state, row.status, job.status), ("done", "pending", "waiting"))
        self.assertEqual((self.launch, DeployRun.objects.count()), ([], 0))

    def test_what_is_wrong(self):
        self.peer(self.dev, self.devs[1])
        self.down(self.dev)
        self.down(self.devs[1])
        self.head.status_code = 404
        job = self.check()
        self.assertEqual(self.found(job), {
            "device": True, "address": False, "serial": None,
            "answers": False, "pair": False, "image": False,
            "back": None})

    def test_another_size_on_the_server(self):
        self.head.headers = {"Content-Length": "11"}
        self.assertIs(self.found(self.check())["image"], False)

    def test_a_server_that_danbyte_may_not_reach(self):
        with mock.patch("core.ssrf.safe_request", side_effect=ValueError("private")):
            self.assertIsNone(self.found(self.check())["image"])

    def test_an_attached_file(self):
        """A device can't sign in, so it gets a link that ends by itself."""
        from core.models import DeploymentSettings

        type(self.image).objects.update(source_url="", file="software-images/x")
        with mock.patch("django.core.files.storage.FileSystemStorage.exists", return_value=True):
            ds = DeploymentSettings.load()
            ds.public_base_url = "https://danbyte.example"
            ds.save()
            job = self.check()
            self.assertIs(self.found(job)["image"], True)
            # Taken away after the planning: the check says so.
            ds.public_base_url = ""
            ds.save()
            job.refresh_from_db()
            self.act(job, "ready")
            why = job.devices.get().ready[0]
            self.assertIs(why["ok"], False)
            self.assertIn("address of Danbyte is not set", why["text"])
            ds.public_base_url = "https://danbyte.example"
            ds.save()
            self.go([self.devs[1]], check_devices=False)
        self.assertRegex(self.launch[-1]["extra_vars"]["upgrade"]["image"]["source_url"],
                         r"^https://danbyte\.example/api/software-files/[\w-]{48}/two\.bin$")

    def test_the_runner_looks_too(self):
        self.address(self.dev)
        self.address(self.devs[1])
        job = self.check(self.devs[:3], ready_runner=True, batch_size=1)
        # Without an address the third isn't sent; one at a time.
        self.assertEqual([r.ready_state for r in job.devices.order_by("position")],
                         ["sent", "queued", "done"])
        sent = self.launch[0]["extra_vars"]
        self.assertEqual(sent["event"], "upgrade_check")
        self.assertEqual(sent["upgrade_check"]["version"], "2")
        self.assertEqual(sent["upgrade"], "mine")  # The target's own: no upgrade is sent.
        self.printed["1"] = ('"msg": "danbyte-ready: ok 9 GB is free"\n'
                             '"msg": "danbyte-ready: bad It is not in install mode"\n'
                             '"msg": "danbyte-ready: bad It is not in install mode"\n')
        self.end(job)
        row = job.devices.get(position=0)
        self.assertEqual([(f["ok"], f["text"]) for f in row.ready if f["key"] == "runner"],
                         [(True, "9 GB is free"), (False, "It is not in install mode")])
        self.end(job, "failed")
        self.assertIn("could not check it", job.devices.get(position=1).ready[-1]["text"])
        self.assertEqual((job.status, self.rows(job)), ("waiting", "ppp"))
        self.as_(self.maker)
        log = self.client.get(f"{URL}{job.pk}/log/?row={row.pk}&of=ready").json()
        self.assertIn("install mode", log["log"])

    def test_not_twice_and_only_with_the_right(self):
        self.address(self.dev)
        job = self.check(ready_runner=True)
        self.assertIn("already", str(self.act(job, "ready", code=403)))
        self.act(job, "ready", self.user("nobody"), code=403)

    def test_it_doesnt_undo_the_approval(self):
        job = self.make([self.dev])
        self.act(job, "approve", self.boss)
        self.act(job, "ready")
        self.assertEqual(job.status, "ready")
        self.act(job, "start")
        self.assertEqual(job.status, "running")

    def test_a_change_asks_for_another_look(self):
        job = self.check()
        self.assertTrue(job.devices.get().ready)
        self.as_(self.maker)
        r = self.client.patch(f"{URL}{job.pk}/", {"name": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(job.devices.get().ready_state, "")

    def test_by_itself_days_before(self):
        start = timezone.now() + timedelta(days=5)
        job = self.go([self.dev], ready_days=3, start_at=start.isoformat())
        self.tick(job)
        self.assertEqual((job.status, job.devices.get().ready_state), ("scheduled", ""))
        with mock.patch("integrations.upgrade_tell.tell") as tell, mock.patch(
                "django.utils.timezone.now", return_value=start - timedelta(days=2)):
            self.tick(job)
            self.assertEqual(job.devices.get().ready_state, "done")
            # No address: somebody hears of it, once.
            self.assertEqual(tell.call_count, 1)
            self.assertEqual(tell.call_args.args[1], "not_ready")
            self.tick(job)
            self.assertEqual(tell.call_count, 1)

    def test_cancelled_before_it_was_sent(self):
        for d in self.devs[:2]:
            self.address(d)
        job = self.check(self.devs[:2], ready_runner=True, batch_size=1)
        self.act(job, "cancel")
        self.end(job)
        self.assertEqual([r.ready_state for r in job.devices.order_by("position")], ["done", ""])
        self.assertEqual(len(self.launch), 1)

    def test_a_check_that_hangs_holds_no_install_up(self):
        self.address(self.dev)
        job = self.check(ready_runner=True)
        DeployRun.objects.update(status="failed")
        run = DeployRun(tenant=self.tenant, device_ids=[str(self.dev.pk)])
        self.assertEqual(U._still_busy(run), "")
        self.assertIsNone(R.is_ready([]))
        self.assertIs(job.devices.get().status == "pending", True)

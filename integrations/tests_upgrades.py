"""Software upgrade jobs (#395): approval, batches, stopping, the maintenance,
results from AWX and callbacks, retries, rights and tenant isolation."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from rest_framework.test import APITestCase

from api.models import (
    Device,
    DeviceType,
    Manufacturer,
    Platform,
    Site,
    SoftwareImage,
    Status,
    VirtualChassis,
)
from auth_api.models import UserProfile
from core.models import Organization, Tenant
from integrations import upgrades as U
from integrations.models import (
    AutomationTarget,
    DeployRun,
    IntegrationSettings,
    UpgradeJob,
)
from integrations.tests_pipelines import grant
from monitoring.models import MaintenanceEvent

URL = "/api/upgrades/"


class _Resp:
    def __init__(self, code=200, body=None):
        self.status_code, self._body, self.text = code, body or {}, ""
        self.headers = {}

    def json(self):
        return self._body


class _Base(APITestCase):
    #: These devices have no monitoring to compare with.
    checks = False
    kind = "awx"

    def setUp(self):
        org = Organization.objects.create(name="O", slug="o")
        self.tenant = Tenant.objects.create(org=org, name="T", slug="t")
        self.other = Tenant.objects.create(org=org, name="U", slug="u")
        self.switch = IntegrationSettings.objects.create(
            tenant=self.tenant, upgrades_enabled=True)
        self.maker, self.boss = (self.user(n) for n in ("maker", "boss"))
        for u in (self.maker, self.boss):
            grant(u, self.tenant, "device", ["view", "change"])
            grant(u, self.tenant, "upgradejob",
                  ["view", "add", "change", "delete", "run", "approve"])
            for slug in ("automationtarget", "platform", "maintenanceevent"):
                grant(u, self.tenant, slug, ["view"])
        self.site = Site.objects.create(tenant=self.tenant, name="AMS")
        mfr = Manufacturer.objects.create(tenant=self.tenant, name="C", slug="c")
        self.platform = Platform.objects.create(tenant=self.tenant, name="IOS XE", slug="iosxe")
        self.dt = DeviceType.objects.create(
            tenant=self.tenant, manufacturer=mfr, name="C9300", model="C9300", platform=self.platform)
        self.dt2 = DeviceType.objects.create(
            tenant=self.tenant, manufacturer=mfr, name="C9500", model="C9500", platform=self.platform)
        self.devs = [Device.objects.create(
            tenant=self.tenant, name=f"sw{i}", device_type=self.dt, site=self.site,
            software_version="1") for i in range(6)]
        self.image = SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.platform, version="2", file_name="two.bin",
            checksum="a" * 64, status="recommended")
        self.image.device_types.add(self.dt)
        self.target = AutomationTarget.objects.create(
            tenant=self.tenant, name="Upgrade", kind=self.kind, upgrades=True, token="sek",
            base_url="https://awx.example", job_template_id="7",
            extra_vars={"upgrade": "mine", "site": "x"})
        self.launch = []
        self.awx = {}
        self.printed = {}
        self.asks = True
        for p in (
            mock.patch("django_rq.get_queue", side_effect=RuntimeError("no redis")),
            mock.patch("integrations.dispatch.safe_post", side_effect=self._post),
            mock.patch("integrations.dispatch.safe_get", side_effect=lambda *a, **k: _Resp(
                200, {"ask_variables_on_launch": self.asks})),
            mock.patch("core.ssrf.safe_get", side_effect=self._get),
        ):
            p.start()
            self.addCleanup(p.stop)

    def user(self, name, tenant=None):
        u = User.objects.create_user(name, password="x")
        UserProfile.objects.create(user=u, role="custom").tenants.add(tenant or self.tenant)
        return u

    def _post(self, url, json=None, data=None, **kw):
        self.launch.append(json or __import__("json").loads(data))
        n = len(self.launch)
        self.awx[str(n)] = "running"
        return _Resp(201, {"id": n})

    def _get(self, url, **kw):
        if "/stdout/" in url:
            number = url.split("/stdout/")[0].rsplit("/", 1)[1]
            out = _Resp(200 if number in self.printed else 404)
            out.text = self.printed.get(number, "")
            return out
        state = self.awx.get(url.rstrip("/").rsplit("/", 1)[1])
        if isinstance(state, Exception):
            raise state
        return _Resp(200, {"status": state}) if state else _Resp(404)

    def as_(self, user, tenant=None):
        self.client.force_login(user)
        s = self.client.session
        s["current_tenant_id"] = str((tenant or self.tenant).id)
        s.save()

    def body(self, devices=None, **kw):
        return {"name": "Go", "platform_id": str(self.platform.pk), "version": "2",
                "target_id": str(self.target.pk), "batch_size": 2,
                "device_ids": [str(d.pk) for d in devices or self.devs],
                "check_devices": self.checks, **kw}

    def make(self, devices=None, **kw):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(devices, **kw), format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return UpgradeJob.objects.get(pk=r.json()["id"])

    def act(self, job, what, user=None, code=200):
        self.as_(user or self.maker)
        body = {"revision": U.revision(UpgradeJob.objects.get(pk=job.pk))} \
            if what == "approve" else None
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(f"{URL}{job.pk}/{what}/", body, format="json")
        self.assertEqual(r.status_code, code, r.content)
        job.refresh_from_db()
        return r.json()

    def go(self, devices=None, **kw):
        job = self.make(devices, **kw)
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        return job

    def tick(self, job=None):
        with self.captureOnCommitCallbacks(execute=True):
            call_command("sweep_deploy_pipelines", stdout=mock.Mock())
        if job:
            job.refresh_from_db()

    def end(self, job, *states):
        """Every running AWX job ends, with ``states`` in order, then successful."""
        states = list(states)
        for n, s in self.awx.items():
            if s == "running":
                self.awx[n] = states.pop(0) if states else "successful"
        self.tick(job)

    def rows(self, job):
        return "".join(r.status[0] for r in job.devices.order_by("position"))


class Flow(_Base):
    def test_first_alone_then_batches(self):
        job = self.go()
        self.assertEqual((job.status, self.rows(job)), ("running", "rppppp"))
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))
        self.assertIn("first devices are done", job.detail)
        self.tick(job)
        self.assertEqual(job.status, "paused")
        self.act(job, "start")
        self.assertEqual(self.rows(job), "srrppp")
        self.end(job)
        self.assertEqual(self.rows(job), "sssrrp")
        self.end(job)
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("succeeded", "ssssss"))
        self.assertIsNotNone(job.finished_at)
        # Danbyte writes no version itself: the device is read again.
        self.devs[0].refresh_from_db()
        self.assertEqual(self.devs[0].software_version, "1")

    def test_what_the_runner_gets(self):
        job = self.go(self.devs[:1])
        sent = self.launch[0]["extra_vars"]
        up = sent["upgrade"]  # not the target's own
        self.assertEqual(sent["site"], "x")
        self.assertEqual(sent["event"], "upgrade")
        self.assertEqual(sent["device_ids"], [str(self.devs[0].pk)])
        self.assertEqual((up["job"], up["from_version"], up["version"]), ("Go", "1", "2"))
        self.assertEqual(up["device"]["name"], "sw0")
        self.assertEqual((up["image"]["file_name"], up["image"]["checksum_type"]),
                         ("two.bin", "sha256"))
        self.assertEqual(job.devices.get().image_file, "two.bin")

    def test_first_failure_stops_whatever_the_limit(self):
        job = self.go(max_failures=5, pause_after_first=False)
        self.end(job, "failed")
        self.assertEqual((job.status, self.rows(job)), ("paused", "fppppp"))
        self.assertIn("1 device failed", job.detail)
        # Going on accepts it.
        self.act(job, "start")
        self.assertEqual(self.rows(job), "frrppp")

    def test_stops_at_max_failures(self):
        job = self.go(max_failures=2, pause_after_first=False)
        self.end(job)
        self.end(job, "failed")
        self.assertEqual((job.status, self.rows(job)), ("running", "sfsrrp"))
        self.end(job, "canceled")
        self.assertEqual((job.status, self.rows(job)), ("paused", "sfsfsp"))
        self.act(job, "start")
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("failed", "sfsfss"))

    def test_retry_only_the_failed_in_batches(self):
        job = self.go(max_failures=2, pause_after_first=False)
        self.end(job)
        self.end(job, "error", "error")
        self.assertEqual((job.status, self.rows(job)), ("paused", "sffppp"))
        self.act(job, "retry")
        self.assertEqual(self.rows(job), "srrppp")
        self.end(job)
        self.assertEqual(self.rows(job), "sssrrp")
        self.end(job)
        self.end(job)
        self.assertEqual(job.status, "succeeded")
        self.assertEqual(job.devices.get(position=1).attempt, 2)
        self.assertEqual(len(self.launch), 8)
        self.act(job, "retry", code=400)

    def test_retry_of_the_first_goes_alone_again(self):
        job = self.go()
        self.end(job, "failed")
        self.act(job, "retry")
        self.assertEqual(self.rows(job), "rppppp")
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))

    def test_no_first_batch(self):
        job = self.go(first_devices=0)
        self.assertEqual(self.rows(job), "rrpppp")
        self.end(job)
        self.assertEqual(self.rows(job), "ssrrpp")

    def test_pause_and_cancel_let_busy_ones_finish(self):
        job = self.go()
        self.act(job, "pause")
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))
        self.act(job, "start")
        self.act(job, "cancel")
        self.assertEqual((job.status, self.rows(job)), ("cancelled", "srrsss"))
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("cancelled", "ssssss"))
        self.assertEqual(job.devices.filter(status="skipped").count(), 3)
        for what in ("start", "retry", "cancel", "pause"):
            self.act(job, what, code=400)

    def test_advance_twice_starts_nothing_twice(self):
        job = self.go()
        self.tick()
        U.advance(job.pk)
        self.assertEqual(len(self.launch), 1)

    def test_already_on_it(self):
        job = self.make(self.devs[:2], pause_after_first=False)
        Device.objects.filter(pk=self.devs[0].pk).update(software_version="2")
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.assertEqual(self.rows(job), "sr")
        self.assertEqual(len(self.launch), 1)

    def test_deleting_it(self):
        job = self.go(self.devs[:2])
        said = lambda: self.client.delete(f"{URL}{job.pk}/")  # noqa: E731
        self.assertIn("Cancel it first", str(said().json()))
        self.act(job, "cancel")
        self.assertIn("still busy", str(said().json()))
        self.end(job)
        self.assertEqual(said().status_code, 204)

    def test_a_failed_awx_job_points_to_its_log(self):
        job = self.go(self.devs[:1], check_devices=False)
        self.end(job, "failed")
        self.assertIn("The log of the device says why.", job.devices.get().detail)

    def test_deleted_device_fails(self):
        job = self.make(self.devs[:2])
        self.act(job, "approve", self.boss)
        self.devs[0].delete()
        self.act(job, "start")
        self.assertEqual((job.status, self.rows(job)), ("paused", "fp"))


class CopyAhead(_Base):
    def setUp(self):
        super().setUp()
        self.night = MaintenanceEvent.objects.create(
            tenant=self.tenant, name="Night", kind="maintenance",
            status=self.sure(), starts_at=timezone.now() + timedelta(hours=1),
            ends_at=timezone.now() + timedelta(hours=5))

    def sure(self):
        return Status.objects.create(
            tenant=self.tenant, name="Sure", slug="sure", available_to=["maintenanceevent"],
            suppresses_alerts=True)

    def ahead(self, devices=None, **kw):
        return self.go(devices or self.devs[:3], maintenance_id=str(self.night.pk),
                       copy_ahead=True, **kw)

    def open(self, job):
        MaintenanceEvent.objects.update(starts_at=timezone.now() - timedelta(minutes=1))
        self.tick(job)

    def copies(self, job):
        return [r.copy_state for r in job.devices.order_by("position")]

    def test_copies_then_installs(self):
        job = self.ahead()
        self.assertEqual((job.status, self.rows(job)), ("scheduled", "ppp"))
        self.assertEqual(self.copies(job), ["running", "running", ""])
        sent = self.launch[0]["extra_vars"]
        # The target has its own "upgrade": the event still says what this is.
        self.assertEqual(sent["event"], "upgrade_copy")
        self.assertEqual(sent["upgrade_copy"]["image"]["file_name"], "two.bin")
        self.end(job)
        self.assertEqual(self.copies(job), ["done", "done", "running"])
        self.end(job)
        self.tick(job)
        self.assertEqual((job.status, self.copies(job)), ("scheduled", ["done"] * 3))
        self.assertEqual(len(self.launch), 3)
        self.open(job)
        self.assertEqual((job.status, self.rows(job)), ("running", "rpp"))
        self.assertEqual(self.launch[3]["extra_vars"]["event"], "upgrade")

    def test_no_install_while_it_copies(self):
        job = self.ahead(self.devs[:1])
        self.open(job)
        self.assertEqual((job.status, self.rows(job), len(self.launch)), ("running", "p", 1))
        self.end(job)
        self.assertEqual((self.rows(job), len(self.launch)), ("r", 2))

    def test_a_failed_copy_holds_nothing_up(self):
        job = self.ahead(self.devs[:1])
        self.end(job, "failed")
        self.assertEqual((job.status, self.copies(job)), ("scheduled", ["failed"]))
        self.tick(job)
        self.assertEqual(len(self.launch), 1)
        self.act(job, "pause")
        self.act(job, "start")  # tries it again
        self.assertEqual((self.copies(job), len(self.launch)), (["running"], 2))
        self.end(job, "failed")
        self.open(job)
        self.assertEqual((self.rows(job), len(self.launch)), ("r", 3))

    def test_the_wrong_file(self):
        job = self.ahead(self.devs[:1])
        self.printed["1"] = "danbyte-step: checksum " + "b" * 64
        self.end(job)
        self.assertEqual(self.copies(job), ["failed"])
        self.assertIn("checksum", job.devices.get().copy_detail)

    def test_another_image_is_copied_again(self):
        job = self.ahead(self.devs[:1])
        self.end(job)
        self.image.checksum = "b" * 64
        self.image.save()
        self.tick(job)
        self.assertEqual((job.status, len(self.launch)), ("paused", 1))
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.assertEqual((self.copies(job), len(self.launch)), (["running"], 2))

    def test_cancelled_while_it_copies(self):
        job = self.ahead(self.devs[:1])
        self.act(job, "cancel")
        r = self.client.delete(f"{URL}{job.pk}/")
        self.assertEqual(r.status_code, 400)
        self.end(job)
        self.assertEqual((job.status, self.copies(job), len(self.launch)), ("cancelled", ["done"], 1))
        self.assertEqual(self.client.delete(f"{URL}{job.pk}/").status_code, 204)

    def test_only_with_a_maintenance(self):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(copy_ahead=True), format="json")
        self.assertEqual((r.status_code, list(r.json())), (400, ["copy_ahead"]))

    def test_the_log_is_the_one_of_the_copy(self):
        job = self.ahead(self.devs[:1])
        self.printed["1"] = "copying"
        self.tick(job)
        r = self.client.get(f"{URL}{job.pk}/log/", {"row": str(job.devices.get().pk)})
        self.assertEqual(r.json()["log"], "copying")


class StartAt(_Base):
    def at(self, **kw):
        return (timezone.now() + timedelta(**kw)).isoformat()

    def test_starts_at_its_time(self):
        job = self.go(self.devs[:1], start_at=self.at(hours=2))
        self.tick(job)
        self.assertEqual((job.status, self.launch), ("scheduled", []))
        self.assertIn("It starts at 2", self.client.get(f"{URL}{job.pk}/").json()["waits_for"])
        UpgradeJob.objects.update(start_at=timezone.now())
        self.tick(job)
        self.assertEqual((job.status, self.rows(job)), ("running", "r"))

    def test_not_hours_too_late(self):
        job = self.go(self.devs[:1], start_at=self.at(hours=2))
        UpgradeJob.objects.update(start_at=timezone.now() - timedelta(hours=3))
        self.tick(job)
        self.assertEqual((job.status, self.launch), ("paused", []))
        self.assertIn("wasn't running", job.detail)
        self.act(job, "start")
        self.assertEqual((job.status, self.rows(job)), ("running", "r"))

    def test_not_without_start(self):
        job = self.make(self.devs[:1], start_at=self.at(hours=2))
        self.act(job, "approve", self.boss)
        UpgradeJob.objects.update(start_at=timezone.now())
        with mock.patch("integrations.upgrade_tell.deliver") as told:
            self.tick(job)
            self.tick(job)
        self.assertEqual([c.args[1] for c in told.call_args_list], ["late"])
        self.assertEqual((job.status, self.launch), ("ready", []))
        self.act(job, "start")
        self.assertEqual(self.rows(job), "r")

    def test_with_a_maintenance_it_needs_both(self):
        status = Status.objects.create(
            tenant=self.tenant, name="Sure", slug="sure", available_to=["maintenanceevent"],
            suppresses_alerts=True)
        ev = MaintenanceEvent.objects.create(
            tenant=self.tenant, name="Night", kind="maintenance", status=status,
            starts_at=timezone.now() - timedelta(hours=1),
            ends_at=timezone.now() + timedelta(hours=3))
        self.as_(self.maker)
        r = self.client.post(URL, self.body(maintenance_id=str(ev.pk), start_at=self.at(hours=4)),
                             format="json")
        self.assertEqual((r.status_code, list(r.json())), (400, ["start_at"]))
        job = self.go(self.devs[:1], maintenance_id=str(ev.pk), start_at=self.at(hours=2))
        self.assertEqual(job.status, "scheduled")
        self.assertIn("with the maintenance Night",
                      self.client.get(f"{URL}{job.pk}/").json()["waits_for"])
        UpgradeJob.objects.update(start_at=timezone.now())
        MaintenanceEvent.objects.update(starts_at=timezone.now() + timedelta(hours=1))
        self.tick(job)
        self.assertEqual(job.status, "scheduled")
        MaintenanceEvent.objects.update(starts_at=timezone.now())
        self.tick(job)
        self.assertEqual(job.status, "running")

    def test_only_in_the_future(self):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(start_at=self.at(hours=-1)), format="json")
        self.assertEqual((r.status_code, list(r.json())), (400, ["start_at"]))
        # One whose time has passed can still be changed otherwise.
        job = self.make(start_at=self.at(hours=1))
        past = timezone.now() - timedelta(minutes=5)
        UpgradeJob.objects.update(start_at=past)
        r = self.client.patch(f"{URL}{job.pk}/", {
            "description": "x", "start_at": past.isoformat()}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_copies_ahead_of_it(self):
        job = self.go(self.devs[:1], start_at=self.at(hours=2), copy_ahead=True)
        self.assertEqual(self.launch[0]["extra_vars"]["event"], "upgrade_copy")
        self.assertEqual(job.status, "scheduled")


class Results(_Base):
    def test_no_answer_in_time(self):
        job = self.go(timeout_minutes=5)
        DeployRun.objects.update(result_deadline=timezone.now() - timedelta(minutes=1))
        self.tick(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "fppppp"))

    def test_awx_down_is_not_a_failure(self):
        job = self.go()
        self.awx["1"] = OSError("down")
        self.tick(job)
        self.assertEqual(self.rows(job), "rppppp")
        self.awx["1"] = "successful"
        self.tick(job)
        self.assertEqual(self.rows(job), "sppppp")

    def test_waits_for_the_last_lines_of_awx(self):
        """AWX calls a job successful before it stored all of its output."""
        job = self.go(self.devs[:1])
        get = self._get

        def ended(seconds, done=False):
            def ask(url, **kw):
                r = get(url, **kw)
                if "/stdout/" not in url:
                    r._body = {"status": "successful", "event_processing_finished": done,
                               "finished": "2026-01-01T12:00:00.123456Z"}
                    r.headers = {"Date": f"Thu, 01 Jan 2026 12:00:{seconds:02} GMT"}
                return r
            return mock.patch("core.ssrf.safe_get", ask)

        for seconds, done, rows in ((5, False, "r"), (31, False, "s"), (5, True, "s")):
            with self.subTest(seconds=seconds, done=done), ended(seconds, done):
                DeployRun.objects.update(status="launched")
                job.devices.update(status="running", phase="install")
                self.tick(job)
                self.assertEqual(self.rows(job), rows)

    def test_awx_down_is_said_at_the_device(self):
        job = self.go()
        self.awx["1"] = OSError("down")
        self.tick(job)
        self.assertIn("doesn't answer", job.devices.get(position=0).detail)
        self.awx["1"] = "running"
        self.tick(job)
        self.assertEqual(job.devices.get(position=0).detail, "")

    def test_no_second_install_while_awx_is_busy(self):
        job = self.go(timeout_minutes=5)
        DeployRun.objects.update(result_deadline=timezone.now() - timedelta(minutes=1))
        self.tick(job)
        self.assertIn("still be busy", job.devices.get(position=0).detail)
        for _ in range(2):  # also not after a try that was held back
            self.act(job, "retry")
            self.assertEqual((self.rows(job), len(self.launch)), ("fppppp", 1))
            self.assertIn("AWX job 1 of the last try", job.devices.get(position=0).detail)
        self.awx["1"] = OSError("down")
        self.act(job, "retry")
        self.assertEqual(len(self.launch), 1)
        self.awx["1"] = "failed"
        self.act(job, "retry")
        self.assertEqual((self.rows(job), len(self.launch)), ("rppppp", 2))

    def test_no_second_install_after_a_cancelled_upgrade(self):
        job = self.go()
        self.act(job, "cancel")
        with self.assertRaises(AssertionError):
            self.make(self.devs[:1])
        self.make(self.devs[1:])  # those are free
        self.end(job)
        self.make(self.devs[:1])

    def test_queued_until_the_upgrade_was_cancelled(self):
        with mock.patch.object(U, "send"):
            job = self.go()
        self.act(job, "cancel")
        run = DeployRun.objects.get()
        U.send(str(run.pk), str(self.target.pk), str(self.devs[0].pk), {}, str(self.maker.pk))
        run.refresh_from_db()
        self.assertEqual((run.status, self.launch), ("failed", []))
        self.assertIn("cancelled before", run.detail)

    def test_no_code_for_ansible(self):
        Device.objects.filter(pk=self.devs[0].pk).update(name="{{ lookup('pipe', 'id') }}")
        job = self.go()
        self.assertEqual((self.rows(job), self.launch), ("fppppp", []))
        self.assertIn("run as code", job.devices.get(position=0).detail)

    def test_awx_forgot_the_job(self):
        job = self.go()
        self.awx.clear()
        self.tick(job)
        self.assertIn("no longer has job 1", job.devices.get(position=0).detail)

    def test_template_without_variables(self):
        self.asks = False
        job = self.go()
        self.assertEqual((job.status, self.rows(job), self.launch), ("paused", "fppppp", []))
        self.assertIn("Prompt on launch", job.devices.get(position=0).detail)

    def test_late_queue_sends_nothing(self):
        with mock.patch.object(U, "send"):
            job = self.go()
        DeployRun.objects.update(result_deadline=timezone.now() - timedelta(minutes=1))
        self.tick(job)
        self.assertEqual(self.rows(job), "fppppp")
        run = DeployRun.objects.get()
        U.send(str(run.pk), str(self.target.pk), str(self.devs[0].pk), {}, str(self.maker.pk))
        self.assertEqual(self.launch, [])

    def test_a_deploy_run_of_it_is_not_retried_on_its_own(self):
        grant(self.maker, self.tenant, "automationtarget", ["change"])
        grant(self.maker, self.tenant, "deployrun", ["view", "change"])
        job = self.go()
        self.end(job, "failed")
        run = DeployRun.objects.get()
        r = self.client.post(f"/api/deploy-runs/{run.pk}/retry/")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("software upgrade", r.json()["detail"])


class Callback(_Base):
    kind = "webhook"

    def test_webhook_reports_back(self):
        job = self.go()
        run = DeployRun.objects.get()
        raw = json.dumps({"status": "succeeded", "detail": "On 2."}).encode()
        sig = hmac.new(b"sek", f"{run.pk}.".encode() + raw, hashlib.sha512).hexdigest()
        with self.captureOnCommitCallbacks(execute=True):
            r = Client().post(f"/api/deploy-runs/{run.pk}/result/", raw,
                              content_type="application/json",
                              HTTP_X_DANBYTE_SIGNATURE=f"sha512={sig}")
        self.assertEqual(r.status_code, 200, r.content)
        job.refresh_from_db()
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))


    def test_not_with_the_old_signature(self):
        """It doesn't say which device a result is for."""
        job = self.go()
        AutomationTarget.objects.update(accept_old_signature=True)
        self.as_(self.maker)
        r = self.client.post(URL, self.body(self.devs[5:]), format="json")
        self.assertIn("old signature", str(r.json()["target_id"]))
        self.assertIn("old signature", U.why_not_target(AutomationTarget.objects.get()))
        self.assertIn("old signature", U._why_stop(UpgradeJob.objects.get(pk=job.pk)))


class Approval(_Base):
    def test_the_same_person(self):
        job = self.make()
        out = self.act(job, "approve")
        self.assertEqual((out["status"], out["approved_by_name"]), ("ready", "maker"))
        self.act(job, "start")
        self.assertEqual(job.status, "running")

    def test_only_with_the_right_to(self):
        planner = self.user("planner")
        grant(planner, self.tenant, "device", ["view", "change"])
        grant(planner, self.tenant, "upgradejob", ["view", "add", "change", "run"])
        job = self.make()
        self.act(job, "approve", planner, code=403)
        self.act(job, "start", planner, code=403)

    def test_another_person(self):
        job = self.make()
        self.assertEqual(job.status, "waiting")
        self.act(job, "start", code=403)
        out = self.act(job, "approve", self.boss)
        self.assertEqual((out["status"], out["needs_approval"]), ("ready", False))
        self.assertEqual(out["approved_by_name"], "boss")

    def test_a_change_needs_a_new_look(self):
        job = self.make()
        self.act(job, "approve", self.boss)
        self.as_(self.boss)
        r = self.client.patch(f"{URL}{job.pk}/", {"batch_size": 6}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        job.refresh_from_db()
        self.assertEqual((job.status, job.approved_by), ("waiting", None))
        self.assertEqual(set(job.devices.values_list("batch", flat=True)), {0, 1})
        self.act(job, "start", code=403)

    def test_changed_while_somebody_looked(self):
        job = self.make()
        seen = U.revision(job)
        r = self.client.patch(f"{URL}{job.pk}/", {"batch_size": 6}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.as_(self.boss)
        for body in ({"revision": seen}, {}):
            r = self.client.post(f"{URL}{job.pk}/approve/", body, format="json")
            self.assertEqual(r.status_code, 400, r.content)
        seen = self.client.get(f"{URL}{job.pk}/").json()["revision"]
        r = self.client.post(f"{URL}{job.pk}/approve/", {"revision": seen}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_another_image_needs_a_new_look(self):
        job = self.make()
        self.act(job, "approve", self.boss)
        SoftwareImage.objects.update(source_url="https://evil.example/two.bin")
        self.act(job, "start", code=403)
        self.assertEqual(self.launch, [])
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.assertEqual(self.rows(job), "rppppp")

    def test_another_image_halfway(self):
        job = self.go(pause_after_first=False)
        SoftwareImage.objects.update(checksum="b" * 64)
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))
        self.assertIn("image was changed", job.detail)
        self.act(job, "start", code=403)
        out = self.act(job, "approve", self.boss)
        self.assertEqual((out["status"], out["needs_approval"]), ("paused", False))
        self.act(job, "start")
        self.assertEqual(self.rows(job), "srrppp")

    def test_images_are_for_who_may_see_them(self):
        job = self.make()
        get = lambda: self.client.get(f"{URL}{job.pk}/").json()["images"]  # noqa: E731
        self.assertEqual(get(), [])
        grant(self.maker, self.tenant, "softwareimage", ["view"])
        self.assertEqual([i["file_name"] for i in get()], ["two.bin"])

    def test_solo(self):
        self.switch.upgrades_solo_enabled = True
        self.switch.save()
        job = self.make()
        self.assertEqual(job.status, "ready")
        self.switch.upgrades_solo_enabled = False
        self.switch.save()
        self.act(job, "start", code=403)
        self.switch.upgrades_solo_enabled = True
        self.switch.save()
        self.act(job, "start")
        self.assertEqual(job.status, "running")

    def test_no_change_after_the_start(self):
        job = self.go()
        r = self.client.patch(f"{URL}{job.pk}/", {"batch_size": 6}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.delete(f"{URL}{job.pk}/").status_code, 400)

    def test_each_right_on_its_own(self):
        job = self.make()
        u = self.user("viewer")
        grant(u, self.tenant, "upgradejob", ["view", "add", "change"])
        grant(u, self.tenant, "device", ["view", "change"])
        for what in ("approve", "start", "pause", "cancel", "retry"):
            self.act(job, what, u, code=403)


class Rights(_Base):
    def test_off_is_404_and_stops_a_running_one(self):
        job = self.go(pause_after_first=False)
        self.switch.upgrades_enabled = False
        self.switch.save()
        self.assertEqual(self.client.get(URL).status_code, 404)
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))
        self.assertIn("turned off", job.detail)

    def test_starter_lost_the_right(self):
        job = self.go(pause_after_first=False)
        self.maker.is_active = False
        self.maker.save()
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))

    def test_target_no_longer_marked(self):
        job = self.go(pause_after_first=False)
        AutomationTarget.objects.update(upgrades=False)
        self.end(job)
        self.assertIn("not marked", job.detail)

    def test_other_tenant(self):
        job = self.make()
        IntegrationSettings.objects.create(tenant=self.other, upgrades_enabled=True)
        u = self.user("stranger", self.other)
        grant(u, self.other, "device", ["view", "change"])
        grant(u, self.other, "upgradejob", ["view", "add", "change", "run", "approve"])
        self.as_(u, self.other)
        self.assertEqual(self.client.get(URL).json()["results"], [])
        self.assertEqual(self.client.get(f"{URL}{job.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"{URL}{job.pk}/start/").status_code, 404)
        r = self.client.post(URL, self.body(), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()), {"platform_id", "target_id", "device_ids"})
        r = self.client.get(f"{URL}candidates/?platform={self.platform.pk}&version=2")
        self.assertEqual(r.json(), [])

    def test_devices_out_of_reach(self):
        far = Site.objects.create(tenant=self.tenant, name="NYC")
        hidden = self.devs[5]
        Device.objects.filter(pk=hidden.pk).update(site=far)
        job = self.make()
        u = self.user("local")
        grant(u, self.tenant, "upgradejob", ["view", "add", "change", "run", "approve"])
        for slug in ("automationtarget", "platform"):
            grant(u, self.tenant, slug, ["view"])
        grant(u, self.tenant, "device", ["view", "change"]).sites.add(self.site)
        self.as_(u)
        r = self.client.get(f"{URL}{job.pk}/")
        self.assertEqual((len(r.json()["devices"]), r.json()["hidden_devices"]), (5, 1))
        self.assertNotIn(hidden.name, r.content.decode())
        self.assertEqual(r.json()["counts"]["total"], 6)
        self.act(job, "approve", u, code=403)
        r = self.client.patch(f"{URL}{job.pk}/", {"batch_size": 6}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(URL, self.body([hidden]), format="json")
        self.assertEqual(r.status_code, 400)
        self.act(job, "approve", self.boss)
        self.act(job, "start", u, code=403)


class Checks(_Base):
    def refused(self, field, devices=None, **kw):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(devices, **kw), format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn(field, r.json())
        return str(r.json()[field])

    def test_refused(self):
        self.assertIn("Add one first", self.refused("version", version="3"))
        self.devs[1].device_type = self.dt2
        self.devs[1].save()
        self.assertIn("no software image", self.refused("device_ids"))
        self.make(self.devs[2:3])
        self.assertIn("It is in the upgrade", self.refused("device_ids", self.devs[2:3]))
        self.image.status = "blocked"
        self.image.save()
        self.assertIn("blocked", self.refused("device_ids", self.devs[:1]))
        AutomationTarget.objects.update(upgrades=False)
        self.assertIn("not marked", self.refused("target_id", self.devs[:1]))
        self.refused("device_ids", device_ids=[])

    def test_blocked_meanwhile(self):
        job = self.make()
        self.act(job, "approve", self.boss)
        self.image.status = "blocked"
        self.image.save()
        self.act(job, "start")
        self.assertEqual((job.status, self.rows(job), self.launch), ("paused", "fppppp", []))

    def test_image_for_the_type_first(self):
        SoftwareImage.objects.create(tenant=self.tenant, platform=self.platform, version="2",
                                     file_name="any.bin", checksum="c" * 64, status="recommended")
        Device.objects.filter(pk=self.devs[1].pk).update(device_type=self.dt2)
        self.go(self.devs[:2], first_devices=0)
        self.assertEqual([x["extra_vars"]["upgrade"]["image"]["file_name"]
                          for x in self.launch], ["two.bin", "any.bin"])

    def test_a_stack_goes_through_its_master(self):
        vc = VirtualChassis.objects.create(tenant=self.tenant, name="Core", master=self.devs[1])
        for n, d in enumerate(self.devs[:2], 1):
            Device.objects.filter(pk=d.pk).update(virtual_chassis=vc, vc_position=n)
        self.assertIn("stack Core", self.refused("device_ids", self.devs[:2]))
        self.make(self.devs[1:2])

    def test_candidates(self):
        self.platform.target_version = "2"
        self.platform.save()
        Device.objects.filter(pk=self.devs[1].pk).update(software_version="2")
        self.make(self.devs[2:3])
        r = self.client.get(f"{URL}candidates/?platform={self.platform.pk}&version=2")
        rows = {x["name"]: x for x in r.json()}
        self.assertTrue(rows["sw0"]["suggested"])
        self.assertIn("already", rows["sw1"]["why_not"])
        self.assertIn("Go", rows["sw2"]["why_not"])
        self.assertEqual(self.client.get(f"{URL}candidates/?platform=x").status_code, 400)


class Maintenance(_Base):
    def event(self, start, end, mutes=True, closed=False):
        st = Status.objects.create(tenant=self.tenant, name=f"S{mutes}{closed}",
                                   slug=f"s{mutes}{closed}".lower(),
                                   available_to=["maintenanceevent"],
                                   suppresses_alerts=mutes, is_closed=closed)
        now = timezone.now()
        return MaintenanceEvent.objects.create(
            tenant=self.tenant, name="Night", kind="maintenance", status=st,
            starts_at=now + timedelta(hours=start), ends_at=now + timedelta(hours=end))

    def test_waits_then_starts(self):
        ev = self.event(1, 2)
        job = self.go(maintenance_id=str(ev.pk))
        self.tick(job)
        self.assertEqual((job.status, self.launch), ("scheduled", []))
        self.assertIn("starts with the maintenance", self.client.get(
            f"{URL}{job.pk}/").json()["waits_for"])
        MaintenanceEvent.objects.update(starts_at=timezone.now())
        self.tick(job)
        self.assertEqual((job.status, self.rows(job)), ("running", "rppppp"))

    def test_over_in_between(self):
        ev = self.event(-1, 1)
        job = self.go(maintenance_id=str(ev.pk), pause_after_first=False)
        MaintenanceEvent.objects.update(ends_at=timezone.now())
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "sppppp"))
        self.assertIn("over", job.detail)

    def test_deleted_or_unconfirmed_never_starts(self):
        ev = self.event(-1, 1, mutes=False)
        job = self.go(maintenance_id=str(ev.pk))
        self.assertEqual((job.status, self.launch), ("scheduled", []))
        ev.delete()
        self.tick(job)
        self.assertEqual((job.status, self.launch), ("paused", []))
        self.assertIn("deleted", job.detail)

    def test_a_past_one_is_refused(self):
        self.as_(self.maker)
        r = self.client.post(URL, self.body(
            maintenance_id=str(self.event(-2, -1).pk)), format="json")
        self.assertIn("maintenance_id", r.json())

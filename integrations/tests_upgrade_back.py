"""Putting devices back on the version they came from (#395)."""
from __future__ import annotations

from django.utils import timezone

from api.models import Device, SoftwareImage
from integrations import upgrade_progress as P
from integrations import upgrades as U
from integrations.models import IntegrationSettings, UpgradeJob
from integrations.tests_pipelines import grant
from integrations.tests_upgrade_checks import _Seen
from integrations.tests_upgrades import URL, _Base


class _Old:
    def setUp(self):
        super().setUp()
        self.old = SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.platform, version="1", file_name="one.bin",
            checksum="c" * 64, status="allowed")

    def back(self, job, which="failed", user=None, code=201, config=False):
        self.as_(user or self.maker)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(f"{URL}{job.pk}/go-back/", {"which": which, "config": config}, format="json")
        self.assertEqual(r.status_code, code, r.content)
        return r.json()

    def new(self, answer, n=0):
        return UpgradeJob.objects.get(pk=answer["upgrades"][n]["id"])


class GoBack(_Old, _Base):
    def done(self, *states, devices=2, **kw):
        kw = {"first_devices": 0, "max_failures": 9, "check_devices": False, **kw}
        job = self.go(self.devs[:devices], **kw)
        self.end(job, *states)
        return job

    def test_the_failed_one(self):
        job = self.done("failed")
        self.assertEqual((job.status, self.rows(job)), ("failed", "fs"))
        offer = self.client.get(f"{URL}{job.pk}/").json()
        self.assertEqual((offer["go_back"]["failed"], offer["go_back"]["all"]), (1, 2))
        self.assertEqual(offer["back_versions"], [{"version": "1", "possible": True}])
        n = len(self.launch)
        new = self.new(self.back(job))
        self.assertEqual((new.status, new.version, new.back_of), ("running", "1", job))
        self.assertEqual((new.approved_by, new.created_by), (self.boss, self.maker))
        up = self.launch[n]["extra_vars"]["upgrade"]
        self.assertEqual((up["version"], up["image"]["file_name"]), ("1", "one.bin"))
        self.assertEqual(len(self.launch), n + 1)
        self.end(new)
        self.assertEqual(new.status, "succeeded")
        self.assertEqual(job.devices.get(position=0).went_back_to, "1")
        self.assertEqual(self.client.get(f"{URL}{job.pk}/").json()["went_back"][0]["id"],
                         str(new.pk))

    def test_all_of_them(self):
        new = self.new(self.back(self.done("failed"), "all"))
        self.assertEqual(self.rows(new), "rr")

    def test_not_while_devices_are_busy(self):
        job = self.go(self.devs[:2])
        self.back(job, code=400)
        self.act(job, "pause")
        self.back(job, code=403)

    def test_no_image_of_the_old_version(self):
        self.old.delete()
        job = self.done("failed")
        self.assertEqual(self.client.get(f"{URL}{job.pk}/").json()["back_versions"],
                         [{"version": "1", "possible": False}])
        self.assertIn("no software image", str(self.back(job, code=400)))

    def test_another_old_image_needs_approval(self):
        job = self.done("failed")
        self.old.source_url = "https://evil.example/one.bin"
        self.old.save()
        self.assertTrue(self.client.get(f"{URL}{job.pk}/").json()["go_back"]["needs_approval"])
        n = len(self.launch)
        new = self.new(self.back(job))
        self.assertEqual((new.status, len(self.launch)), ("waiting", n))
        self.act(new, "start", code=403)
        self.act(new, "approve", self.boss)
        self.act(new, "start")
        self.assertEqual((new.status, len(self.launch)), ("running", n + 1))

    def test_an_old_image_changed_while_it_is_approved(self):
        job = self.make(self.devs[:1])
        seen = U.revision(job)
        self.old.checksum = "d" * 64
        self.old.save()
        self.as_(self.boss)
        r = self.client.post(f"{URL}{job.pk}/approve/", {"revision": seen}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_without_approval(self):
        IntegrationSettings.objects.update(upgrades_solo_enabled=True)
        job = self.make(self.devs[:1], check_devices=False)
        self.act(job, "start")
        self.end(job, "failed")
        self.assertEqual(self.new(self.back(job)).status, "running")

    def test_each_old_version_its_own(self):
        SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.platform, version="0", file_name="zero.bin",
            checksum="e" * 64, status="allowed")
        Device.objects.filter(pk=self.devs[1].pk).update(software_version="0")
        r = self.back(self.done("failed", "failed"))
        self.assertEqual([self.new(r, n).version for n in (0, 1)], ["0", "1"])

    def test_rights(self):
        job = self.done("failed")
        plain = self.user("plain")
        grant(plain, self.tenant, "upgradejob", ["view", "change"])
        grant(plain, self.tenant, "device", ["view", "change"])
        self.back(job, user=plain, code=403)
        # May run it, but not change its devices.
        runner = self.user("runner")
        grant(runner, self.tenant, "upgradejob", ["view", "run"])
        grant(runner, self.tenant, "device", ["view"])
        self.assertIn("may not change", str(self.back(job, user=runner, code=400)))
        far = self.user("far", self.other)
        grant(far, self.other, "upgradejob", ["view", "run"])
        self.as_(far, self.other)
        self.assertEqual(self.client.post(f"{URL}{job.pk}/go-back/").status_code, 404)

    def test_a_version_typed_by_a_person_can_be_old(self):
        job = self.done("failed", devices=1)
        job.devices.update(before={"snmp": True})
        me = Device.objects.filter(pk=self.devs[0].pk)
        me.update(software_version_source="snmp", software_version_seen_at=timezone.now())
        self.assertIn("nothing to go back from", str(self.back(job, code=400)))
        me.update(software_version_source="manual", software_version_seen_at=None)
        new = self.new(self.back(job))
        self.assertEqual((new.status, self.rows(new)), ("running", "r"))

    def test_not_from_before_a_later_upgrade(self):
        job = self.done("successful", "failed")
        SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.platform, version="3", file_name="three.bin",
            checksum="e" * 64, status="allowed")
        Device.objects.filter(pk__in=[d.pk for d in self.devs[:2]]).update(software_version="2")
        later = self.go(self.devs[:2], version="3", first_devices=0, check_devices=False,
                        name="Later")
        self.end(later)
        Device.objects.filter(pk__in=[d.pk for d in self.devs[:2]]).update(software_version="3")
        self.assertIn("upgraded later, in Later", str(self.back(job, "all", code=400)))
        n = len(self.launch)
        self.act(job, "retry")
        self.assertEqual(len(self.launch), n)
        self.assertIn("upgraded later, in Later", job.devices.get(status="failed").detail)

    def test_only_once(self):
        job = self.done("failed", devices=1)
        self.end(self.new(self.back(job)))
        self.assertIn("went back already", str(self.back(job, code=400)))

    def test_one_that_waits_has_not_gone_back(self):
        job = self.done("failed", devices=1)
        self.old.source_url = "https://files.example/moved/one.bin"
        self.old.save()
        new = self.new(self.back(job))
        self.assertEqual(job.devices.get().went_back_to, "")
        self.as_(self.maker)
        grant(self.maker, self.tenant, "upgradejob", ["view", "change", "delete", "run"])
        r = self.client.delete(f"{URL}{job.pk}/")
        self.assertEqual(r.status_code, 400, r.content)
        self.act(new, "cancel")
        self.assertEqual(job.devices.get().went_back_to, "")
        self.assertEqual(self.client.delete(f"{URL}{job.pk}/").status_code, 204)

    def test_changing_it_keeps_how_it_was(self):
        job = self.done("failed", devices=1)
        job.devices.update(before={"snmp": True, "ports": []})
        Device.objects.filter(pk=self.devs[0].pk).update(software_version="2")
        self.old.source_url = "https://files.example/moved/one.bin"
        self.old.save()
        new = self.new(self.back(job))
        self.as_(self.maker)
        r = self.client.patch(f"{URL}{new.pk}/", {"description": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(new.devices.get().before, {"snmp": True, "ports": []})

    def test_a_retry_installs_again(self):
        job = self.done("failed")
        new = self.new(self.back(job))
        self.end(new)
        n = len(self.launch)
        self.act(job, "retry")
        self.assertEqual(len(self.launch), n + 1)
        self.assertEqual(self.launch[n]["extra_vars"]["upgrade"]["version"], "2")


class Config(_Old, _Base):
    """The configuration from before the upgrade goes back with the version."""

    def done(self, *says, state="failed", **kw):
        job = self.go(self.devs[:len(says)], first_devices=0, max_failures=9,
                      check_devices=False, batch_size=9, **kw)
        for row, says_ in zip(job.devices.order_by("position"), says, strict=True):
            self.printed[row.deploy_run.external_id] = (
                f"danbyte-step: save {P.config_file(row) if says_ is True else says_}"
                if says_ else "")
        self.end(job, *[state] * len(says))
        return job

    def test_the_runner_gets_the_file(self):
        job = self.done(True)
        first = self.launch[0]["extra_vars"]["upgrade"]["config"]
        row = job.devices.get()
        self.assertEqual(first, {"save_as": row.saved_config, "restore": ""})
        new = self.new(self.back(job, config=True))
        sent = self.launch[-1]["extra_vars"]["upgrade"]
        self.assertEqual((sent["version"], sent["config"]["restore"]), ("1", row.saved_config))
        self.assertNotIn(sent["config"]["save_as"], ("", row.saved_config))
        keys = [s["key"] for s in P.steps(new.devices.get(), True, back=True)]
        self.assertIn("restore", keys)
        self.printed[new.devices.get().deploy_run.external_id] = "danbyte-step: restore"
        self.end(new)
        self.assertEqual(new.status, "succeeded")

    def test_a_runner_that_does_not_put_it_back(self):
        new = self.new(self.back(self.done(True), config=True))
        self.end(new)
        row = new.devices.get()
        self.assertEqual(row.status, "failed")
        self.assertIn("didn't say that it put the configuration back", row.detail)
        # The version is back already, and still there is something to do.
        Device.objects.filter(pk=row.device_id).update(software_version="1")
        n = len(self.launch)
        self.act(new, "retry")
        self.assertEqual(len(self.launch), n + 1)
        self.assertTrue(self.launch[n]["extra_vars"]["upgrade"]["config"]["restore"])

    def test_one_without_a_saved_one(self):
        job = self.done(True, None)
        offer = self.client.get(f"{URL}{job.pk}/").json()["go_back"]
        self.assertEqual((offer["all"], offer["all_no_config"], offer["failed_no_config"]),
                         (2, 1, 1))
        out = self.back(job, config=True)
        self.assertIn("wasn't saved", out["skipped"][0]["why"])
        self.assertEqual(self.rows(self.new(out)), "r")
        self.assertEqual(self.new(self.back(job)).devices.get().restore_config, "")

    def test_with_the_config_unless_it_says_not(self):
        job = self.done(True)
        self.as_(self.maker)
        bad = self.client.post(f"{URL}{job.pk}/go-back/", {"config": "no"}, format="json")
        self.assertEqual(bad.status_code, 400)
        r = self.client.post(f"{URL}{job.pk}/go-back/", {}, format="json")
        self.assertTrue(self.new(r.json()).devices.get().restore_config)

    def test_only_the_name_it_was_given(self):
        """It goes into a command on the device later."""
        job = self.done("startup-config", "x;reload", " ")
        self.assertEqual(set(job.devices.values_list("saved_config", flat=True)), {""})

    def test_a_retry_that_saves_nothing_keeps_the_first(self):
        job = self.done(True)
        name = job.devices.get().saved_config
        self.act(job, "retry")
        self.end(job, "failed")
        self.assertEqual(job.devices.get().saved_config, name)

    def test_changing_it_keeps_the_file(self):
        job = self.done(True)
        Device.objects.filter(pk=self.devs[0].pk).update(software_version="2")
        self.old.source_url = "https://files.example/moved/one.bin"
        self.old.save()
        new = self.new(self.back(job, config=True))
        self.as_(self.maker)
        r = self.client.patch(f"{URL}{new.pk}/", {"description": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(new.devices.get().restore_config, job.devices.get().saved_config)


class WithChecks(_Old, _Seen):
    def broken(self):
        """Upgraded, on the new version, and its port stays down."""
        self.cable(self.up1)
        job, _row = self.one()
        self.now |= {"descr": "2", "down": ("Gi1/0/1",)}
        self.end(job)
        Device.objects.filter(pk=self.dev.pk).update(software_version="2")
        row = self.late(job)
        self.assertEqual((row.status, row.phase), ("failed", "after"))
        return job

    def test_measured_against_the_first_time(self):
        job = self.broken()
        first = job.devices.get().before
        new = self.new(self.back(job))
        row = new.devices.get()
        # No new look before: how it is now is what is wrong.
        self.assertEqual((row.phase, row.before), ("install", first))
        steps = self.client.get(f"{URL}{new.pk}/").json()["devices"][0]["steps"]
        self.assertEqual((steps[0]["key"], steps[-1]["key"]), ("copy", "after"))
        self.now["descr"] = "1"
        self.end(new)
        row = self.late(new)
        self.assertEqual(row.status, "failed")
        self.assertIn("1 cabled port is down", row.detail)

    def test_it_is_as_it_was(self):
        new = self.new(self.back(self.broken()))
        self.now |= {"descr": "1", "down": ()}
        self.end(new)
        self.again(new)
        self.assertEqual(new.status, "succeeded")

    def test_still_on_the_old_version(self):
        job, _row = self.one()
        self.end(job, "failed")  # nothing was installed
        Device.objects.filter(pk=self.dev.pk).update(
            software_version_source="snmp", software_version_seen_at=timezone.now())
        self.assertIn("nothing to go back from", str(self.back(job, code=400)))

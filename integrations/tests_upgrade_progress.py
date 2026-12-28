"""What the runner says while it upgrades a device (#395): the steps, the
checksum of the file it has, and who may read its log."""
from __future__ import annotations

import hashlib
import hmac
import json

from django.test import Client, SimpleTestCase

from api.models import SoftwareImage
from integrations import upgrade_progress as P
from integrations.models import DeployRun, UpgradeDevice
from integrations.tests_pipelines import grant
from integrations.tests_upgrades import URL, _Base

GOOD, WRONG = "a" * 64, "b" * 64


def said(*lines) -> str:
    """As an Ansible ``debug`` prints it."""
    return "\n".join(f'ok: [sw0] => {{\n    "msg": "danbyte-step: {x}"\n}}' for x in lines)


class Steps(SimpleTestCase):
    def states(self, text, **kw):
        row = UpgradeDevice(**{"status": "running", "phase": "install",
                               "image_checksum": GOOD, **kw})
        P.read(row, text)
        return " ".join(s["state"] for s in P.steps(row, True)), P.doing(row)

    def test_in_order(self):
        self.assertEqual(self.states(said("copy")), (
            "done busy waiting waiting waiting waiting waiting", "Copying the image"))
        self.assertEqual(self.states(said("copy", f"checksum {GOOD}", "install")), (
            "done done done unknown busy waiting waiting", "Installing"))

    def test_file_was_there(self):
        self.assertEqual(self.states(said(f"checksum {GOOD}", "install", "restart"))[0],
                         "done skipped done unknown done busy waiting")

    def test_a_silent_runner(self):
        self.assertEqual(self.states("PLAY [all]")[0],
                         "done unknown unknown unknown busy waiting waiting")
        self.assertEqual(self.states("", phase="after")[0],
                         "done unknown unknown unknown done unknown busy")

    def test_failed_where_it_was(self):
        self.assertEqual(self.states(said("copy"), status="failed")[0],
                         "done failed waiting waiting waiting waiting waiting")
        self.assertEqual(self.states(said("copy", f"checksum {WRONG}"), status="failed")[0],
                         "done done failed waiting waiting waiting waiting")

    def test_nothing_before_it_starts(self):
        self.assertEqual(P.steps(UpgradeDevice(status="pending"), True), [])

    def test_the_last_checksum_counts_and_another_kind_says_nothing(self):
        row = UpgradeDevice(image_checksum=GOOD)
        self.assertTrue(P.read(row, said(f"checksum {WRONG}", f"checksum {GOOD.upper()}")))
        self.assertIs(P.checksum_ok(row), True)
        self.assertFalse(P.read(row, said(f"checksum {WRONG}", f"checksum {GOOD}")))
        P.read(row, said("checksum " + "c" * 32))
        self.assertIsNone(P.checksum_ok(row))


class Awx(_Base):
    def row(self, job):
        return self.client.get(f"{URL}{job.pk}/").json()["devices"][0]

    def test_steps_come_with_the_output(self):
        job = self.go(self.devs[:1], check_devices=False)
        self.printed["1"] = said("copy")
        self.tick(job)
        self.assertEqual(self.row(job)["phase_display"], "Copying the image")
        self.printed["1"] += said(f"checksum {GOOD}", "install", "restart")
        self.end(job)
        row = self.row(job)
        self.assertEqual((job.status, row["checksum_ok"]), ("succeeded", True))
        self.assertEqual([s["state"] for s in row["steps"]], ["done", "done", "unknown", "done", "done"])
        self.assertTrue(all(s["at"] for s in row["steps"] if s["state"] == "done"))

    def test_the_wrong_file_fails_whatever_the_job_says(self):
        job = self.go(self.devs[:2])
        self.printed["1"] = said("copy", f"checksum {WRONG}")
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("paused", "fp"))
        self.assertIn("The checksum of two.bin is wrong", self.row(job)["detail"])
        self.assertEqual(self.row(job)["checksum_found"], WRONG)
        # Another try starts clean.
        self.act(job, "retry")
        self.assertEqual((self.row(job)["status"], self.row(job)["checksum_found"]),
                         ("running", ""))

    def test_wrong_while_awx_is_busy_starts_no_second(self):
        job = self.go(self.devs[:2])
        self.printed["1"] = said(f"checksum {WRONG}")
        self.tick(job)
        self.assertEqual(self.rows(job), "fp")
        self.act(job, "retry")
        self.assertEqual((self.rows(job), len(self.launch)), ("fp", 1))

    def test_an_image_without_a_checksum(self):
        SoftwareImage.objects.update(checksum="")
        self.as_(self.maker)
        r = self.client.post(URL, self.body(), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("has no checksum", str(r.json()["device_ids"]))

    def test_who_reads_the_log(self):
        job = self.go()
        self.printed["1"] = "hello"
        self.tick(job)
        row = job.devices.get(position=0)
        url = f"{URL}{job.pk}/log/?row={row.pk}"
        self.assertEqual(self.client.get(url).json(), {"log": "hello", "why_not": ""})
        u = self.user("viewer")
        grant(u, self.tenant, "upgradejob", ["view"])
        self.as_(u)
        self.assertEqual(self.client.get(url).status_code, 404)  # not that device
        grant(u, self.tenant, "device", ["view"])
        out = self.client.get(url).json()
        self.assertEqual(out["log"], "")
        self.assertIn("run or approve", out["why_not"])
        self.assertEqual(self.client.get(f"{URL}{job.pk}/log/?row={job.pk}").status_code, 404)


class Webhook(_Base):
    kind = "webhook"

    def post(self, **body):
        raw, run = json.dumps(body).encode(), DeployRun.objects.get()
        sig = hmac.new(b"sek", f"{run.pk}.".encode() + raw, hashlib.sha512).hexdigest()
        with self.captureOnCommitCallbacks(execute=True):
            return Client().post(
                f"/api/deploy-runs/{run.pk}/result/", raw,
                content_type="application/json", HTTP_X_DANBYTE_SIGNATURE=f"sha512={sig}")

    def test_told_to_stop_with_the_wrong_file(self):
        job = self.go()
        r = self.post(status="running", log=["danbyte-step: copy"])
        self.assertEqual((r.status_code, r.json()["status"]), (200, "launched"))
        self.assertEqual(list(job.devices.get(position=0).steps), ["copy"])
        r = self.post(status="running", log=[f"danbyte-step: checksum {WRONG}"])
        self.assertEqual((r.status_code, r.json()["status"]), (200, "failed"))
        job.refresh_from_db()
        self.assertEqual((job.status, self.rows(job)), ("paused", "fppppp"))
        self.assertEqual(self.post(status="succeeded").status_code, 409)

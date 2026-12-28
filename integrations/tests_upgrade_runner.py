"""A runner that is slow, or late: no second install, and none after the
maintenance (#395)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest import mock

import requests
from django.utils import timezone
from urllib3.exceptions import MaxRetryError, NewConnectionError

from integrations import tests_upgrades as base
from integrations.models import DeployRun, UpgradeJob
from integrations.tests_upgrades import _Base, _Resp
from monitoring.models import MaintenanceEvent


class _Jobs(_Base):
    """AWX that also lists its jobs."""

    def setUp(self):
        super().setUp()
        self.lists = 200
        self.cancelled = []
        p = mock.patch("core.ssrf.safe_post", side_effect=self._cancel)
        p.start()
        self.addCleanup(p.stop)

    def _cancel(self, url, **kw):
        self.cancelled.append(url)
        self.awx[url.split("/jobs/")[1].split("/")[0]] = "canceled"
        return _Resp(202)

    def _get(self, url, **kw):
        if "/job_templates/7/jobs/" in url:
            return _Resp(self.lists, {"results": [
                {"id": n, "extra_vars": json.dumps(sent["extra_vars"])}
                for n, sent in enumerate(self.launch, 1)]})
        return super()._get(url, **kw)

    def one(self, **kw):
        job = self.make(self.devs[:1], check_devices=False, **kw)
        self.act(job, "approve", self.boss)
        return job

    def row(self, job):
        return job.devices.get()


class NoAnswer(_Jobs):
    def slow(self, error=None, code=None, made=True):
        """The launch gives this instead of an answer. ``made``: AWX did make the job."""
        def post(url, **kw):
            if made:
                self._post(url, **kw)
            if error is not None:
                raise error
            return _Resp(code)
        return mock.patch("integrations.dispatch.safe_post", side_effect=post)

    def long_ago(self):
        DeployRun.objects.update(finished_at=timezone.now() - timedelta(minutes=6))

    def test_awx_has_the_job_all_the_same(self):
        for how in ({"error": requests.ReadTimeout("15")}, {"code": 504},
                    {"error": requests.ConnectionError("closed")}):
            with self.subTest(**how):
                UpgradeJob.objects.all().delete()
                self.launch.clear()
                self.awx.clear()
                job = self.one()
                with self.slow(**how):
                    self.act(job, "start")
                self.assertEqual((job.status, self.rows(job)), ("running", "r"))
                self.tick(job)
                run = DeployRun.objects.latest("created_at")
                self.assertEqual((run.external_id, self.rows(job)), ("1", "r"))
                self.end(job)
                self.assertEqual((job.status, len(self.launch)), ("succeeded", 1))

    def test_awx_never_made_it(self):
        job = self.one()
        with self.slow(error=requests.ReadTimeout("15"), made=False):
            self.act(job, "start")
        self.tick(job)
        self.assertEqual(self.rows(job), "r")  # it may still come
        self.lists = 500
        self.long_ago()
        self.tick(job)
        self.assertEqual(self.rows(job), "r")
        self.lists = 200
        self.tick(job)
        self.assertEqual(self.rows(job), "f")
        self.assertIn("nothing was started", self.row(job).detail)
        self.act(job, "retry")
        self.assertEqual((self.rows(job), len(self.launch)), ("r", 1))

    def test_nothing_was_sent(self):
        refused = requests.ConnectionError(MaxRetryError(
            None, "/", NewConnectionError(None, "refused")))
        for error in (refused, requests.ConnectTimeout("15")):
            job = self.one()
            with self.subTest(error=error), self.slow(error=error, made=False):
                self.act(job, "start")
                self.assertEqual(self.rows(job), "f")
            UpgradeJob.objects.all().delete()

    def test_no_second_install_on_a_retry(self):
        job = self.one()
        self.lists = 500
        with self.slow(error=requests.ReadTimeout("15")):
            self.act(job, "start")
        DeployRun.objects.update(result_deadline=timezone.now() - timedelta(minutes=1))
        self.tick(job)
        self.assertEqual(self.rows(job), "f")
        self.act(job, "retry")
        self.assertIn("didn't say whether it has the job", self.row(job).detail)
        self.lists = 200
        self.act(job, "retry")
        self.assertIn("still busy", self.row(job).detail)
        self.assertEqual(len(self.launch), 1)
        self.awx["1"] = "failed"
        self.act(job, "retry")
        self.assertEqual((self.rows(job), len(self.launch)), ("r", 2))


class NoAnswerWebhook(_Base):
    kind = "webhook"

    def test_waits_for_the_result(self):
        job = self.make(self.devs[:1], check_devices=False)
        self.act(job, "approve", self.boss)
        with mock.patch("integrations.dispatch.safe_post",
                        side_effect=requests.ReadTimeout("15")):
            self.act(job, "start")
        self.assertEqual(self.rows(job), "r")


class TooLate(_Jobs):
    sure = base.CopyAhead.sure

    def event(self, ends):
        now = timezone.now()
        return MaintenanceEvent.objects.create(
            tenant=self.tenant, name="Night", kind="maintenance", status=self.sure(),
            starts_at=now - timedelta(hours=1), ends_at=ends)

    def sent(self):
        return datetime.fromtimestamp(
            self.launch[-1]["extra_vars"]["upgrade"]["start_before"], UTC)

    def test_the_runner_hears_until_when(self):
        self.act(self.one(timeout_minutes=60), "start")
        self.assertLess(abs(self.sent() - timezone.now() - timedelta(hours=1)),
                        timedelta(minutes=1))
        UpgradeJob.objects.all().delete()
        ends = timezone.now() + timedelta(minutes=20)
        self.act(self.one(maintenance_id=str(self.event(ends).pk)), "start")
        self.assertEqual(self.sent(), ends.replace(microsecond=0))

    def test_what_still_waits_in_awx_is_cancelled(self):
        for state, times in (("pending", 1), ("running", 0)):
            with self.subTest(state=state):
                UpgradeJob.objects.all().delete()
                self.launch.clear()
                self.cancelled.clear()
                self.awx.clear()
                job = self.one()
                self.act(job, "start")
                self.awx["1"] = state
                self.tick(job)
                self.assertEqual(self.cancelled, [])
                DeployRun.objects.update(start_before=timezone.now() - timedelta(minutes=1))
                self.tick(job)
                self.assertEqual((len(self.cancelled), self.rows(job)), (times, "r"))
                self.tick(job)
                self.assertEqual(self.rows(job), "f" if times else "r")
                self.assertEqual("could not start anymore" in self.row(job).detail, bool(times))

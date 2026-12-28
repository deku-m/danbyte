"""How long the approval of a software upgrade counts (#395)."""
from __future__ import annotations

from datetime import timedelta

from django.core import mail
from django.utils import timezone

from integrations import upgrades as U
from integrations.models import IntegrationSettings, UpgradeJob
from integrations.tests_upgrade_back import _Old
from integrations.tests_upgrades import URL, _Base


class ApprovalEnds(_Old, _Base):
    def setUp(self):
        super().setUp()
        self.maker.email, self.boss.email = "maker@example.com", "boss@example.com"
        self.maker.save()
        self.boss.save()

    def past(self, job):
        """Its approval ended a minute ago."""
        UpgradeJob.objects.filter(pk=job.pk).update(
            approved_until=timezone.now() - timedelta(minutes=1))
        job.refresh_from_db()

    def near(self, at, days, since=None):
        want = (since or timezone.now()) + timedelta(days=days)
        self.assertLess(abs(at - want), timedelta(minutes=1))

    def approved(self, first=0, **kw):
        job = self.make(self.devs[first:first + 2], check_devices=False, **kw)
        self.act(job, "approve", self.boss)
        return job

    def test_counts_from_the_approval_or_the_later_start(self):
        self.near(self.approved().approved_until, 30)
        start = timezone.now() + timedelta(days=60)
        IntegrationSettings.objects.update(upgrades_approval_days=7)
        self.near(self.approved(2, start_at=start.isoformat()).approved_until, 7, start)
        IntegrationSettings.objects.update(upgrades_approval_days=0)
        self.assertIsNone(self.approved(4).approved_until)

    def test_not_started_in_time(self):
        job = self.approved()
        self.past(job)
        # Also before the next tick.
        self.assertIn("has ended", str(self.act(job, "start", code=403)))
        got = self.client.get(f"{URL}{job.pk}/").json()
        self.assertEqual((got["needs_approval"], got["approval_ended"]), (True, True))
        mail.outbox.clear()
        for _ in range(2):
            self.tick(job)
        self.assertEqual((job.status, job.detail), ("waiting", U.APPROVAL_ENDED))
        self.assertIn("boss@example.com", [a for m in mail.outbox for a in m.to])
        self.assertEqual(len([m for m in mail.outbox if "boss@example.com" in m.to]), 1)
        self.act(job, "approve", self.boss)
        self.assertEqual((job.status, job.detail), ("ready", ""))
        self.near(job.approved_until, 30)
        self.act(job, "start")
        self.assertEqual(job.status, "running")

    def test_what_runs_or_is_scheduled_goes_on(self):
        job = self.go(self.devs[:3], first_devices=0, batch_size=1, check_devices=False)
        self.past(job)
        self.end(job)
        self.assertEqual((job.status, self.rows(job)), ("running", "srp"))
        start = timezone.now() + timedelta(days=1)
        later = self.make(self.devs[3:4], check_devices=False, start_at=start.isoformat())
        self.act(later, "approve", self.boss)
        self.act(later, "start")
        self.past(later)
        UpgradeJob.objects.filter(pk=later.pk).update(start_at=timezone.now())
        self.tick(later)
        self.assertEqual((later.status, self.rows(later)), ("running", "r"))
        # Its first device started now, so it can go back for 30 days again.
        self.near(later.approved_until, 30)

    def test_the_first_device_counts_once(self):
        job = self.go(self.devs[:1], check_devices=False)
        until = timezone.now() + timedelta(days=2)
        UpgradeJob.objects.filter(pk=job.pk).update(approved_until=until)
        self.end(job, "failed")
        self.act(job, "retry")
        self.assertEqual((job.status, job.approved_until), ("running", until))

    def test_going_on_with_a_paused_one(self):
        job = self.go(self.devs[:2], check_devices=False)
        self.end(job)
        self.assertEqual(job.status, "paused")
        self.past(job)
        self.act(job, "start", code=403)
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.assertEqual((job.status, self.rows(job)), ("running", "sr"))

    def test_retry_of_a_failed_one_waits_for_an_approval(self):
        job = self.go(self.devs[:1], check_devices=False)
        self.end(job, "failed")
        self.past(job)
        n = len(self.launch)
        mail.outbox.clear()
        self.act(job, "retry")
        self.tick(job)
        self.assertEqual((job.status, self.rows(job), len(self.launch)), ("paused", "p", n))
        self.assertEqual(len([m for m in mail.outbox if "boss@example.com" in m.to]), 1)
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.assertEqual((job.status, len(self.launch)), ("running", n + 1))

    def test_going_back_waits_for_an_approval(self):
        job = self.go(self.devs[:1], check_devices=False)
        self.end(job, "failed")
        self.past(job)
        offer = self.client.get(f"{URL}{job.pk}/").json()["go_back"]
        self.assertEqual((offer["needs_approval"], offer["approval_ended"]), (True, True))
        n = len(self.launch)
        new = self.new(self.back(job))
        self.assertEqual((new.status, len(self.launch)), ("waiting", n))
        self.act(new, "approve", self.boss)
        self.act(new, "start")
        self.assertEqual(len(self.launch), n + 1)

    def test_without_approval_nothing_ends(self):
        job = self.approved()
        self.past(job)
        IntegrationSettings.objects.update(upgrades_solo_enabled=True)
        self.tick(job)
        self.assertEqual(job.status, "ready")
        self.act(job, "start")
        self.assertEqual(job.status, "running")

    def test_a_change_takes_the_end_away(self):
        job = self.approved()
        self.client.patch(f"{URL}{job.pk}/", {"batch_size": 6}, format="json")
        job.refresh_from_db()
        self.assertEqual((job.status, job.approved_until), ("waiting", None))

    def test_only_a_tenant_admin_sets_the_days(self):
        url = "/api/integrations/settings/"
        self.as_(self.maker)
        self.assertEqual(self.client.put(
            url, {"upgrades_approval_days": 5}, format="json").status_code, 403)
        self.maker.is_superuser = True
        self.maker.save()
        for days, code in ((5, 200), (-1, 400), (366, 400), ("x", 400)):
            r = self.client.put(url, {"upgrades_approval_days": days}, format="json")
            self.assertEqual(r.status_code, code, days)
        self.assertEqual(IntegrationSettings.objects.get(
            tenant=self.tenant).upgrades_approval_days, 5)

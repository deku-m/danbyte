"""Who hears of a software upgrade (#395)."""
from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache

from auth_api import user_prefs
from core.models import Notification
from integrations import upgrade_tell as T
from integrations.models import IntegrationSettings
from integrations.tests_pipelines import grant
from integrations.tests_upgrades import URL, _Base
from monitoring.models import NotificationChannel


class Tell(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        for u in (self.maker, self.boss):
            User.objects.filter(pk=u.pk).update(email=f"{u.username}@example.com")

    def make(self, devices=None, **kw):
        with self.captureOnCommitCallbacks(execute=True):
            return super().make(devices, **kw)

    def heard(self, user=None):
        qs = Notification.objects.filter(kind="software_upgrade").order_by("created_at")
        return [(n.user.username, n.title.split(":")[0]) for n in
                (qs.filter(user=user) if user else qs)]

    def test_the_whole_way(self):
        viewer = self.user("viewer")
        grant(viewer, self.tenant, "upgradejob", ["view"])
        far = self.user("far", self.other)
        grant(far, self.other, "upgradejob", ["view", "approve"])
        job = self.make(self.devs[:2])
        self.assertEqual(self.heard(), [("boss", "Approve the software upgrade")])
        self.assertEqual(Notification.objects.get().url, f"/upgrades/{job.pk}")
        self.assertEqual([m.to for m in mail.outbox], [["boss@example.com"]])
        self.act(job, "approve", self.boss)
        self.act(job, "start")
        self.end(job)  # the first is done
        self.end(job)  # and nothing more
        self.assertEqual(self.heard(self.maker), [
            ("maker", "Software upgrade approved"), ("maker", "Software upgrade paused")])
        self.act(job, "start")
        self.end(job)
        self.assertEqual(self.heard(self.maker)[-1][1], "Software upgrade succeeded")
        self.assertEqual(len(self.heard(self.boss)), 1)

    def test_a_failure_says_why(self):
        job = self.go(self.devs[:1])
        self.end(job, "failed")
        last = Notification.objects.filter(user=self.maker).order_by("-created_at").first()
        self.assertIn("failed: Go", last.title)
        self.assertIn("1 device failed", last.body)

    def test_a_person_who_pauses_or_cancels_tells_nobody(self):
        job = self.go()
        before = len(self.heard())
        self.act(job, "pause")
        self.act(job, "cancel")
        self.end(job)
        self.assertEqual(len(self.heard()), before)

    def test_another_image_asks_again(self):
        job = self.go(self.devs[:4])
        self.image.checksum = "b" * 64
        self.image.save()
        self.end(job)
        self.act(job, "start", code=403)
        self.assertEqual(self.heard(self.boss), [("boss", "Approve the software upgrade")] * 2)
        last = Notification.objects.filter(user=self.boss).order_by("-created_at").first()
        self.assertIn("image was changed", last.body)
        # Found out at the next batch, while it runs.
        other = self.go(self.devs[4:], pause_after_first=False)
        self.image.checksum = "c" * 64
        self.image.save()
        self.end(other)
        self.assertEqual(other.status, "paused")
        self.assertEqual(len(self.heard(self.boss)), 4)

    def test_one_mail_for_two_changes(self):
        job = self.make()
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.patch(f"{URL}{job.pk}/", {"description": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((len(self.heard(self.boss)), len(mail.outbox)), (2, 1))

    def test_mail_turned_off(self):
        with mock.patch.object(user_prefs, "get", return_value=False):
            self.make()
        self.assertEqual((len(self.heard()), len(mail.outbox)), (1, 0))

    def test_only_who_can_really_approve(self):
        blind = self.user("blind")  # may approve, but sees no devices
        grant(blind, self.tenant, "upgradejob", ["view", "approve"])
        self.make()
        self.assertEqual(self.heard(blind), [])

    def test_without_approval_nobody_is_asked(self):
        IntegrationSettings.objects.update(upgrades_solo_enabled=True)
        self.make()
        self.assertEqual(self.heard(), [])

    def test_channels(self):
        ch, pager = (NotificationChannel.objects.create(
            tenant=self.tenant, name=k, kind=k) for k in ("slack", "pagerduty"))
        far = NotificationChannel.objects.create(tenant=self.other, name="far", kind="slack")
        self.as_(self.maker)
        r = self.client.post(URL, self.body(notify_channel_ids=[str(far.pk)]), format="json")
        self.assertEqual(r.status_code, 400)
        grant(self.maker, self.tenant, "notificationchannel", ["view"])
        with mock.patch("monitoring.notify.notify_plain") as sent:
            job = self.make(self.devs[:1], notify_channel_ids=[str(ch.pk), str(pager.pk)])
            self.act(job, "approve", self.boss)
            self.act(job, "start")
            self.end(job, "failed")
        got = [(c.args[0].name, c.args[3]["state"]) for c in sent.call_args_list]
        self.assertEqual(sorted(got), sorted([
            ("slack", "ask"), ("slack", "approved"), ("slack", "failed"), ("pagerduty", "failed")]))

    def test_one_that_was_approved_meanwhile(self):
        job = self.make()
        self.act(job, "approve", self.boss)
        n = len(self.heard())
        T.deliver(str(job.pk), T.ASK)
        self.assertEqual(len(self.heard()), n)

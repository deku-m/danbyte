"""A test mail to one person of a team."""
from __future__ import annotations

from datetime import timedelta
from smtplib import SMTPAuthenticationError
from unittest import mock

from django.core import mail
from django.core.cache import cache

from api.models import Contact
from core.models import DeploymentSettings

from .models import OnCallTeam
from .tests import TEAMS, _Base


class TestMailTests(_Base):
    def setUp(self):
        super().setUp()
        cache.clear()
        dep = DeploymentSettings.load()
        dep.email_enabled = True
        dep.save()
        self.team = self._team()
        self.url = f"{TEAMS}{self.team['id']}/test-mail/"

    def _send(self, contact):
        return self.client.post(self.url, {"contact_id": str(contact.pk)}, format="json")

    def _said(self, contact):
        r = self._send(contact)
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(mail.outbox, [])
        return str(r.json())

    def test_one_person_gets_it(self):
        r = self._send(self.bob)
        self.assertEqual((r.status_code, r.json()), (200, {"address": "bob@example.com"}))
        self.assertEqual([m.to for m in mail.outbox], [["bob@example.com"]])
        self.assertIn("Nothing is wrong", mail.outbox[0].body)
        # Not again right away, but somebody else can be tested.
        self.assertIn("just now", str(self._send(self.bob).json()))
        self.assertEqual(self._send(self.ann).status_code, 200)
        self.assertEqual(len(mail.outbox), 2)

    def test_whom_it_can_go_to(self):
        eve, _zed = (Contact.objects.create(tenant=self.tenant, name=n, email="e@example.com")
                     for n in ("Eve", "Zed"))
        self._shift(self.team, eve, self.now + timedelta(days=1), self.now + timedelta(days=2))
        got = self.client.get(self.url).json()["people"]
        self.assertEqual([p["name"] for p in got], ["Ann", "Bob", "Eve", "NOC"])
        self.assertIn("Not somebody of this team", self._said(_zed))
        theirs = Contact.objects.create(tenant=self.other, name="Mal", email="m@example.com")
        self.assertIn("Not somebody of this team", self._said(theirs))
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)

    def test_it_says_why_an_alert_would_not_arrive(self):
        Contact.objects.filter(pk=self.ann.pk).update(email="")
        self.assertIn("no email address", self._said(self.ann))
        user = self._user("bob2")
        Contact.objects.filter(pk=self.bob.pk).update(user=user)
        user.profile.tenants.clear()
        self.assertIn("no access", self._said(self.bob))
        user.is_active = False
        user.save()
        self.assertIn("no longer active", self._said(self.bob))
        dep = DeploymentSettings.load()
        dep.email_enabled = False
        dep.save()
        self.assertIn("Email delivery is off", self._said(self.noc))
        OnCallTeam.objects.update(pagerduty_schedule="S3")
        self.assertIn("PagerDuty", self._said(self.noc))

    def test_the_mail_server_refuses(self):
        with mock.patch("core.email.send_html_email",
                        side_effect=SMTPAuthenticationError(535, b"no")):
            r = self._send(self.bob)
        self.assertEqual(r.status_code, 502)
        self.assertIn("rejected the login", r.json()["detail"])
        self.assertEqual(self._send(self.bob).status_code, 200)

    def test_only_who_may_change_the_team(self):
        self._as(self._user("viewer", ["oncallteam"]))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self._send(self.bob).status_code, 403)
        self.assertEqual(mail.outbox, [])

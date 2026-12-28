"""The operator's own checks before and after an upgrade, and its report (#395)."""
from __future__ import annotations

from unittest import mock

from django.test import override_settings

from api.models import Platform
from integrations import upgrade_own as O
from integrations.models import UpgradeCheck, UpgradeJob
from integrations.tests_pipelines import grant
from integrations.tests_upgrades import URL, _Base

CHECKS = "/api/upgrade-checks/"
SAY = '"msg": "danbyte-check: {}"\n'


class Commands(_Base):
    def test_only_what_shows(self):
        for ok in ("show ip bgp summary", "SHOW version | include Version",
                   "show  bgp   summary | count", "display version", "get system status",
                   'show interfaces terse | match "ge-0/0/1$" | except down'):
            self.assertEqual(O.clean_command(ok), ok)
        for bad in ("", "reload", "configure terminal", "show version ; reload", "| show",
                    "show run > flash:x", "show run | redirect flash:x", "show run | tee flash:x",
                    "show run | append flash:x", "show run | save x", "show version | bash rm",
                    "show version |", "show $(reboot)", "show {{ x }}", "show `x`",
                    "show version\nreload", "show a & reload", "showing", "no shutdown",
                    "show version | include x | sh"):
            with self.assertRaises(ValueError, msg=bad):
                O.clean_command(bad)


class Api(_Base):
    def setUp(self):
        super().setUp()
        for verb in ("view", "add", "change", "delete"):
            grant(self.maker, self.tenant, "upgradecheck", [verb])
        self.as_(self.maker)

    def body(self, **kw):
        return {"platform_id": str(self.platform.pk), "name": "BGP is up",
                "command": "show ip bgp summary", "expect": "contains", "text": "Estab", **kw}

    def test_life(self):
        r = self.client.post(CHECKS, self.body(), format="json")
        self.assertEqual(r.status_code, 201, r.content)
        url = f"{CHECKS}{r.json()['id']}/"
        self.assertEqual(self.client.get(f"{CHECKS}?platform={self.platform.pk}").json()["count"], 1)
        r = self.client.patch(url, {"expect": "lines"}, format="json")
        self.assertEqual((r.status_code, r.json()["text"]), (200, ""))
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_refused(self):
        self.client.post(CHECKS, self.body(), format="json")
        for body, field in ((self.body(), "name"),
                            (self.body(name="b", text=""), "text"),
                            (self.body(name="b", text="{{ x }}"), "text"),
                            (self.body(name="b", command="reload"), "command"),
                            (self.body(name="b", expect="x"), "expect")):
            r = self.client.post(CHECKS, body, format="json")
            self.assertEqual(r.status_code, 400)
            self.assertIn(field, r.json())
        with mock.patch.object(O, "MOST", 1):
            r = self.client.post(CHECKS, self.body(name="b"), format="json")
        self.assertEqual(r.status_code, 400)

    def test_rights_and_tenants(self):
        theirs = Platform.objects.create(tenant=self.other, name="X", slug="x")
        r = self.client.post(CHECKS, self.body(platform_id=str(theirs.pk)), format="json")
        self.assertEqual(r.status_code, 400)
        row = UpgradeCheck.objects.create(
            tenant=self.other, platform=theirs, name="n", command="show x", text="x")
        self.assertEqual(self.client.get(f"{CHECKS}{row.pk}/").status_code, 404)
        self.as_(self.boss)
        self.assertEqual(self.client.get(CHECKS).status_code, 403)
        self.assertEqual(self.client.post(CHECKS, self.body(), format="json").status_code, 403)
        self.as_(self.maker)
        self.switch.upgrades_enabled = False
        self.switch.save()
        self.assertGreaterEqual(self.client.get(CHECKS).status_code, 400)


class _Own(_Base):
    checks = True

    def setUp(self):
        super().setUp()
        self.dev = self.devs[0]
        self.a = self.own("a", "contains", "up")
        self.b = self.own("b", "lines")
        for name, value in (("probe", None), ("gathered", True), ("snapshot", ({"snmp": False}, ""))):
            p = mock.patch(f"integrations.upgrade_checks.{name}", return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def own(self, name, expect, text="", **kw):
        return UpgradeCheck.objects.create(
            tenant=self.tenant, platform=self.platform, name=name, command=f"show {name}",
            expect=expect, text=text, **kw)

    def run_(self, **kw):
        job = self.go([self.dev], first_devices=0, settle_minutes=1, **kw)
        self.tick(job)
        return job, len(self.launch)

    def says(self, n, *lines):
        self.printed[str(n)] = "".join(SAY.format(x) for x in lines)

    def finish(self, job, *states):
        """The runner ends, and Danbyte has looked at the device itself."""
        self.end(job, *states)
        job.devices.filter(phase="after").update(snmp=False)
        self.tick(job)
        return job.devices.get()


class Flow(_Own):
    def test_what_is_sent_and_said(self):
        self.own("off", "contains", "x", enabled=False)
        job, n = self.run_()
        sent = self.launch[-1]["extra_vars"]["upgrade"]["checks"]
        self.assertEqual((sent["before"], sent["minutes"]), (True, 1))
        self.assertEqual(sent["list"], [
            {"id": "1", "name": "a", "command": "show a", "expect": "contains", "text": "up",
             "lines": None},
            {"id": "2", "name": "b", "command": "show b", "expect": "lines", "text": "",
             "lines": None}])
        self.says(n, "1 before ok", "2 before ok 4 lines", "1 after ok", "2 after ok 4 lines",
                  "9 after bad")
        row = self.finish(job)
        self.assertEqual((row.status, row.own[1]["lines"]), ("succeeded", 4))
        self.assertIn({"key": "own", "ok": True, "text": "2 own checks passed.", "names": [],
                       "more": 0}, row.findings)
        seen = self.client.get(f"{URL}{job.pk}/").json()["devices"][0]["own"]
        self.assertEqual(seen[1], {"name": "b", "before": "good", "after": "good",
                                   "said": "4 lines"})

    def test_not_good_before(self):
        job, n = self.run_()
        self.says(n, "1 before bad It is not in the answer")
        self.tick(job)
        row = job.devices.get()
        self.assertEqual(row.status, "failed")
        self.assertIn("Nothing was installed. Your own check didn't pass", row.detail)
        self.assertEqual(row.deploy_run.status, "failed")

    def test_not_good_after_and_again(self):
        job, n = self.run_()
        self.says(n, "1 before ok", "2 before ok 4 lines", "1 after ok", "2 after bad 3 lines")
        row = self.finish(job)
        self.assertEqual((row.status, row.phase), ("failed", "after"))
        self.assertIn("1 own check didn't pass", row.detail)
        self.assertEqual([f["names"] for f in row.findings if f["key"] == "own"], [["b"]])
        # Danbyte read the new version since. The runner looks again, against the first count.
        type(self.dev).objects.update(software_version="2")
        self.act(job, "retry")
        self.assertEqual(len(self.launch), n + 1)
        sent = self.launch[-1]["extra_vars"]["upgrade"]["checks"]
        self.assertEqual((sent["before"], sent["list"][1]["lines"]), (False, 4))
        self.says(n + 1, "1 after ok", "2 after ok 4 lines")
        row = self.finish(job)
        self.assertEqual((row.status, row.from_version), ("succeeded", "1"))
        self.assertEqual([(o["before"], o["after"]) for o in row.own], [("good", "good")] * 2)

    def test_a_runner_that_does_not_know_them(self):
        job, _n = self.run_()
        row = self.finish(job)
        self.assertEqual(row.status, "succeeded")
        found = [f for f in row.findings if f["key"] == "own_silent"]
        self.assertEqual((found[0]["ok"], found[0]["names"]), (None, ["a", "b"]))

    def test_none_without_the_checks_of_danbyte(self):
        job, _n = self.run_(check_devices=False)
        self.assertEqual(self.launch[-1]["extra_vars"]["upgrade"]["checks"]["list"], [])
        self.assertEqual(job.devices.get().own, [])

    def test_going_back_counts_against_the_first_time(self):
        job, n = self.run_()
        self.says(n, "1 before ok", "2 before ok 4 lines", "1 after bad", "2 after ok 5 lines")
        self.finish(job)
        old = type(self.image).objects.create(
            tenant=self.tenant, platform=self.platform, version="1", file_name="one.bin",
            checksum="b" * 64)
        self.assertTrue(old.pk)
        self.act(job, "approve", self.boss, code=400)
        made = self.client.post(f"{URL}{job.pk}/go-back/", {"config": False}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        back = UpgradeJob.objects.get(pk=made.json()["upgrades"][0]["id"])
        row = back.devices.get()
        self.assertEqual([(o["lines"], o["before"], o["after"]) for o in row.own],
                         [(None, None, None), (4, None, None)])


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "upgrade-report"}})
class Report(_Own):
    def html(self, job, **body):
        """What the PDF is made of."""
        html = {}
        with mock.patch("api.reports.kinds.upgrade.run_with_deadline",
                        side_effect=lambda f, s, timeout, **k: html.update(k) or b"%PDF-"):
            r = self.client.post(f"{URL}{job.pk}/report/", body, format="json")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "application/pdf"), r.content)
        return html["html"]

    def test_what_is_in_it(self):
        job, n = self.run_()
        self.says(n, "1 before ok", "1 after ok", "2 before ok 4 lines", "2 after bad <b>3</b>")
        self.finish(job)
        text = self.html(job)
        for part in ("sw0", "two.bin", "a" * 64, "by boss", "Your own checks", "&lt;b&gt;3",
                     "Checks after the install", "<b>Tenant</b>", "class='pill'"):
            self.assertIn(part, text)
        self.assertNotIn("<b>3</b>", text)
        self.assertNotIn("class='cover", text)

    def test_what_the_reader_picks(self):
        from api.models import SensitivityLabel

        job, n = self.run_()
        self.says(n, "1 before ok", "1 after ok", "2 before ok", "2 after ok")
        self.finish(job)
        label = SensitivityLabel.objects.filter(tenant=self.tenant).first() or \
            SensitivityLabel.objects.create(tenant=self.tenant, name="Internal")
        body = {"title": "Night <1>", "sections": ["devices"], "options": {
            "cover": True, "orientation": "landscape", "sensitivity_label": str(label.pk)}}
        # Only a label that the reader may view.
        r = self.client.post(f"{URL}{job.pk}/report/", body, format="json")
        self.assertEqual((r.status_code, list(r.json())), (400, ["options"]))
        grant(self.maker, self.tenant, "sensitivitylabel", ["view"])
        text = self.html(job, **body)
        for part in ("Night &lt;1&gt;", "<h2>Devices</h2>", "Software upgrade of 1 device",
                     f"<span class='marking-name'>{label.name}</span>", "size:297.000mm 210.000mm"):
            self.assertIn(part, text)
        self.assertNotIn("<h2>Your own checks</h2>", text)
        r = self.client.post(f"{URL}{job.pk}/report/", {"sections": ["secrets"]}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_a_real_one_and_who_may(self):
        job = self.go([self.dev])
        url = f"{URL}{job.pk}/report/"
        self.assertEqual([s["key"] for s in self.client.get(url).json()["sections"]],
                         ["upgrade", "devices", "checks", "own"])
        cost = self.client.post(f"{url}?estimate=1", {}, format="json").json()
        self.assertEqual(cost["mode"], "now")
        link = self.client.post(f"{url}?print=1", {}, format="json").json()["url"]
        r = self.client.get(link)
        self.assertEqual(r.status_code, 200, link)
        self.assertTrue(r.getvalue().startswith(b"%PDF"))
        self.as_(self.user("nobody"))
        for call in (self.client.get(url), self.client.post(url, {}, format="json"),
                     self.client.get(link)):
            self.assertEqual(call.status_code, 403)

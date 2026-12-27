"""Software images and software targets (#395)."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APITestCase

from api.models import (
    Cluster,
    ClusterType,
    Device,
    DeviceRole,
    DeviceType,
    Platform,
    Site,
    SoftwareImage,
    SoftwareTarget,
    VirtualMachine,
)
from auth_api.models import ObjectPermission, UserProfile
from compliance.engine import evaluate, evaluate_for_object
from compliance.models import ComplianceRule
from core.models import Organization, Tenant

IMAGES = "/api/software-images/"
TARGETS = "/api/software-targets/"


class SoftwareBase(APITestCase):
    def setUp(self):
        org = Organization.objects.create(name="Acme", slug="acme")
        self.tenant = Tenant.objects.create(org=org, name="Acme", slug="acme")
        self.other = Tenant.objects.create(org=org, name="Other", slug="other")
        self.ios = Platform.objects.create(
            tenant=self.tenant, name="IOS-XE", slug="ios-xe", target_version="17.9.5")
        self.big = DeviceType.objects.create(tenant=self.tenant, name="C9500", model="C9500", platform=self.ios)
        self.small = DeviceType.objects.create(tenant=self.tenant, name="C9200", model="C9200")
        self.core = DeviceRole.objects.create(tenant=self.tenant, name="Core", slug="core")
        self.rome = Site.objects.create(tenant=self.tenant, name="Rome")
        self.oslo = Site.objects.create(tenant=self.tenant, name="Oslo")
        self.admin = get_user_model().objects.create_superuser("admin", "a@b.c", "pw")
        self.login(self.admin)

    def login(self, user):
        self.client.force_login(user)
        sess = self.client.session
        sess["current_tenant_id"] = str(self.tenant.id)
        sess.save()

    def limited(self, types, actions, sites=()):
        user = get_user_model().objects.create_user("limited", password="x")
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.tenants.add(self.tenant)
        perm = ObjectPermission.objects.create(
            name="limited", object_types=types, actions=actions)
        perm.users.add(user)
        perm.tenants.add(self.tenant)
        perm.sites.set(sites)
        self.login(user)
        return user

    def device(self, name, version="", **kw):
        kw.setdefault("platform", self.ios)
        return Device.objects.create(tenant=self.tenant, name=name, software_version=version, **kw)

    def image(self, version="17.9.5", **kw):
        return SoftwareImage.objects.create(
            tenant=self.tenant, platform=kw.pop("platform", self.ios), version=version, **kw)

    def target(self, version, **kw):
        return SoftwareTarget.objects.create(
            tenant=self.tenant, platform=kw.pop("platform", self.ios), version=version, **kw)

    def post(self, url, body, status=201):
        r = self.client.post(url, body, format="json")
        self.assertEqual(r.status_code, status, r.content)
        return r.json()


class SoftwareImageApiTests(SoftwareBase):
    def test_round_trip(self):
        got = self.post(IMAGES, {
            "platform_id": str(self.ios.id), "version": " 17.9.5 ", "status": "recommended",
            "file_name": "cat9k_iosxe.17.09.05.SPA.bin", "size_bytes": 5_000_000_000,
            "checksum": "AB" * 64, "source_url": "scp://files@store.example.com/ios/cat9k.bin",
            "device_type_ids": [str(self.big.id)],
        })
        self.assertEqual(got["version"], "17.9.5")
        self.assertEqual((got["checksum"], got["checksum_type"]), ("ab" * 64, "SHA-512"))
        self.assertEqual(got["platform"], {"id": str(self.ios.id), "name": "IOS-XE"})
        self.assertEqual([t["name"] for t in got["device_types"]], ["C9500"])

    def test_refuses_what_can_not_be_right(self):
        base = {"platform_id": str(self.ios.id), "version": "1"}
        for field, value in (
            ("checksum", "xyz"), ("checksum", "ab"), ("version", " "),
            ("file_name", "../image.bin"), ("status", "golden"), ("size_bytes", -1),
            ("source_url", "javascript:alert(1)"), ("source_url", "image.bin"),
            ("source_url", "scp://me:secret@store/image.bin"),
            ("release_notes_url", "javascript:alert(1)"),
        ):
            with self.subTest(field=field, value=value):
                self.assertIn(field, self.post(IMAGES, {**base, field: value}, 400))

    def test_the_same_file_twice_is_a_field_error(self):
        self.image(file_name="a.bin")
        body = {"platform_id": str(self.ios.id), "version": "17.9.5"}
        self.assertIn("file_name", self.post(IMAGES, {**body, "file_name": "a.bin"}, 400))
        self.post(IMAGES, {**body, "file_name": "b.bin"})
        self.post(IMAGES, body)
        self.assertIn("version", self.post(IMAGES, body, 400))

    def test_another_tenant_stays_out(self):
        theirs = Platform.objects.create(tenant=self.other, name="X", slug="x")
        img = SoftwareImage.objects.create(tenant=self.other, platform=theirs, version="1")
        self.assertEqual(self.client.get(IMAGES).json()["results"], [])
        self.assertEqual(self.client.get(f"{IMAGES}{img.id}/").status_code, 404)
        self.assertIn("platform_id", self.post(
            IMAGES, {"platform_id": str(theirs.id), "version": "1"}, 400))
        foreign = DeviceType.objects.create(tenant=self.other, name="theirs")
        self.assertIn("device_type_ids", self.post(IMAGES, {
            "platform_id": str(self.ios.id), "version": "1",
            "device_type_ids": [str(foreign.id)]}, 400))

    def test_filters(self):
        self.image("1", status="blocked")
        self.image("2").device_types.set([self.big])
        self.image("3").device_types.set([self.big, self.small])

        def versions(query):
            r = self.client.get(f"{IMAGES}?{query}")
            self.assertEqual(r.status_code, 200, r.content)
            return [x["version"] for x in r.json()["results"]]

        self.assertEqual(versions(""), ["3", "2", "1"])
        self.assertEqual(versions("status=blocked"), ["1"])
        self.assertEqual(versions(f"device_type={self.small.id}"), ["3", "1"])
        self.assertEqual(versions("version=2"), ["2"])
        self.assertEqual(self.client.get(f"{IMAGES}?status=x").status_code, 400)
        self.assertEqual(self.client.get(f"{IMAGES}?platform=x").status_code, 400)

    def test_counts_what_runs_it_and_only_what_may_be_seen(self):
        img = self.image("17.9.5")
        self.device("a", "17.9.5", site=self.rome)
        self.device("b", "17.9.5", site=self.oslo)
        self.device("typed", "17.9.5", platform=None, device_type=self.big, site=self.rome)
        self.device("old", "17.6.1", site=self.rome)
        got = self.client.get(f"{IMAGES}{img.id}/").json()
        self.assertEqual((got["device_count"], got["vm_count"]), (3, 0))
        # An image for one device type counts only that type.
        typed = self.image("17.9.5", file_name="big.bin")
        typed.device_types.set([self.big])
        self.assertEqual(self.client.get(f"{IMAGES}{typed.id}/").json()["device_count"], 1)
        user = self.limited(["device"], ["view"], [self.rome])
        everywhere = ObjectPermission.objects.create(
            name="images", object_types=["softwareimage"], actions=["view"])
        everywhere.users.add(user)
        got = self.client.get(f"{IMAGES}{img.id}/").json()
        self.assertEqual(got["device_count"], 2)

    def test_the_list_asks_the_same_however_long_it_is(self):
        def queries():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(IMAGES).status_code, 200)
            return len(ctx)

        self.image("1").device_types.set([self.big])
        queries()
        few = queries()
        for n in range(2, 12):
            self.image(str(n)).device_types.set([self.big])
        self.assertEqual(queries(), few)

    def test_needs_the_right(self):
        img = self.image()
        self.limited(["platform"], ["view"])
        self.assertEqual(self.client.get(IMAGES).status_code, 403)
        self.assertEqual(self.client.delete(f"{IMAGES}{img.id}/").status_code, 403)

    def test_bulk_status(self):
        a, b = self.image("1"), self.image("2")
        r = self.client.post(f"{IMAGES}bulk-update/", {
            "ids": [str(a.id), str(b.id)], "fields": {"status": "deprecated"}}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(set(SoftwareImage.objects.values_list("status", flat=True)),
                         {"deprecated"})


class SoftwareTargetRuleTests(SoftwareBase):
    def test_site_beats_role_beats_type_beats_platform(self):
        everything = {"device_type": self.big, "role": self.core, "site": self.rome}
        d = self.device("d", "1", **everything)
        want = [("17.9.5", [])]
        for version, scope in (
            ("t", ["device_type"]), ("r", ["role"]), ("rt", ["role", "device_type"]),
            ("s", ["site"]), ("st", ["site", "device_type"]), ("sr", ["site", "role"]),
            ("srt", ["site", "role", "device_type"]),
        ):
            self.target(version, **{f: everything[f] for f in scope})
            want.append((version, scope))
            got = self.client.get(f"/api/devices/{d.id}/").json()["software_target"]
            self.assertEqual((got["version"], got["set_for"]), want[-1])
            # The query agrees with the object.
            d.software_version = version
            d.save()
            on = self.client.get("/api/devices/?software_target=on").json()["results"]
            self.assertEqual([x["name"] for x in on], ["d"])

    def test_a_target_that_does_not_fit_changes_nothing(self):
        other = Platform.objects.create(tenant=self.tenant, name="EOS", slug="eos")
        self.target("9", platform=other, site=self.rome)
        self.target("8", site=self.oslo)
        self.target("7", site=self.rome, role=self.core)
        d = self.device("d", "17.9.5", site=self.rome)
        got = self.client.get(f"/api/devices/{d.id}/").json()["software_target"]
        self.assertEqual(got, {"version": "17.9.5", "set_for": []})
        self.assertEqual(self.client.get("/api/devices/?software_target=on").json()["count"], 1)

    def test_platform_of_the_device_type_counts(self):
        self.target("9", device_type=self.big)
        d = self.device("d", "9", platform=None, device_type=self.big)
        self.assertEqual(
            self.client.get(f"/api/devices/{d.id}/").json()["software_target"]["version"], "9")
        self.assertEqual(self.client.get("/api/devices/?software_target=on").json()["count"], 1)

    def test_vms_follow_role_and_site_but_not_a_device_type(self):
        ct = ClusterType.objects.create(tenant=self.tenant, name="E", slug="e")
        cl = Cluster.objects.create(tenant=self.tenant, name="c", type=ct)
        vm = VirtualMachine.objects.create(
            tenant=self.tenant, name="vm", cluster=cl, platform=self.ios, role=self.core,
            site=self.rome, software_version="r")
        self.target("t", device_type=self.big, role=self.core, site=self.rome)
        self.target("r", role=self.core)
        got = self.client.get(f"/api/virtual-machines/{vm.id}/").json()["software_target"]
        self.assertEqual(got, {"version": "r", "set_for": ["role"]})
        r = self.client.get("/api/virtual-machines/?software_target=on")
        self.assertEqual(r.json()["count"], 1)

    def test_the_table_row_has_it_in_a_fixed_number_of_queries(self):
        self.target("9", site=self.rome)

        def table():
            with CaptureQueriesContext(connection) as ctx:
                r = self.client.get("/api/devices/?view=table")
            self.assertEqual(r.status_code, 200, r.content)
            return len(ctx), r.json()["results"]

        self.device("d0", "9", site=self.rome)
        table()
        few, rows = table()
        self.assertEqual(rows[0]["software_target"], {"version": "9", "set_for": ["site"]})
        for n in range(1, 8):
            self.device(f"d{n}", "9", site=self.rome)
        self.assertEqual(table()[0], few)

    def test_compliance_judges_the_same_target(self):
        self.target("9", site=self.rome)
        self.device("rome-on", "9", site=self.rome)
        off = self.device("rome-off", "17.9.5", site=self.rome)
        self.device("oslo-on", "17.9.5", site=self.oslo)
        rule = ComplianceRule.objects.create(
            tenant=self.tenant, name="t", object_type="device", check_type="software_target")
        found = evaluate(self.tenant, rules=[rule])["violations"]
        self.assertEqual([(v["object_repr"], v["detail"]) for v in found],
                         [("rome-off", "Running 17.9.5, target 9")])
        self.assertTrue(evaluate_for_object(self.tenant, "device", off))

    def test_versions_view_counts_who_is_off(self):
        self.target("9", site=self.rome)
        self.device("rome", "17.9.5", site=self.rome)
        self.device("oslo", "17.9.5", site=self.oslo)
        self.device("done", "9", site=self.rome)
        rows = {r["version"]: r for r in
                self.client.get("/api/lifecycle/versions/").json()["results"]}
        self.assertEqual((rows["17.9.5"]["on_target"], rows["17.9.5"]["off_target"]), (False, 1))
        self.assertEqual(rows["17.9.5"]["devices"], 2)
        self.assertEqual((rows["9"]["on_target"], rows["9"]["off_target"]), (True, 0))


class SoftwareTargetApiTests(SoftwareBase):
    def body(self, **kw):
        return {"platform_id": str(self.ios.id), "version": "9", **kw}

    def test_round_trip_and_one_per_scope(self):
        got = self.post(TARGETS, self.body(site_id=str(self.rome.id), role_id=str(self.core.id)))
        self.assertEqual((got["site"]["name"], got["role"]["name"], got["device_type"]),
                         ("Rome", "Core", None))
        self.post(TARGETS, self.body(site_id=str(self.rome.id), role_id=str(self.core.id)), 400)
        self.post(TARGETS, self.body(site_id=str(self.rome.id)))
        r = self.client.patch(f"{TARGETS}{got['id']}/", {"role_id": None}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_needs_something_to_be_for(self):
        self.post(TARGETS, self.body(), 400)

    def test_another_tenants_objects_are_refused(self):
        theirs = Site.objects.create(tenant=self.other, name="X")
        self.assertIn("site_id", self.post(TARGETS, self.body(site_id=str(theirs.id)), 400))

    def test_a_blocked_version_is_no_target(self):
        self.image("9", status="blocked")
        self.assertIn("version", self.post(TARGETS, self.body(site_id=str(self.rome.id)), 400))
        r = self.client.patch(f"/api/platforms/{self.ios.id}/", {"target_version": "9"},
                              format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("target_version", r.json())
        # A second file of it that may be used is enough.
        self.image("9", file_name="b.bin")
        self.post(TARGETS, self.body(site_id=str(self.rome.id)))

    def test_blocking_a_target_later_does_not_lock_the_platform(self):
        self.image("17.9.5", status="blocked")
        r = self.client.patch(f"/api/platforms/{self.ios.id}/",
                              {"target_version": "17.9.5", "description": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_the_image_must_fit_the_device_type(self):
        self.image("9").device_types.set([self.big])
        self.assertIn("version", self.post(
            TARGETS, self.body(device_type_id=str(self.small.id)), 400))
        self.post(TARGETS, self.body(device_type_id=str(self.big.id)))

    def test_a_site_editor_sets_only_their_own_site(self):
        shared = self.target("1", role=self.core)
        theirs = self.target("1", site=self.oslo)
        user = self.limited(["softwaretarget"], ["view", "add", "change", "delete"], [self.rome])
        catalog = ObjectPermission.objects.create(
            name="catalog", object_types=["platform", "site", "devicerole"], actions=["view"])
        catalog.users.add(user)
        seen = {r["id"] for r in self.client.get(TARGETS).json()["results"]}
        self.assertEqual(seen, {str(shared.id)})
        self.post(TARGETS, self.body(site_id=str(self.rome.id)))
        for url in (shared, theirs):
            r = self.client.patch(f"{TARGETS}{url.id}/", {"version": "2"}, format="json")
            self.assertIn(r.status_code, (403, 404))
        r = self.client.post(TARGETS, self.body(site_id=str(self.oslo.id)), format="json")
        self.assertIn(r.status_code, (400, 403))
        r = self.client.post(TARGETS, self.body(role_id=str(self.core.id)), format="json")
        self.assertIn(r.status_code, (400, 403))

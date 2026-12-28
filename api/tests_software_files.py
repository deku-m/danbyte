"""Attaching the file of a software image, and the link a device gets (#395)."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings

from api import software_files as F
from api.models import SoftwareImage
from api.tests_software_images import IMAGES, SoftwareBase
from core.models import DeploymentSettings

BODY = b"software " * 5000
SHA512, MD5 = (hashlib.new(n, BODY).hexdigest() for n in ("sha512", "md5"))


class SoftwareFiles(SoftwareBase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        o = override_settings(MEDIA_ROOT=self.media)
        o.enable()
        self.addCleanup(o.disable)
        p = mock.patch.object(F, "KEEP_FREE", 0)
        p.start()
        self.addCleanup(p.stop)
        self.image = SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.ios, version="17.9.5")
        self.url = f"{IMAGES}{self.image.pk}/file/"

    def attach(self, code=200, body=BODY, name="cat9k.bin", **data):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(self.url, {"file": SimpleUploadedFile(name, body), **data})
        self.assertEqual(r.status_code, code, r.content)
        self.image.refresh_from_db()
        return r.json()

    def stored(self):
        folder = os.path.join(self.media, "software-images")
        return os.listdir(folder) if os.path.isdir(folder) else []

    def address(self, url="https://danbyte.example"):
        ds = DeploymentSettings.load()
        ds.public_base_url = url
        ds.save()

    def fetch(self, link, method="get"):
        # A device: no session.
        return getattr(Client(), method)(link.replace("https://danbyte.example", ""))

    def test_it_measures_the_file(self):
        got = self.attach()
        self.assertEqual((got["has_file"], got["file_name"], got["size_bytes"], got["checksum"]),
                         (True, "cat9k.bin", len(BODY), SHA512))
        self.assertEqual(len(self.stored()), 1)
        self.assertNotIn("cat9k", self.stored()[0])
        r = self.client.get(self.url)
        self.assertEqual(b"".join(r.streaming_content), BODY)
        self.assertIn('filename="cat9k.bin"', r["Content-Disposition"])

    def test_the_checksum_of_the_vendor(self):
        self.assertEqual(self.attach(checksum=MD5.upper())["checksum"], MD5)
        said = self.attach(400, b"other", checksum=MD5)
        self.assertIn("another checksum", said["checksum"])
        self.assertEqual((self.image.checksum, len(self.stored())), (MD5, 1))
        self.attach(400, checksum="nonsense")

    def test_another_file_replaces_it(self):
        self.attach()
        old = self.stored()
        self.assertEqual(self.attach(body=b"new")["size_bytes"], 3)
        self.assertEqual(len(self.stored()), 1)
        self.assertNotEqual(self.stored(), old)

    def test_remove_and_delete(self):
        self.attach()
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.delete(self.url)
        self.assertEqual((r.status_code, r.json()["has_file"], r.json()["checksum"]),
                         (200, False, SHA512))
        self.assertEqual(self.stored(), [])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.attach()
        with self.captureOnCommitCallbacks(execute=True):
            self.ios.delete()
        self.assertEqual(self.stored(), [])

    def test_what_is_refused(self):
        self.assertEqual(self.client.post(self.url, {}).status_code, 400)
        self.attach(400, b"")
        with mock.patch.object(F, "MAX_BYTES", 10):
            self.attach(400)
        with mock.patch.object(F, "KEEP_FREE", 1 << 60):
            self.assertIn("too little space", self.attach(400)["file"])
        SoftwareImage.objects.create(
            tenant=self.tenant, platform=self.ios, version="17.9.5", file_name="cat9k.bin")
        self.assertIn("already has", self.attach(400)["file"])
        self.assertEqual(self.stored(), [])

    def test_what_was_measured_stays(self):
        self.attach()
        def patch(**data):
            return self.client.patch(
                f"{IMAGES}{self.image.pk}/", data, format="json").status_code

        self.assertEqual(patch(checksum="a" * 32), 400)
        self.assertEqual(patch(checksum=SHA512, status="blocked"), 200)

    def test_rights(self):
        self.attach()
        self.limited(["softwareimage"], ["view"])
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.attach(403)
        self.assertEqual(self.client.delete(self.url).status_code, 403)
        self.assertEqual(Client().get(self.url).status_code, 401)

    def test_not_of_another_tenant(self):
        SoftwareImage.objects.filter(pk=self.image.pk).update(tenant=self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.attach(404)

    def test_not_under_media(self):
        self.attach()
        self.assertEqual(self.client.get(f"/media/{self.image.file.name}").status_code, 404)

    def test_the_link_of_a_device(self):
        self.address()
        self.attach()
        link = F.link(self.image, 60)
        self.assertRegex(link, r"^https://danbyte\.example/api/software-files/[\w-]{48}/cat9k\.bin$")
        r = self.fetch(link)
        self.assertEqual((r.status_code, b"".join(r.streaming_content)), (200, BODY))
        self.assertEqual((r["Content-Length"], r["Content-Encoding"]), (str(len(BODY)), "identity"))
        r = self.fetch(link, "head")
        self.assertEqual((r.status_code, r["Content-Length"]), (200, str(len(BODY))))
        self.assertEqual(self.fetch(link, "post").status_code, 405)
        # Another image, name or time than was signed.
        self.assertEqual(self.fetch(link.replace("cat9k", "other")).status_code, 404)
        token = link.split("/")[-2]
        for i in (0, 23, 47):
            bad = token[:i] + ("A" if token[i] != "A" else "B") + token[i + 1:]
            self.assertEqual(self.fetch(link.replace(token, bad)).status_code, 404)
        self.assertEqual(self.fetch(link.replace(token, "x")).status_code, 404)
        self.assertEqual(self.fetch(F.link(self.image, -1)).status_code, 404)
        # Another file: the link was for the last one.
        self.attach(body=b"new")
        self.assertEqual(self.fetch(link).status_code, 404)

    def test_the_link_ends_with_the_tenant(self):
        self.address()
        self.attach()
        link = F.link(self.image, 60)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(is_active=False)
        self.assertEqual(self.fetch(link).status_code, 404)

    def test_why_a_device_cant_get_it(self):
        self.address("")
        self.assertEqual(F.why_no_link(self.image), "")
        self.attach()
        fresh = lambda: SoftwareImage.objects.get(pk=self.image.pk)  # noqa: E731
        self.assertIn("address of Danbyte is not set", F.why_no_link(fresh()))
        self.address()
        self.assertEqual(F.why_no_link(fresh()), "")
        shutil.rmtree(os.path.join(self.media, "software-images"))
        self.assertIn("Attach it again", F.why_no_link(fresh()))

    def test_backups_leave_it_out_and_keep_it(self):
        import tarfile

        from backups.engine import archive_media
        from backups.restore import restore_media

        self.attach()
        with open(os.path.join(self.media, "logo.png"), "w") as fh:
            fh.write("x")
        work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        tar = os.path.join(work, "m.tar")
        with override_settings(DANBYTE_BACKUP_DIR=work, PLUGIN_UPLOAD_DIR=""):
            archive_media(tar)
            with tarfile.open(tar) as t:
                self.assertEqual(t.getnames(), ["media/logo.png"])
            name = self.stored()
            for old, _live in restore_media(tar, "0123456789"):
                self.assertTrue(os.path.isdir(os.path.join(old, "software-images")))
                shutil.rmtree(old)
        self.assertEqual(self.stored(), name)
        self.assertTrue(os.path.exists(os.path.join(self.media, "logo.png")))
        with self.image.file.open("rb") as fh:
            self.assertEqual(fh.read(), BODY)

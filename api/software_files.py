"""The file of a software image, kept by Danbyte when somebody attaches it (#395).

Attaching is a choice: an image can also only name the address of a file in the
operator's own store. The file is under ``MEDIA_ROOT/software-images/`` with a
random name, never served from ``/media/`` and not in backups.

A device can't sign in, so an upgrade gives it a link that says which image it is
for and until when (:func:`link`). Nothing is stored for it: the link carries a
signature, over the checksum too, so that it ends when the file is replaced.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import shutil
import struct
import time
import uuid
from urllib.parse import quote

from django.conf import settings
from django.utils.crypto import salted_hmac

FOLDER = "software-images/"
MAX_BYTES = 8 * 1024 ** 3
#: Left free on the disk that Danbyte itself runs on.
KEEP_FREE = 2 * 1024 ** 3
PATH = "/api/software-files/"
_ALGORITHMS = {32: "md5", 40: "sha1", 64: "sha256", 96: "sha384", 128: "sha512"}
_SALT = "danbyte.software-file"
_SIGNED = 16


def path_for(_image, _filename) -> str:
    """``upload_to``: nothing of the name that was given."""
    return f"{FOLDER}{uuid.uuid4().hex}"


def clean_name(name: str) -> str:
    """The name to keep for an upload. ValueError when it is no name."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or name in (".", "..") or any(ord(c) < 32 for c in name) or len(name) > 255:
        raise ValueError("The file needs a name of at most 255 characters.")
    return name


def too_big(size: int) -> str:
    """Why a file of this size can't be kept, or ""."""
    if not size:
        return "The file is empty."
    if size > MAX_BYTES:
        return f"The file is larger than {MAX_BYTES // 1024 ** 3} GB."
    try:
        free = shutil.disk_usage(settings.MEDIA_ROOT).free
    except OSError:  # Not made yet, before the first upload.
        return ""
    if free < size + KEEP_FREE:
        return "There is too little space on the server of Danbyte for this file."
    return ""


def measure(upload, expected: str = "") -> str:
    """The checksum to keep: ``expected`` when the file has it, else its SHA-512.
    ValueError when the file is another one than ``expected`` says."""
    algorithm = _ALGORITHMS[len(expected)] if expected else "sha512"
    # Only to tell a wrong file; the vendor chooses the algorithm.
    found = hashlib.new(algorithm, usedforsecurity=False)
    for chunk in upload.chunks():
        found.update(chunk)
    if expected and found.hexdigest() != expected.lower():
        raise ValueError(
            "This file has another checksum, so it is not the right file or it was damaged. "
            f"It has {found.hexdigest()}.")
    return found.hexdigest()


# ── the link for a device ────────────────────────────────────────────────────


def _signature(image, until: bytes) -> bytes:
    return salted_hmac(_SALT, image.pk.bytes + until + image.checksum.encode(),
                       algorithm="sha256").digest()[:_SIGNED]


def why_no_link(image) -> str:
    """Why a device can't get the attached file, or "". An address of the
    operator's own goes before the file."""
    if image.source_url or not image.file:
        return ""
    # Asked for every device of an upgrade.
    if (known := getattr(image, "_why_no_link", None)) is None:
        known = image._why_no_link = _why_no_link(image)
    return known


def _why_no_link(image) -> str:
    from core.public_url import public_url

    if not image.file.storage.exists(image.file.name):
        return f"The attached file of {image} is gone. Attach it again."
    if not public_url():
        return ("The address of Danbyte is not set, so devices can't fetch the attached file. "
                "Set it under Settings, Network.")
    return ""


def link(image, seconds: int) -> str:
    """Where a device or runner fetches the attached file, for so long. Short, and
    without characters that a command line of a device could take for something."""
    from core.public_url import link as full

    until = struct.pack(">I", int(time.time()) + seconds)
    token = base64.urlsafe_b64encode(image.pk.bytes + until + _signature(image, until))
    return full(f"{PATH}{token.decode()}/{quote(image.file_name or 'image')}")


def image_of(token: str):
    """The image that a link is for, or None: wrong, too old, or replaced."""
    from .models import SoftwareImage

    try:
        raw = base64.b64decode(token, altchars=b"-_", validate=True)
    except ValueError:
        return None
    if len(raw) != 20 + _SIGNED:
        return None
    until = raw[16:20]
    if struct.unpack(">I", until)[0] < time.time():
        return None
    image = SoftwareImage.objects.select_related("tenant").filter(
        pk=uuid.UUID(bytes=raw[:16])).first()
    if image is None or not image.file or not image.tenant.is_active:
        return None
    return image if hmac.compare_digest(raw[20:], _signature(image, until)) else None


def response(image, method="GET"):
    """The file as a download; 404 when it is gone."""
    from django.http import FileResponse, Http404, HttpResponse

    try:
        size = image.file.size
        body = None if method == "HEAD" else image.file.open("rb")
    except OSError as exc:
        raise Http404 from exc
    name = image.file_name or "image"
    kind = "application/octet-stream"
    if body is None:
        resp = HttpResponse(content_type=kind)
        resp["Content-Length"] = str(size)
    else:
        resp = FileResponse(body, as_attachment=True, filename=name, content_type=kind)
    # Not packed on the way: devices want to know the size, and it is packed already.
    resp["Content-Encoding"] = "identity"
    resp["Cache-Control"] = "private, no-store"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp

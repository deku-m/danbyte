"""Software target (#395): the version a device or VM runs against the version
it should run.

``on``       the object's ``software_version`` equals its target;
``off``      both are set and they differ;
``unknown``  no version recorded, or no target (or there is no platform).

A device's platform is its effective platform: its own, else its device
type's. A VM has only its own.

The target is the platform's ``target_version``, unless a
:class:`~api.models.SoftwareTarget` of that platform fits the object: every
field it names (device type, role, site) is the object's. When several fit, one
that names the site wins, then one that names the role, then the device type
(:data:`WEIGHTS`). A VM has no device type, so a target that names one never
fits it. :class:`Targets` answers for objects, :func:`annotate` for a query.
"""
from __future__ import annotations

import re

from django.db.models import Case, CharField, F, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce

STATES = ("on", "off", "unknown")

#: What a target may name, and how much each counts. Powers of two: no two
#: sets of fields weigh the same, and a platform has one target per set.
WEIGHTS = {"site": 4, "role": 2, "device_type": 1}


def platform_of(obj):
    """The platform the object's version is judged against."""
    p = getattr(obj, "platform", None)
    if p is None and getattr(obj, "device_type_id", None):
        p = obj.device_type.platform
    return p


class Targets:
    """The software targets of one tenant, read once for many objects."""

    def __init__(self, tenant_id):
        from .models import SoftwareTarget

        self._by_platform: dict = {}
        rows = SoftwareTarget.objects.filter(tenant_id=tenant_id).order_by().values(
            "platform_id", "version", *(f"{f}_id" for f in WEIGHTS)
        )
        for r in rows:
            fields = tuple(f for f in WEIGHTS if r[f"{f}_id"] is not None)
            self._by_platform.setdefault(r["platform_id"], []).append(
                (sum(WEIGHTS[f] for f in fields), fields, r))
        for found in self._by_platform.values():
            found.sort(key=lambda t: -t[0])

    def of(self, obj) -> tuple[str, list[str]]:
        """``(version, fields)``: the target, and what the software target it
        comes from names - empty for the platform's own."""
        p = platform_of(obj)
        if p is None:
            return "", []
        for _weight, fields, r in self._by_platform.get(p.pk, ()):
            if all(getattr(obj, f"{f}_id", None) == r[f"{f}_id"] for f in fields):
                return r["version"], list(fields)
        return p.target_version or "", []


def targets_for(context, tenant_id) -> Targets:
    """The tenant's targets, read once per request - or once per serializer
    when there is no request (an export, a job)."""
    request = context.get("request")
    if request is None:
        kept = context.setdefault("_software_targets", {})
    else:
        kept = getattr(request, "_software_targets", None)
        if kept is None:
            kept = request._software_targets = {}
    if tenant_id not in kept:
        kept[tenant_id] = Targets(tenant_id)
    return kept[tenant_id]


def target_of(obj) -> str:
    """The version the object should run. A row of :func:`annotate` carries
    it; any other object asks."""
    found = getattr(obj, "_software_target", None)
    if found is None:
        found = Targets(obj.tenant_id).of(obj)[0]
        obj._software_target = found
    return found


def state_of(obj) -> str:
    version = obj.software_version or ""
    target = target_of(obj)
    if not version or not target:
        return "unknown"
    return "on" if version == target else "off"


def describe(obj) -> str:
    """One line for a result: ``Running 17.9.4a, target 17.9.5``."""
    version = obj.software_version or ""
    target = target_of(obj)
    running = f"Running {version}" if version else "No version recorded"
    return f"{running}, target {target}" if target else f"{running}, no target"


def mark_manual(attrs, instance) -> None:
    """A person changing the version through the API makes it theirs: the
    integration stamp goes, so no sync overwrites it (#451 adds the source)."""
    from .software_versions import mark_manual as _mark

    _mark(attrs, instance)


def _target_expr(model):
    """The target as a column. The device's own platform wins even when it has
    no target."""
    from .models import SoftwareTarget

    if model._meta.model_name == "device":
        own = Case(
            When(platform__isnull=False, then=F("platform__target_version")),
            default=Coalesce(F("device_type__platform__target_version"), Value("")),
            output_field=CharField(),
        )
        platform = Coalesce(OuterRef("platform_id"), OuterRef("device_type__platform_id"))
        fits = Q(device_type__isnull=True) | Q(device_type_id=OuterRef("device_type_id"))
    else:
        own = Coalesce(F("platform__target_version"), Value(""), output_field=CharField())
        platform = OuterRef("platform_id")
        fits = Q(device_type__isnull=True)
    if not SoftwareTarget.objects.exists():
        return own
    weight = Value(0)
    for field, n in WEIGHTS.items():
        weight = weight + Case(When(**{f"{field}__isnull": False}, then=Value(n)),
                               default=Value(0))
        if field != "device_type":
            fits &= Q(**{f"{field}__isnull": True}) | Q(**{f"{field}_id": OuterRef(f"{field}_id")})
    best = (
        SoftwareTarget.objects.filter(fits, platform_id=platform)
        .order_by(weight.desc()).values("version")[:1]
    )
    return Coalesce(Subquery(best), own, output_field=CharField())


def state_q(state: str) -> Q:
    """A filter on a queryset annotated by :func:`annotate`."""
    known = ~Q(software_version="") & ~Q(_software_target="")
    if state == "on":
        return known & Q(software_version=F("_software_target"))
    if state == "off":
        return known & ~Q(software_version=F("_software_target"))
    if state == "unknown":
        return ~known
    raise ValueError(state)


def annotate(qs):
    return qs.annotate(_software_target=_target_expr(qs.model))


def apply_filter(qs, request):
    """``?software_target=on|off|unknown`` on a device or VM list; an unknown
    value is a 400."""
    raw = request.query_params.get("software_target") if request else None
    if not raw:
        return qs
    from rest_framework.exceptions import ValidationError

    if raw not in STATES:
        raise ValidationError({"software_target": f"One of {', '.join(STATES)}."})
    return annotate(qs).filter(state_q(raw))


# ─── Images ────────────────────────────────────────────────────────────────

#: Hexadecimal digits of a checksum → what made it.
CHECKSUMS = {32: "MD5", 40: "SHA-1", 64: "SHA-256", 96: "SHA-384", 128: "SHA-512"}

SOURCE_SCHEMES = ("http", "https", "scp", "sftp", "ftp", "tftp")

_HEX = re.compile(r"[0-9a-f]+")


def clean_checksum(value: str) -> str:
    """A checksum as it is stored; ValueError with what is wrong."""
    value = "".join((value or "").split()).lower()
    if value and (not _HEX.fullmatch(value) or len(value) not in CHECKSUMS):
        raise ValueError("Enter an MD5, SHA-1, SHA-256, SHA-384 or SHA-512 checksum.")
    return value


def clean_source_url(value: str) -> str:
    """The address of an image; ValueError with what is wrong. Never one with
    a password: everybody who may see the image would read it."""
    from urllib.parse import urlsplit

    value = (value or "").strip()
    if not value:
        return ""
    try:
        url = urlsplit(value)
        host, password = url.hostname, url.password
    except ValueError:
        raise ValueError("Enter a full address, such as https://files.example.com/image.bin.") \
            from None
    if url.scheme.lower() not in SOURCE_SCHEMES or not host or re.search(r"\s", value):
        raise ValueError(
            f"Enter a full address that starts with {', '.join(SOURCE_SCHEMES[:-1])} "
            f"or {SOURCE_SCHEMES[-1]}.")
    if password is not None:
        raise ValueError("Leave the password out of the address.")
    return value


def why_not_target(platform, version: str, device_type=None) -> str:
    """Why ``version`` can't be a target on ``platform``, or an empty string. A
    version without an image may be one: the image list need not be complete."""
    from .models import SoftwareImage, SoftwareImageStatus

    if not version:
        return ""
    images = list(SoftwareImage.objects.filter(platform=platform, version=version)
                  .prefetch_related("device_types"))
    if not images:
        return ""
    if all(i.status == SoftwareImageStatus.BLOCKED for i in images):
        return f"{version} is blocked under Software images."
    if device_type is not None and not any(
        not i.device_types.all() or device_type in i.device_types.all()
        for i in images if i.status != SoftwareImageStatus.BLOCKED
    ):
        return f"No image of {version} is for the {device_type.name}."
    return ""


def image_for(images, device_type):
    """``(image, why not)``: the one of ``images`` (of one platform and version,
    with their device types) to install on a ``device_type``. One made for the
    type goes before one for every type, then the better status."""
    from .models import SoftwareImageStatus

    version = images[0].version if images else ""
    usable = [i for i in images if i.status != SoftwareImageStatus.BLOCKED]
    if images and not usable:
        return None, f"{version} is blocked under Software images."
    order = [SoftwareImageStatus.RECOMMENDED, SoftwareImageStatus.ALLOWED,
             SoftwareImageStatus.DEPRECATED]
    fits = []
    for i in usable:
        types = {t.pk for t in i.device_types.all()}
        if not types or device_type.pk in types:
            fits.append((not types, order.index(i.status), i.file_name, str(i.pk), i))
    if not fits:
        return None, f"There is no software image of this version for the {device_type.name}."
    return min(fits, key=lambda f: f[:4])[4], ""

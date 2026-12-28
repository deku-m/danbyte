"""Which attached software files nothing needs any more (#395).

Only a proposal: nothing is ever removed by itself. A file is still needed when

* an upgrade that isn't finished installs it;
* a device or a virtual machine runs its version, or should, by a target;
* its image is marked as recommended;
* a device was upgraded from it less than :data:`DAYS` days ago, and may go back;
* it was attached less than :data:`DAYS` days ago.
"""
from __future__ import annotations

import shutil
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.db.models.functions import Coalesce
from django.utils import timezone

DAYS = 30


def in_upgrade(tenant) -> set:
    """``{(platform id, version)}`` of the upgrades that aren't finished."""
    from integrations.models import UpgradeDevice, UpgradeJob

    jobs = UpgradeJob.objects.filter(tenant=tenant)
    open_ones = jobs.exclude(status__in=UpgradeJob.FINAL)
    # A cancelled one can still be busy with a device.
    busy = UpgradeDevice.objects.filter(job__tenant=tenant, status="running")
    return {*open_ones.values_list("platform_id", "version"),
            *busy.values_list("job__platform_id", "job__version")}


def _running(tenant) -> set:
    """``{(platform id, version, device type id)}`` of every device and virtual machine,
    also the ones that the reader can't see: their file is needed too."""
    from .models import Device, VirtualMachine

    devices = Device.objects.filter(tenant=tenant).exclude(software_version="").annotate(
        _on=Coalesce("platform_id", "device_type__platform_id"))
    vms = VirtualMachine.objects.filter(tenant=tenant).exclude(software_version="").annotate(
        _on=F("platform_id"))
    return {*devices.order_by().values_list("_on", "software_version", "device_type_id").distinct(),
            *((p, v, None) for p, v in vms.order_by().values_list("_on", "software_version")
              .distinct())}


def why_needed(tenant, images) -> dict:
    """``{image id: why, or ""}``. ``images`` with their device types."""
    from integrations.models import UpgradeDevice

    from .models import Platform, SoftwareTarget

    since = timezone.now() - timedelta(days=DAYS)
    busy, running = in_upgrade(tenant), _running(tenant)
    targets = {*Platform.objects.filter(tenant=tenant).exclude(target_version="")
               .values_list("pk", "target_version"),
               *SoftwareTarget.objects.filter(tenant=tenant).values_list("platform_id", "version")}
    left = set(UpgradeDevice.objects.filter(
        job__tenant=tenant, started_at__gte=since, phase__in=("install", "after"))
        .values_list("job__platform_id", "from_version"))

    def why(image) -> str:
        key = (image.platform_id, image.version)
        types = {t.pk for t in image.device_types.all()}
        if key in busy:
            return "An upgrade that isn't finished needs it."
        if any((p, v) == key and (not types or t in types) for p, v, t in running):
            return "It is in use."
        if key in targets:
            return "It is a target version."
        if image.status == "recommended":
            return "It is recommended."
        if key in left:
            return f"Devices came from it less than {DAYS} days ago, and may go back."
        try:
            new = image.file.storage.get_modified_time(image.file.name) >= since
        except OSError:  # Gone already.
            new = False
        return f"It was attached less than {DAYS} days ago." if new else ""

    return {i.pk: why(i) for i in images}


def summary(tenant, images, may_change) -> dict:
    """``images`` that the reader can see, ``may_change`` those they can change."""
    rows = [i for i in images.exclude(file="")]
    needed = why_needed(tenant, rows)
    mine = set(may_change.filter(pk__in=needed).values_list("pk", flat=True))
    try:
        free = shutil.disk_usage(settings.MEDIA_ROOT).free if mine else None
    except OSError:
        free = None
    return {
        "count": len(rows), "bytes": sum(i.size_bytes or 0 for i in rows), "free_bytes": free,
        "files": [{"id": str(i.pk), "version": i.version, "file_name": i.file_name,
                   "platform": i.platform.name, "bytes": i.size_bytes or 0,
                   "needed": needed[i.pk], "removable": i.pk in mine} for i in rows]}

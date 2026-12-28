"""A new backup of a device's configuration before its upgrade (#395).

Oxidized makes and keeps it (:mod:`oxidized.fresh`), Danbyte only asks for it and
waits. Without a new backup nothing is installed: the device fails, and can be
tried again. It is asked for when a device starts, in the phase *before*, and
looked for every minute.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("danbyte.deploy")

#: How long Oxidized may take: it does some devices at a time, and tries again.
MINUTES = 15
#: Not looked for again within this time.
LOOK_SECONDS = 50


def why_no_devices(tenant, devices) -> str:
    """Why these devices can't be backed up, or ""."""
    from oxidized.fresh import links_of

    from .toggles import integration_enabled

    if not integration_enabled(tenant, "oxidized"):
        return "Oxidized is turned off under Settings → Integrations."
    have = links_of(tenant, [d.pk for d in devices])
    without = [d.name or str(d.pk) for d in devices if d.pk not in have]
    if not without:
        return ""
    more = f" and {len(without) - 5} more" if len(without) > 5 else ""
    return f"Oxidized has no configuration of {', '.join(without[:5])}{more}."


def begin(job, row) -> dict:
    """What a row starts with, and the question to Oxidized once it is saved."""
    _later(job, row)
    return {"state": "asked", "looked": timezone.now().isoformat()}


def settled(row, now=None) -> bool:
    """Whether the backup is made, or won't be anymore."""
    late = (now or timezone.now()) >= row.started_at + timedelta(minutes=MINUTES)
    return row.backup.get("state") != "asked" or late or row.device is None


def why_not(row) -> str:
    if row.backup.get("state") == "done":
        return ""
    why = row.backup.get("why") or f"Oxidized made no new one within {MINUTES} minutes."
    return f"The configuration was not backed up, so nothing was installed. {why}"


def look_again(job, row) -> None:
    looked = datetime.fromisoformat(row.backup["looked"])
    if looked > timezone.now() - timedelta(seconds=LOOK_SECONDS):
        return
    row.backup["looked"] = timezone.now().isoformat()
    row.save(update_fields=["backup", "updated_at"])
    _later(job, row)


def _later(job, row) -> None:
    args, tenant_id = (str(row.pk), row.attempt), job.tenant_id

    def go():
        try:
            from jobs import followups

            followups.enqueue(fetch, *args, kind="upgrade-backup", tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - Redis down: from here
            try:
                fetch(*args)
            except Exception:  # noqa: BLE001 - the next tick looks again
                logger.exception("the backup of upgrade device %s could not be asked", args[0])

    transaction.on_commit(go)


def fetch(row_id, attempt) -> None:
    """Ask Oxidized for the backup, or see whether it is there. A background job;
    the upgrade goes on after it."""
    from oxidized import fresh
    from oxidized.client import OxidizedError, OxidizedNotFound

    from .models import UpgradeDevice
    from .toggles import integration_enabled
    from .upgrades import enqueue_advance

    def mine():
        return UpgradeDevice.objects.filter(
            pk=row_id, attempt=attempt, status="running", phase="before", backup__state="asked")

    row = mine().select_related("job__tenant", "job__started_by", "device").first()
    if row is None or row.device is None or row.device.tenant_id != row.job.tenant_id:
        return
    job, new = row.job, dict(row.backup)
    link = (fresh.links_of(job.tenant, [row.device_id]).get(row.device_id)
            if integration_enabled(job.tenant, "oxidized") else None)
    if link is None:
        new |= {"state": "failed", "why": "Oxidized doesn't have this device."}
    else:
        try:
            if "was" not in new:
                who = job.started_by.get_username() if job.started_by else ""
                new["was"] = fresh.ask(link, who, f"Before the upgrade to {job.version}")
            else:
                at, status = fresh.came(link, new["was"])
                if at:
                    new |= {"state": "done", "at": at, "why": ""}
                elif status and status not in ("never", "success"):
                    new["why"] = f"Oxidized said: {status}."
        except OxidizedNotFound:
            new |= {"state": "failed", "why": "Oxidized doesn't have this device."}
        except OxidizedError as exc:  # it may answer again in time
            new["why"] = f"Oxidized: {exc}"
    with transaction.atomic():
        now = mine().select_for_update().first()
        if now is None:
            return
        now.backup = {**now.backup, **new, "looked": now.backup.get("looked")}
        now.save(update_fields=["backup", "updated_at"])
        if new["state"] != "asked":
            enqueue_advance(job.pk, job.tenant_id)

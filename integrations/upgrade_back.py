"""Put devices back on the version they came from (#395).

It is an upgrade of its own, to the old version, with the same target and
settings. It starts right away and doesn't wait for a maintenance: this is for
when something is wrong now. The devices are measured against how they were
before the first upgrade, not against how they are while it is wrong.

The runner puts back the configuration too, from the file that it saved on the
device before the first install. Danbyte only knows the name of that file.

Who approved the first upgrade could see which versions its devices come from,
and with that approved the way back too. But only to the images as they were: the
new upgrade waits for an approval of its own when that approval has ended, or when the image of the old version
was changed since, or wasn't there yet.
"""
from __future__ import annotations

from django.utils import timezone

from . import upgrade_own, upgrades
from .models import UpgradeDevice, UpgradeJob

S = UpgradeJob.Status
#: Nothing starts by itself then.
WHEN = (S.PAUSED, S.FAILED, S.SUCCEEDED, S.CANCELLED)


def why_not(job, user) -> str:
    """Why ``user`` may not do this, or "". What it needs is what Start needs;
    each device is looked at in :func:`_sort`."""
    from auth_api import rbac

    from .script_targets import may_start

    if not rbac.has_action(user, job.tenant, upgrades.SLUG, "run"):
        return "You need the right to run software upgrades."
    if job.platform is None:
        return "The platform was deleted."
    if job.target is None:
        return "The automation target was deleted."
    if why := upgrades.why_not_target(job.target):
        return why
    if job.target.kind == "script":
        if job.target.script is None:
            return "No script is set on the target."
        return may_start(user, job.target.script) or ""
    if job.devices.filter(status="running").exists():
        return "Devices of this upgrade are still busy."
    return ""


def _rows(job, which) -> list:
    """The ones that got the new version, or may have."""
    states = ["failed"] if which == "failed" else ["failed", "succeeded"]
    return list(job.devices.filter(status__in=states, phase__in=("install", "after"))
                .exclude(from_version__in=("", job.version)).order_by("batch", "position"))


def _sort(job, user, which, config=False) -> tuple[dict, list[dict]]:
    """``({old version: [(row, device)]}, [{device, why}])``."""
    from api.models import Device
    from api.software_versions import owned_by_person
    from auth_api import rbac

    rows = _rows(job, which)
    ids = [r.device_id for r in rows if r.device_id]

    def may(verb):
        return {d.pk: d for d in rbac.restrict_queryset(
            Device.objects.filter(tenant_id=job.tenant_id, pk__in=ids),
            user, job.tenant, "device", verb).select_related("device_type")}

    seen, mine = may("view"), may("change")
    busy, stack = upgrades.busy_devices(ids), upgrades.stacked(mine.values())
    since = upgrades.upgraded_since(job, rows)
    back = dict(UpgradeDevice.objects.filter(
        job__back_of=job, device_id__in=ids, status="succeeded").order_by("finished_at")
        .values_list("device_id", "finished_at"))
    images, groups, skipped = {}, {}, []
    for row in rows:
        version, device = row.from_version, mine.get(row.device_id)
        if row.device_id not in seen:
            continue
        # Danbyte never changes a version that a person typed, so that one can
        # still be from before the upgrade.
        unsure = not row.before.get("snmp") or bool(device and owned_by_person(device))
        if device is None:
            why = "You may not change this device."
        elif device.pk in since:
            why = f"It was upgraded later, in {since[device.pk].name}. Go back from there."
        elif device.pk in back and back[device.pk] > row.started_at:
            why = "It went back already."
        elif device.software_version == version and not unsure:
            why = f"Danbyte last read {version} on it, so there is nothing to go back from."
        else:
            if version not in images:
                images[version] = upgrades.images_of(job.platform_id, version)
            why = upgrades.why_not_device(
                device, job.platform_id, version, images[version], busy, stack, unsure)
            if not why and config and not row.saved_config:
                why = ("Its configuration from before the upgrade wasn't saved on it. It can "
                       "only go back without.")
        if why:
            skipped.append({"device": row.device_name, "why": why})
        else:
            groups.setdefault(version, []).append((row, device))
    return groups, skipped


def _approved(job, version) -> bool:
    return upgrades.solo(job.tenant) or (
        not upgrades.approval_ended(job)
        and job.approved_back.get(version) == upgrades.images_key(job.platform_id, version))


def offer(job, user) -> dict:
    """What the page needs for its button."""
    out = {"failed": 0, "all": 0, "failed_no_config": 0, "all_no_config": 0, "versions": [], "needs_approval": False,
           "approval_ended": upgrades.approval_ended(job), "why_not": ""}
    if job.status not in WHEN or not job.devices.filter(phase__in=("install", "after")).exists():
        return out
    if why := why_not(job, user):
        return {**out, "why_not": why}
    groups, _skipped = _sort(job, user, "all")
    found = [row for rows in groups.values() for row, _device in rows]
    without = [r for r in found if not r.saved_config]
    return {**out, "all": len(found), "failed": sum(r.status == "failed" for r in found),
            "all_no_config": len(without),
            "failed_no_config": sum(r.status == "failed" for r in without),
            "versions": sorted(groups),
            "needs_approval": any(not _approved(job, v) for v in groups)}


def go_back(job, user, which, config=True) -> tuple[list, list[dict]]:
    """The new upgrades, one for each old version, and the devices that can't go.
    ``config``: with the configuration from before. With ``job`` locked."""
    from . import upgrade_tell as messages

    groups, skipped = _sort(job, user, which, config)
    made = []
    for version, pairs in sorted(groups.items()):
        ok = _approved(job, version)
        new = UpgradeJob.objects.create(
            tenant=job.tenant, name=f"Back to {version}: {job.name}"[:128],
            platform=job.platform, platform_name=job.platform_name, version=version,
            target=job.target, target_name=job.target_name, back_of=job,
            # What is wrong is put right for as many as possible.
            first_devices=0, pause_after_first=False, batch_size=job.batch_size,
            max_failures=len(pairs), timeout_minutes=job.timeout_minutes,
            keep_pairs=job.keep_pairs, ready_runner=job.ready_runner,
            check_devices=job.check_devices, settle_minutes=job.settle_minutes,
            created_by=user, changed_by=user, status=S.READY if ok else S.WAITING)
        new.notify_channels.set(job.notify_channels.all())
        upgrades.lay_out(new, [device for _row, device in pairs])
        first = {row.device_id: row for row, _device in pairs}
        rows = list(new.devices.all())
        for row in rows:
            row.before = first[row.device_id].before
            row.own = upgrade_own.carry(first[row.device_id])
            row.restore_config = first[row.device_id].saved_config if config else ""
        UpgradeDevice.objects.bulk_update(rows, ["before", "own", "restore_config"])
        if ok:
            if not upgrades.solo(job.tenant):
                new.approved_by, new.approved_at = job.approved_by, timezone.now()
                new.approved_until = job.approved_until
                new.approved_images = upgrades.images_key(job.platform_id, version)
            upgrades.start(new, user)
        else:
            messages.tell(new, messages.ASK, actor=user)
        made.append(new)
    return made, skipped

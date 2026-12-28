"""Software upgrade jobs (#395): bring devices to a version, in batches.

Danbyte plans and follows. The tenant's own runner (AWX, a webhook or a script)
signs in to the device and installs the image. Each device is a dispatch of its
own, a :class:`DeployRun` that waits for its result, so each has its own
outcome:

* a script ends with its script run, and a webhook reports back with a signed
  callback (``script_targets``);
* AWX doesn't report, so :func:`poll_awx` asks it every minute;
* what it prints says how far it is, and which checksum the file has
  (:mod:`integrations.upgrade_progress`);
* past the job's timeout the device counts as failed (``pipelines.sweep_timeouts``).

Unless the job says no, Danbyte looks at each device before and after: a running
device goes through the phases *before*, *install* and *after*
(:mod:`integrations.upgrade_checks`). Only *install* has the runner at work.

:func:`advance` moves a job on. It runs when a device is done and every minute
(:func:`tick`, on the scripts tick), and may run any number of times: the row
lock keeps two workers from starting the same device. The next batch starts when
the one before it is done. Before each batch it checks again that the
integration is on, the tenant is active, who started the job is still active and
may run it, the target is on and still marked for upgrades, the maintenance is
on, and per device that it is still there, still theirs to change, not on the
version yet, not in another job, and has an image that isn't blocked.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import upgrade_backup as backup
from . import upgrade_checks as checks
from . import upgrade_own as own
from . import upgrade_pairs as pairs
from . import upgrade_progress as progress
from . import upgrade_ready as ready
from . import upgrade_tell as messages
from .dispatch import UPGRADE, UPGRADE_CHECK, UPGRADE_COPY, UPGRADES

logger = logging.getLogger("danbyte.deploy")

EVENT = UPGRADE
SLUG = "upgradejob"
#: The kinds that tell or can be asked how it went. A plugin's kind can't.
KINDS = ("awx", "webhook", "script")
AWX_OK = "successful"
AWX_BAD = ("failed", "error", "canceled")
#: Not begun yet.
AWX_WAITS = ("new", "pending", "waiting")
#: How long AWX gets to store the last lines of a job that ended.
AWX_LOG_WAIT = timedelta(seconds=30)
#: AWX jobs asked about in one tick.
POLL_LIMIT = 200
#: One that couldn't start within this after its start time, because Danbyte was
#: down, doesn't start by itself anymore: people may be at work by then.
TOO_LATE = timedelta(hours=1)
#: AWX that gave no answer to a launch can still make the job until this long after.
AWX_LAUNCH_WAIT = timedelta(minutes=5)
APPROVAL_ENDED = "The approval has ended. Approve this upgrade again."


# ── what may be upgraded ─────────────────────────────────────────────────────


def solo(tenant) -> bool:
    from .toggles import integration_enabled

    return integration_enabled(tenant, "upgrades_solo")


def why_not_target(target) -> str:
    """Why an automation target can't do upgrades, or ""."""
    if not target.enabled:
        return f"The target {target.name} is disabled."
    if not target.upgrades:
        return f"The target {target.name} is not marked for software upgrades."
    if target.kind not in KINDS:
        return f"The target {target.name} can't tell how an upgrade went."
    if target.kind == "webhook" and not target.token:
        return f"The target {target.name} needs a secret to report back with."
    if target.kind == "webhook" and target.accept_old_signature:
        return (f"The target {target.name} still accepts the old signature, which doesn't say "
                "which device a result is for. Turn that off first.")
    return ""


def images_of(platform_id, version) -> list:
    from api.models import SoftwareImage

    return list(SoftwareImage.objects.filter(platform_id=platform_id, version=version)
                .prefetch_related("device_types"))


def images_key(platform_id, version) -> str:
    """What the images of a version are: another key means another file, or the
    same one for other devices. Not their status: blocking one stops it anyway."""
    rows = sorted(
        [str(i.pk), i.file_name, i.size_bytes, i.checksum, i.source_url,
         sorted(str(t.pk) for t in i.device_types.all())]
        for i in images_of(platform_id, version))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def revision(job) -> str:
    """What somebody who approves has looked at. Another one: it was changed."""
    seen = f"{job.updated_at.isoformat()} {images_key(job.platform_id, job.version)}"
    return hashlib.sha256(seen.encode()).hexdigest()


def busy_devices(device_ids, but=None, running=False) -> dict:
    """``{device id: job}`` of the devices that another job has to do or is
    busy with. A cancelled job can still be busy. ``running``: only busy ones."""
    from .models import UpgradeDevice, UpgradeJob

    S = UpgradeDevice.Status
    q = Q(status=S.RUNNING) | Q(copy_state="running")
    if not running:
        q |= Q(status=S.PENDING) & ~Q(job__status__in=UpgradeJob.FINAL)
    rows = UpgradeDevice.objects.filter(q, device_id__in=device_ids).select_related("job")
    if but is not None:
        rows = rows.exclude(job_id=but)
    return {r.device_id: r.job for r in rows}


def upgraded_since(job, rows) -> dict:
    """``{device id: job}`` of the devices that a later upgrade had its hands on,
    so what this one knows of them is old. Going back from ``job`` isn't one."""
    from .models import UpgradeDevice

    since = {r.device_id: r.started_at for r in rows if r.device_id and r.started_at}
    later = (UpgradeDevice.objects.filter(
        device_id__in=since, phase__in=("install", "after"), started_at__isnull=False)
        .exclude(job_id=job.pk).exclude(job__back_of_id=job.pk)
        .select_related("job").order_by("started_at"))
    return {r.device_id: r.job for r in later if r.started_at > since[r.device_id]}


def stacked(devices) -> dict:
    """``{device id: stack name}`` of the members of a stack that aren't its
    master. A stack is upgraded as one, through its master."""
    from api.models import VirtualChassis
    from monitoring.vc_stack import stacks

    ids = {d.virtual_chassis_id for d in devices if d.virtual_chassis_id}
    if not ids:
        return {}
    names = dict(VirtualChassis.objects.filter(pk__in=ids).values_list("pk", "name"))
    return {m.pk: names[vc] for tenant_id in {d.tenant_id for d in devices}
            for vc, members in stacks(ids, tenant_id).items() for m in members[1:]}


def version_unsure(job, row) -> bool:
    """Whether a device has something to do even when Danbyte has the version for
    it already. One that goes back: that can be from before its upgrade, because
    Danbyte doesn't read that device or a person typed the version, or its
    configuration wasn't put back yet.
    Any: an own check didn't pass after the install, and only the runner can
    look again."""
    from api.software_versions import owned_by_person

    return own.wrong_after(row) or bool(job.back_of_id) and (
        not row.before.get("snmp") or bool(row.restore_config)
        or bool(row.device and owned_by_person(row.device)))


def why_not_device(device, platform_id, version, images, busy, stack, unsure=False) -> str:
    """Why ``device`` can't go to ``version``, or "". ``device`` with its
    device type; ``busy`` from :func:`busy_devices`, ``stack`` from :func:`stacked`,
    ``unsure`` from :func:`version_unsure`."""
    from api import software_files
    from api.software_target import image_for

    if (device.platform_id or device.device_type.platform_id) != platform_id:
        return "It is on another platform."
    if device.software_version == version and not unsure:
        return "It already runs this version."
    if device.pk in busy:
        return f"It is in the upgrade {busy[device.pk].name}."
    if device.pk in stack:
        return (f"It is a member of the stack {stack[device.pk]}. Choose the master, that "
                "upgrades the whole stack.")
    if not images:
        return "There is no software image of this version."
    image, why = image_for(images, device.device_type)
    if image is not None and not image.checksum:
        return (f"The software image {image} has no checksum. Without it, nobody can tell "
                "whether the file is the right one.")
    return why or software_files.why_no_link(image)


# ── making and changing a job ────────────────────────────────────────────────


def lay_out(job, devices) -> None:
    """The rows of a job that hasn't started: ``devices`` in order, in batches.
    One that goes back keeps how a device was before the first upgrade, and which
    configuration to put back."""
    from .models import UpgradeDevice

    before = {r.device_id: r for r in job.devices.all()} if job.back_of_id else {}
    job.devices.all().delete()
    UpgradeDevice.objects.bulk_create([
        UpgradeDevice(job=job, device=d, device_name=d.name or str(d.pk), position=n,
                      batch=batch_of(job, n), from_version=d.software_version,
                      before=before[d.pk].before if d.pk in before else {},
                      restore_config=before[d.pk].restore_config if d.pk in before else "")
        for n, d in enumerate(devices)
    ])


def batch_of(job, n: int) -> int:
    if n < job.first_devices:
        return 0
    return 1 + (n - job.first_devices) // max(job.batch_size, 1)


def approved(job) -> bool:
    """Whether it was approved, with the images as they are now."""
    return (job.approved_at is not None
            and job.approved_images == images_key(job.platform_id, job.version))


def approval_end(tenant, since) -> datetime | None:
    """Until when an approval counts that is given for ``since``."""
    from .models import IntegrationSettings

    days = (IntegrationSettings.objects.filter(tenant=tenant)
            .values_list("upgrades_approval_days", flat=True).first())
    return since + timedelta(days=days) if days else None


def approval_ended(job) -> bool:
    """Whether its approval is too old for what a person starts now. What was
    scheduled or runs already goes on."""
    return job.approved_until is not None and job.approved_until <= timezone.now()


def needs_approval(job) -> bool:
    return (job.status in (*job.EDITABLE, job.Status.PAUSED)
            and not solo(job.tenant) and (not approved(job) or approval_ended(job)))


def why_not_approve(job, user) -> str:
    """Why ``user`` may not approve it, or "". Who made it may, with the right to:
    a tenant that wants two persons gives that right to others."""
    from auth_api import rbac

    if not needs_approval(job):
        return "This upgrade doesn't wait for approval."
    if not rbac.has_action(user, job.tenant, SLUG, "approve"):
        return "You need the right to approve software upgrades."
    if hidden_devices(job, user, "view"):
        return "It has devices that you can't see."
    return ""


def hidden_devices(job, user, action) -> int:
    """How many devices still to do ``user`` may not ``action``."""
    from api.models import Device
    from auth_api import rbac

    ids = set(job.devices.filter(status__in=("pending", "failed"), device__isnull=False)
              .values_list("device_id", flat=True))
    may = rbac.restrict_queryset(
        Device.objects.filter(tenant_id=job.tenant_id, pk__in=ids),
        user, job.tenant, "device", action)
    return len(ids - set(may.values_list("pk", flat=True)))


def why_not_run(job, user) -> str:
    """Why ``user`` may not start this job or go on with it, or ""."""
    if needs_approval(job):
        return APPROVAL_ENDED if approval_ended(job) else "This upgrade must be approved first."
    return why_not_use(job, user)


def why_not_use(job, user, script=True) -> str:
    """Why ``user`` may not have the runner work on the devices of this job, or
    "". ``script``: whether its script is run."""
    from auth_api import rbac

    if not rbac.has_action(user, job.tenant, SLUG, "run"):
        return "You need the right to run software upgrades."
    if hidden_devices(job, user, "change"):
        return "It has devices that you may not change."
    if job.target is None:
        return "The automation target was deleted."
    if why := why_not_target(job.target):
        return why
    if script and job.target.kind == "script":
        from .script_targets import may_start

        if job.target.script is None:
            return "No script is set on the target."
        return may_start(user, job.target.script) or ""
    return ""


# ── when it may start ────────────────────────────────────────────────────────


def window(job, now=None) -> tuple[bool, str]:
    """``(may start now, why it never will)``: the start time, and the
    maintenance. Closed with no reason means: not yet."""
    now = now or timezone.now()
    may, never = _maintenance(job, now)
    return may and (job.start_at is None or job.start_at <= now), never


def _maintenance(job, now) -> tuple[bool, str]:
    if not job.in_window:
        return True, ""
    event = job.maintenance
    if event is None:
        return False, "The maintenance was deleted."
    if not event.is_open:
        return False, "The maintenance is closed."
    # A tentative maintenance is a rumour, for alerts and here.
    sure = event.status.suppresses_alerts
    rule = event.rule
    if rule is not None:
        if rule.at(now) is not None:
            return sure, ""
        return False, "" if rule.next_window(now) else "The maintenance is over."
    if event.ends_at is not None and event.ends_at <= now:
        return False, "The maintenance is over."
    return sure and event.starts_at <= now, ""


def start_before(job, now) -> datetime:
    """The runner may not begin after this: its maintenance is over, or Danbyte
    doesn't wait for it anymore."""
    end = now + timedelta(minutes=job.timeout_minutes)
    event = job.maintenance if job.in_window else None
    if event is None:
        return end
    slot = event.rule.at(now) if event.rule is not None else None
    return min(t for t in (end, slot[1] if slot else event.ends_at) if t is not None)


def waits_for(job, now=None) -> str:
    """Why a scheduled job doesn't start yet, in a sentence."""
    event, now = job.maintenance, now or timezone.now()
    if job.status != job.Status.SCHEDULED or window(job, now)[0]:
        return ""
    if event is None or event.status.suppresses_alerts and (
            job.start_at is not None and job.start_at > now):
        return "" if job.start_at is None else (
            f"It starts at {job.start_at:%Y-%m-%d %H:%M} UTC"
            + (f", with the maintenance {event.name}." if event is not None else "."))
    if not event.status.suppresses_alerts:
        return (f"The maintenance {event.name} is {event.status.name}. It must have a status "
                "that mutes alerts.")
    return f"It starts with the maintenance {event.name}."


# ── moving a job on ──────────────────────────────────────────────────────────


def _locked(job_id):
    from .models import UpgradeJob

    return (UpgradeJob.objects.select_for_update(of=("self",))
            .select_related("tenant", "target", "maintenance__status", "started_by", "platform")
            .filter(pk=job_id).first())


def _set(job, status, detail="", *, final=False, by=None) -> None:
    """``by``: a person did this, so nobody has to hear of it."""
    was = job.status
    job.status = status
    job.detail = detail[:2000]
    if final:
        job.finished_at = timezone.now()
    job.save(update_fields=["status", "detail", "finished_at", "updated_at"])
    if by is None and status != was and status in (
            job.Status.PAUSED, job.Status.SUCCEEDED, job.Status.FAILED):
        messages.tell(job, status, job.detail)
        if status == job.Status.PAUSED and needs_approval(job):
            if approval_ended(job):
                job.approved_images = ""  # asked now, see _end_approvals
                job.save(update_fields=["approved_images"])
            messages.tell(job, messages.ASK, APPROVAL_ENDED if approval_ended(job) else
                          "The software image was changed after the approval.")


def _collect(job) -> None:
    """Take over the outcome of the devices whose dispatch is final, and look at
    the ones that are checked after it."""
    for row in job.devices.filter(status="running").exclude(phase="before").select_related(
            "deploy_run__script_run", "device__tenant", "device__device_type__platform", "device__platform"):
        if row.phase == "after":
            _look(job, row)
            continue
        run = row.deploy_run
        text = progress.text_of(run)
        news = [progress.read(row, text), own.read(row, text)]
        if wrong := progress.wrong_file(row) or own.wrong_before(row):
            _wrong_file(run, wrong)
            row.status, row.detail, row.finished_at = "failed", wrong, timezone.now()
            row.save()
            continue
        if run is not None and run.status not in run.FINAL_STATUSES:
            if any(news):
                row.detail = ""
                row.save()
            continue
        row.status = "succeeded" if run is not None and run.status == "succeeded" else "failed"
        row.detail = run.detail if run is not None else "Its deploy run was deleted."
        if row.status == "succeeded" and (why := progress.not_restored(row)):
            row.status, row.detail = "failed", why
        ended = (run.finished_at if run is not None else None) or timezone.now()
        if row.status == "succeeded" and job.check_devices and row.device is not None:
            row.status, row.phase, row.installed_at = "running", "after", ended
            row.detail = "Installed. Danbyte looks whether it is as before."
            _ask(job, row)
            row.save()
            continue
        row.finished_at = ended
        row.save()


def _collect_copies(job) -> bool:
    """Take over how the copies ahead went. True when one ended."""
    ended = False
    for row in job.devices.filter(copy_state="running").select_related("copy_run__script_run"):
        run = row.copy_run
        if wrong := _wrong_copy(row):
            _wrong_file(run, wrong)
            row.copy_state, row.copy_detail = "failed", wrong
        elif run is not None and run.status not in run.FINAL_STATUSES:
            continue
        elif run is not None and run.status == "succeeded":
            row.copy_state, row.copy_detail = "done", "The image is copied."
        else:
            row.copy_state = "failed"
            row.copy_detail = run.detail if run is not None else "Its deploy run was deleted."
        row.save(update_fields=["copy_state", "copy_detail", "updated_at"])
        ended = True
    return ended


def _wrong_copy(row) -> str:
    found = progress.checksum_in(progress.text_of(row.copy_run))
    if not found or len(found) != len(row.copy_checksum) or found == row.copy_checksum:
        return ""
    return "The checksum of the copied file is wrong, so it is not the file of the software image."


def _wrong_file(run, why) -> None:
    from .script_targets import finalise

    if run is not None:
        finalise(run.pk, "failed", why)


def on_progress(run_id) -> str:
    """A webhook runner reported lines. Returns the status of its run, which is
    ``failed`` when it has the wrong file, or an own check that isn't good before
    the install: a runner that listens stops there."""
    from .models import UpgradeDevice

    row = (UpgradeDevice.objects.select_related("job", "copy_run__script_run")
           .filter(copy_run_id=run_id).first())
    if row is not None:
        if wrong := _wrong_copy(row):
            _wrong_file(row.copy_run, wrong)
            enqueue_advance(row.job_id, row.job.tenant_id)
        return "failed" if wrong else "launched"
    row = (UpgradeDevice.objects.select_related("job", "deploy_run__script_run")
           .filter(deploy_run_id=run_id).first())
    if row is None:
        return "launched"
    text = progress.text_of(row.deploy_run)
    progress.read(row, text)
    own.read(row, text)
    wrong = progress.wrong_file(row) or own.wrong_before(row)
    if wrong:
        _wrong_file(row.deploy_run, wrong)
    enqueue_advance(row.job_id, row.job.tenant_id)
    return "failed" if wrong else "launched"


def _look(job, row) -> None:
    """Check a device after its upgrade: well, not yet, or not in time."""
    now = timezone.now()
    if row.device is None:
        row.status, row.detail, row.finished_at = "failed", "The device was deleted.", now
        row.save()
        return
    row.findings = checks.compare(row, job.version)
    seen, row.findings = checks.verdict(row.findings), [*row.findings, *own.findings(row)]
    late = now >= row.installed_at + timedelta(minutes=job.settle_minutes)
    # Nothing to compare with is only known once it was asked.
    asked = row.snmp is not None or late
    if seen is not False and asked:
        # What the runner said of the own checks doesn't turn by waiting.
        row.status = "failed" if own.wrong_after(row) else "succeeded"
        row.finished_at = now
        row.detail = checks.sentence(row.findings)
    elif late:
        row.status, row.finished_at = "failed", now
        row.detail = checks.sentence(row.findings)
    elif checks.stale(row, now):
        _ask(job, row)
    row.save()


def _ask(job, row) -> None:
    """A new reading of the device, once this is committed. The caller saves."""
    row.probed_at = timezone.now()
    args, tenant_id = (str(row.pk),), job.tenant_id

    def go():
        try:
            from jobs import followups

            followups.enqueue(checks.probe, *args, kind="upgrade-check", tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - Redis down: from here
            try:
                checks.probe(*args)
            except Exception:  # noqa: BLE001 - the next tick asks again
                logger.exception("upgrade device %s could not be read", args[0])

    transaction.on_commit(go)


def _put_back(job) -> None:
    """Devices that are only being looked at before: nothing was installed, so
    they wait again."""
    for row in job.devices.filter(status="running", phase="before"):
        row.status, row.phase, row.started_at = "pending", "", None
        row.attempt = max(row.attempt - 1, 0)
        row.save()


def _why_stop(job) -> str:
    """What makes the whole job stop here, or ""."""
    from .toggles import integration_enabled

    if not job.tenant.is_active:
        return "The tenant is inactive."
    if not integration_enabled(job.tenant, "upgrades"):
        return "Software upgrades are turned off under Settings → Integrations."
    if job.started_by is None or not job.started_by.is_active:
        return "Who started this upgrade is no longer active."
    if job.target is None:
        return "The automation target was deleted."
    if job.platform is None:
        return "The platform was deleted."
    from auth_api import rbac

    if not rbac.has_action(job.started_by, job.tenant, SLUG, "run"):
        return f"{job.started_by.get_username()} may no longer run software upgrades."
    if not solo(job.tenant) and not approved(job):
        if job.approved_at is None:
            return "This upgrade must be approved first."
        return "The software image was changed after the approval. Approve this upgrade again."
    return why_not_target(job.target)


def _failures(n: int) -> str:
    return "1 device failed." if n == 1 else f"{n} devices failed."


def advance(job_id) -> str | None:
    """Move a job on: take over results, then start the next batch, wait, pause
    or finish. Returns the job's status."""
    with transaction.atomic():
        job = _locked(job_id)
        if job is None:
            return None
        starts = _step(job)
        status = job.status
        for args in starts:
            _dispatch(job, *args)
    return status


def _step(job) -> list[tuple]:
    S = job.Status
    _collect(job)
    copied = _collect_copies(job)
    starts: list[tuple] = ready.step(job)
    if job.status not in job.ACTIVE:
        _put_back(job)
        return starts
    while True:
        rows = list(job.devices.select_related("device__tenant"))
        read = []
        for row in rows:
            if row.status != "running" or row.phase != "before":
                continue
            settled = not job.backup_config or backup.settled(row)
            if not settled:
                backup.look_again(job, row)
            elif not job.check_devices or checks.gathered(row):
                read.append(row)
        if read:
            if not _may_go(job):
                _put_back(job)
                return starts
            starts += _start_batch(job, read)
            continue
        if any(r.status == "running" for r in rows):
            return starts
        failed = sum(r.status == "failed" for r in rows)
        news = failed - job.accepted_failures
        pending = [r for r in rows if r.status == "pending"]
        if not pending:
            if failed:
                _set(job, S.FAILED, _failures(failed), final=True)
            else:
                _set(job, S.SUCCEEDED, final=True)
            return starts
        # The first batch is done and nobody looked at it yet.
        fresh = (not job.first_checked and pending[0].batch > 0
                 and any(r.batch == 0 for r in rows)
                 and not any(r.batch for r in rows if r.status != "pending"))
        if news > 0 and (news >= job.max_failures or fresh):
            _set(job, S.PAUSED, f"{_failures(failed)} No more devices start.")
            return starts
        if fresh and job.pause_after_first:
            _set(job, S.PAUSED, "The first devices are done. Look at them, then continue.")
            return starts
        if not _may_go(job):
            if job.status == S.SCHEDULED and job.copy_ahead:
                starts += _copy_ahead(job, pending, copied)
            return starts
        if job.status != S.RUNNING:
            _set(job, S.RUNNING)
        # Its image is still being copied: two jobs at once can break a device.
        if any(r.copy_state == "running" for r in pending if r.batch == pending[0].batch):
            return starts
        # Around again: rows that couldn't start have their outcome now.
        go, wait, not_now = pairs.sort_out(
            job, [r for r in pending if r.batch == pending[0].batch])
        for row in wait:
            if row.detail != pairs.WAITS:
                row.detail = pairs.WAITS
                row.save(update_fields=["detail", "updated_at"])
        # What they wait for is in another upgrade: the next tick looks again.
        if not go:
            return starts
        if job.approved_until and not any(r.attempt for r in rows):
            # Counted again from its first device, once: one that waited long for
            # its maintenance isn't stopped halfway.
            job.approved_until = approval_end(job.tenant, timezone.now())
            job.save(update_fields=["approved_until", "updated_at"])
        starts += _start_batch(job, go, not_now)


def _may_go(job) -> bool:
    """Whether devices may start now. If not, the job pauses or waits."""
    may, never = window(job)
    if why := _why_stop(job) or never:
        _set(job, job.Status.PAUSED, why)
        return False
    # A maintenance says itself until when.
    if (may and job.status == job.Status.SCHEDULED and job.start_at and not job.in_window
            and timezone.now() > job.start_at + TOO_LATE):
        _set(job, job.Status.PAUSED, "Danbyte wasn't running at its start time, more than an hour "
                                     "ago. Continue to start it now.")
        return False
    if not may and job.status != job.Status.SCHEDULED:
        _set(job, job.Status.SCHEDULED)
    return may


def _copy_ahead(job, pending, ended) -> list[tuple]:
    """Start copying the images of the devices that wait for the maintenance, as
    many at the same time as in a batch. One that fails holds nothing up: the
    upgrade itself copies it then. ``ended``: one just did, so perhaps the last."""
    from api.models import Device
    from api.software_target import image_for
    from auth_api import rbac

    from .models import DeployRun

    room = job.batch_size - sum(r.copy_state == "running" for r in pending)
    ids = [r.device_id for r in pending if r.device_id]
    devices = {d.pk: d for d in rbac.restrict_queryset(
        Device.objects.filter(tenant_id=job.tenant_id, pk__in=ids),
        job.started_by, job.tenant, "device", "change").select_related(
        "device_type", "platform", "primary_ip", "site", "tenant")}
    images = images_of(job.platform_id, job.version)
    busy = busy_devices(ids, but=job.pk, running=True)
    stack = stacked(devices.values())
    starts, left = [], 0
    for row in pending:
        device = devices.get(row.device_id)
        if row.copy_state == "running":
            left += 1
            continue
        if device is None or device.software_version == job.version:
            continue
        image, _why = image_for(images, device.device_type)
        if row.copy_state and (image is None or row.copy_checksum == image.checksum):
            continue
        if room <= 0 or device.pk in busy:
            left += 1
            continue
        why = why_not_device(device, job.platform_id, job.version, images, busy, stack)
        context = {} if why else payload(job, device, image)
        if not why and (found := _code(context)):
            why = f"{found} has {{{{ or {{% in it, which Ansible would run as code."
        row.copy_checksum = image.checksum if image is not None else ""
        row.copy_run, row.copy_detail = None, why
        if why:
            row.copy_state, ended = "failed", True
        else:
            row.copy_state, room, left = "running", room - 1, left + 1
            row.copy_run = DeployRun.objects.create(
                tenant=job.tenant, target=job.target, target_name=job.target.name,
                event=UPGRADE_COPY, device_ids=[str(device.pk)], status="queued",
                wait_for_result=True,
                result_deadline=timezone.now() + timedelta(minutes=job.timeout_minutes))
            starts.append((str(row.copy_run.pk), str(job.target_id), str(device.pk),
                           {UPGRADE_COPY: context}, str(job.started_by_id)))
        row.save(update_fields=["copy_state", "copy_detail", "copy_checksum", "copy_run",
                                "updated_at"])
    failed = sum(r.copy_state == "failed" for r in pending)
    if ended and not left and failed:
        messages.tell(job, messages.NOT_COPIED, (
            f"The image could not be copied to {'1 device' if failed == 1 else f'{failed} devices'} "
            "ahead of the upgrade. The upgrade tries it again."))
    return starts


def _start_batch(job, rows, not_now=None) -> list[tuple]:
    """Start these rows: with their check before, or with the install once that
    is in. What may be done is asked both times. ``not_now``: why some may not,
    by row id (:mod:`integrations.upgrade_pairs`)."""
    from api.models import Device
    from auth_api import rbac

    from .models import DeployRun

    now = timezone.now()
    ids = [r.device_id for r in rows if r.device_id]
    # Locked: a device in two jobs starts in one of them.
    devices = {d.pk: d for d in Device.objects.select_for_update(of=("self",))
               .filter(tenant_id=job.tenant_id, pk__in=ids)
               .select_related("device_type", "platform", "primary_ip", "site", "tenant").order_by("pk")}
    mine = set(rbac.restrict_queryset(
        Device.objects.filter(tenant_id=job.tenant_id, pk__in=ids),
        job.started_by, job.tenant, "device", "change").values_list("pk", flat=True))
    images = images_of(job.platform_id, job.version)
    busy = busy_devices(ids, but=job.pk, running=True)
    stack = stacked(devices.values())
    since = upgraded_since(job, [r for r in rows if r.status != "running"])
    starts = []
    for row in rows:
        device = devices.get(row.device_id)
        looked = row.status == "running"
        if not looked:
            row.attempt += 1
            row.started_at, row.finished_at = now, None
        if device is None:
            why = "The device was deleted."
        elif device.pk not in mine:
            why = f"{job.started_by.get_username()} may not change this device."
        elif device.pk in since:
            why = f"It was upgraded later, in {since[device.pk].name}."
        elif row.phase == "after":
            # It was installed and only the check after it failed: check again.
            row.status, row.detail, row.installed_at, row.snmp = "running", "", now, None
            _ask(job, row)
            row.save()
            continue
        elif device.software_version == job.version and not version_unsure(job, row):
            row.status, row.finished_at = "succeeded", now
            row.detail = "It already ran this version, so nothing was started."
            row.save()
            continue
        elif not_now and row.pk in not_now:
            why = not_now[row.pk]
        else:
            why = why_not_device(device, job.platform_id, job.version, images, busy, stack,
                                 version_unsure(job, row))
            if not why and looked:
                row.device = device
                if job.backup_config:
                    why = backup.why_not(row)
                if not why and job.check_devices:
                    row.before, why = checks.snapshot(row)
        if why:
            row.status, row.detail, row.finished_at = "failed", why, now
            row.save()
            continue
        # Going back is measured against how it was before the first upgrade.
        # So is one that only has its own checks done again.
        again = own.wrong_after(row)
        known = (job.back_of_id or again) and row.before
        if (job.check_devices or job.backup_config) and not looked and not known:
            row.status, row.phase, row.detail, row.snmp = "running", "before", "", None
            row.before, row.findings = {}, []
            row.steps, row.checksum_found = {}, ""
            row.backup = backup.begin(job, row) if job.backup_config else {}
            if job.check_devices:
                _ask(job, row)
            row.save()
            continue
        from api.software_target import image_for

        image, _why = image_for(images, device.device_type)
        context = payload(job, device, image)
        # Files on the device: the runner makes the first and puts back the second.
        context["config"] = {"save_as": progress.config_file(row),
                             "restore": row.restore_config}
        mine_too = own.begin(job, row.own, again)
        context["checks"] = own.payload(
            mine_too, not (job.back_of_id or again), job.settle_minutes)
        if found := _code(context):
            row.status, row.finished_at = "failed", now
            row.detail = (f"{found} has {{{{ or {{% in it, which Ansible would run as code. "
                          "Nothing was started.")
            row.save()
            continue
        run = DeployRun.objects.create(
            tenant=job.tenant, target=job.target, target_name=job.target.name, event=EVENT,
            device_ids=[str(device.pk)], status="queued", attempt=row.attempt,
            wait_for_result=True,
            result_deadline=now + timedelta(minutes=job.timeout_minutes),
            start_before=start_before(job, now),
        )
        # Not as text: AWX makes a date of what looks like one.
        context["start_before"] = int(run.start_before.timestamp())
        row.status, row.phase, row.detail, row.snmp = "running", "install", "", None
        if not again:
            row.from_version = device.software_version
        row.own = mine_too
        row.image_file, row.image_checksum = image.file_name, image.checksum
        row.steps, row.checksum_found = {}, ""
        row.deploy_run = run
        row.save()
        if job.back_of_id:
            job.back_of.devices.filter(device=device).update(went_back_to=job.version)
        starts.append((str(run.pk), str(job.target_id), str(device.pk),
                       {EVENT: context}, str(job.started_by_id)))
    return starts


def _code(value) -> str:
    """The first text in a payload that Ansible would take for a template, or
    "". Variables given with ``-e`` are evaluated, so the name of a device could
    otherwise run a command on the runner."""
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        text = value if isinstance(value, str) else ""
        return text if any(mark in text for mark in ("{{", "{%", "{#")) else ""
    return next((found for v in value if (found := _code(v))), "")


def payload(job, device, image) -> dict:
    """What the runner gets under ``upgrade``, after the target's extra vars, so
    that those can't change it."""
    from api import software_files
    from api.software_target import CHECKSUMS

    source = image.source_url
    if not source and image.file:
        # As long as the runner may take, and what it may wait in the queue.
        source = software_files.link(image, (job.timeout_minutes + 60) * 60)
    ip = device.primary_ip
    return {
        "job_id": str(job.pk),
        "job": job.name,
        "device": {
            "id": str(device.pk), "name": device.name,
            "serial_number": device.serial_number.strip(),
            "primary_ip": str(ip.ip_address).split("/")[0] if ip else None,
            "platform": job.platform.slug, "device_type": device.device_type.name,
            "site": device.site.name if device.site else None,
        },
        "from_version": device.software_version,
        "version": job.version,
        "image": {
            "id": str(image.pk), "file_name": image.file_name, "size_bytes": image.size_bytes,
            "checksum": image.checksum,
            "checksum_type": CHECKSUMS.get(len(image.checksum), "").replace("-", "").lower(),
            "source_url": source,
        },
    }


def _dispatch(job, run_id, target_id, device_id, context, user_id) -> None:
    args = (run_id, target_id, device_id, context, user_id)

    def go():
        try:
            from jobs import followups

            followups.enqueue(send, *args, kind="upgrade", tenant_id=job.tenant_id)
        except Exception:  # noqa: BLE001 - Redis down: start it from here
            send(*args)

    transaction.on_commit(go)


def send(run_id, target_id, device_id, context, user_id) -> None:
    """Hand one device to the runner. This may have waited in the queue, so a run
    that got its outcome is not sent anymore, nor one that may not start now."""
    from .dispatch import dispatch_deploy
    from .models import DeployRun
    from .script_targets import finalise

    run = DeployRun.objects.select_related("target").filter(pk=run_id, status="queued").first()
    if run is None:
        return
    if why := _why_not_send(run) or _still_busy(run):
        finalise(run.pk, "failed", why)
        on_runs_final([run.pk])
        return
    result = dispatch_deploy(target_id, [device_id], event=run.event, run_id=run_id,
                             user_id=user_id, pipeline=context)
    if not result["ok"]:
        on_runs_final([run_id])


def _why_not_send(run) -> str:
    from .models import UpgradeDevice

    row = (UpgradeDevice.objects.select_related(
        "device", "job__tenant", "job__target", "job__maintenance__status", "job__started_by",
        "job__platform", "job__ready_by").filter(
            Q(deploy_run=run) | Q(copy_run=run) | Q(ready_run=run)).first())
    if row is None or row.device is None:
        return "The device was deleted."
    if row.job.status == row.job.Status.CANCELLED:
        return "The upgrade was cancelled before this device was sent to the runner."
    if run.event == UPGRADE_CHECK:
        return ready.why_stop(row.job)
    may, never = window(row.job)
    if why := _why_stop(row.job) or never:
        return why
    if run.event == UPGRADE_COPY:
        return "" if row.job.status == row.job.Status.SCHEDULED else (
            "The upgrade went on before the image was copied ahead.")
    return "" if may else "The maintenance ended before this device was sent to the runner."


def _still_busy(run) -> str:
    """Whether the runner still works on the device from an earlier try that
    took too long. Two installs at once can break it."""
    from .models import DeployRun

    # The last one that got to a runner: a try that was held back here has neither.
    old = (DeployRun.objects.select_related("target", "script_run").filter(
        ~Q(external_id="") | Q(script_run__isnull=False) | Q(unsure=True),
        tenant_id=run.tenant_id, event__in=(UPGRADE, UPGRADE_COPY), device_ids__contains=run.device_ids)
        .exclude(pk=run.pk).order_by("-created_at").first())
    if old is None or old.status != "failed":
        return ""
    if old.script_run is not None and old.script_run.active:
        return "The script of the last try is still busy with this device."
    if old.target is None or old.target.kind != "awx":
        return ""
    if not old.external_id:
        try:
            if not _awx_find(old):
                return "" if timezone.now() > (old.finished_at or old.created_at) + AWX_LAUNCH_WAIT else (
                    "AWX gave no answer to the last try, and may still begin with it.")
        except Exception:  # noqa: BLE001 - not known is not safe
            return "AWX didn't say whether it has the job of the last try for this device."
    try:
        code, job = _awx_job(old.target, old.external_id)
    except Exception:  # noqa: BLE001 - not known is not safe
        code, job = 0, None
    if code == 404 or (job and job.get("status") in (AWX_OK, *AWX_BAD)):
        return ""
    if job:
        return f"AWX job {old.external_id} of the last try is still busy with this device."
    return (f"AWX didn't say whether job {old.external_id} of the last try is still busy with "
            "this device.")


def enqueue_advance(job_id, tenant_id) -> None:
    """Move the job on once the current transaction commits. Never raises."""

    def go():
        try:
            from jobs import followups

            followups.enqueue(advance, str(job_id), kind="upgrade", tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - Redis down: from here
            try:
                advance(job_id)
            except Exception:  # noqa: BLE001 - the next tick tries again
                logger.exception("upgrade %s could not go on", job_id)

    transaction.on_commit(go)


def on_runs_final(deploy_run_ids) -> None:
    """A device's deploy run became final."""
    from .models import UpgradeDevice

    for job_id, tenant_id in set(
        UpgradeDevice.objects.filter(Q(deploy_run_id__in=list(deploy_run_ids))
                                     | Q(copy_run_id__in=list(deploy_run_ids))
                                     | Q(ready_run_id__in=list(deploy_run_ids)))
        .values_list("job_id", "job__tenant_id")
    ):
        enqueue_advance(job_id, tenant_id)


# ── what a person does ───────────────────────────────────────────────────────


def approve(job, user) -> None:
    job.approved_by, job.approved_at = user, timezone.now()
    job.approved_until = approval_end(job.tenant, max(job.approved_at, job.start_at or job.approved_at))
    job.approved_images = images_key(job.platform_id, job.version)
    if job.status == job.Status.PAUSED:
        job.detail = "It is approved again. Continue to go on."
    else:
        job.status, job.detail = job.Status.READY, ""
    job.save(update_fields=["approved_by", "approved_at", "approved_until", "approved_images",
                            "status", "detail",
                            "updated_at"])
    messages.tell(job, messages.APPROVED, actor=user)


def start(job, user) -> None:
    """Start a ready job, or go on with a paused one."""
    if job.status == job.Status.PAUSED:
        job.accepted_failures = job.devices.filter(status="failed").count()
        job.first_checked = not job.devices.filter(status__in=("pending", "running"),
                                                   batch=0).exists()
    # Another try for the images that could not be copied.
    job.devices.filter(copy_state="failed").update(copy_state="", copy_detail="")
    job.started_by = user
    job.started_at = job.started_at or timezone.now()
    may, _never = window(job)
    job.status = job.Status.RUNNING if may else job.Status.SCHEDULED
    job.detail = ""
    job.finished_at = None
    job.save()
    enqueue_advance(job.pk, job.tenant_id)


def retry(job, user) -> int:
    """Put the failed devices back, in front of what is left, and go on. One
    of the first batch goes in the first batch again."""
    failed = list(job.devices.filter(status="failed").order_by("batch", "position"))
    left = list(job.devices.filter(status="pending").order_by("batch", "position"))
    last = max(job.devices.exclude(status__in=("failed", "pending"))
               .values_list("batch", flat=True), default=0)
    n = 0
    for row in [*failed, *left]:
        if row.batch:
            row.batch = max(last, 0) + 1 + n // max(job.batch_size, 1)
            n += 1
        # Installed, and not on the wrong version: only its check is done again.
        installed = row.phase == "after" and not row.went_back_to and not any(
            f["key"] == "version" and f["ok"] is False for f in row.findings
        ) and not own.wrong_after(row)
        row.phase = "after" if installed else ""
        row.status, row.detail, row.finished_at = "pending", "", None
        row.findings, row.went_back_to = [], ""
        row.save(update_fields=["batch", "status", "went_back_to", "phase", "findings", "detail", "finished_at",
                                "updated_at"])
    if failed and approval_ended(job) and not solo(job.tenant):
        # A failed upgrade can't be approved, a paused one can.
        job.finished_at = None
        _set(job, job.Status.PAUSED, APPROVAL_ENDED)
        return len(failed)
    job.status = job.Status.PAUSED
    start(job, user)
    return len(failed)


def pause(job, user) -> None:
    _put_back(job)
    _set(job, job.Status.PAUSED, "Paused by a person. Devices that were busy finish.", by=user)


def cancel(job, user) -> None:
    _put_back(job)
    job.devices.filter(status="pending").update(
        status="skipped", detail="The upgrade was cancelled.", finished_at=timezone.now())
    _set(job, job.Status.CANCELLED, "Devices that were busy finish.", final=True, by=user)


# ── every minute ─────────────────────────────────────────────────────────────


def _awx_job(target, number) -> tuple[int, dict | None]:
    """The HTTP status and what AWX says of a job. Raises when it isn't reachable."""
    from core.ssrf import safe_get

    resp = safe_get(
        f"{target.base_url.rstrip('/')}/api/v2/jobs/{number}/",
        headers={"Authorization": f"Bearer {target.token or ''}"}, timeout=10,
        verify=target.ssl_verify)
    job = resp.json() if resp.status_code == 200 else None
    if not isinstance(job, dict):
        return resp.status_code, None
    job["log_done"] = _awx_log_done(job, resp.headers.get("Date"))
    return resp.status_code, job


def _awx_log_done(job, date) -> bool:
    """False while AWX still stores the last lines of a job that just ended: its
    output isn't complete yet. By the clock of AWX (``date``), and not for ever:
    AWX keeps saying so when it lost a line."""
    if job.get("event_processing_finished") is not False:
        return True
    try:
        now = parsedate_to_datetime(date) if date else timezone.now()
        return now - datetime.fromisoformat(job["finished"]) > AWX_LOG_WAIT
    except (KeyError, TypeError, ValueError):
        return True


def _awx_find(run) -> str:
    """The number of the job that AWX made of a launch it gave no answer to, by
    the id of the run in its variables; "" when there is none. Raises when AWX
    doesn't say."""
    from core.ssrf import safe_get

    from .models import DeployRun

    t = run.target
    resp = safe_get(
        f"{t.base_url.rstrip('/')}/api/v2/job_templates/{t.job_template_id}/jobs/"
        "?order_by=-id&page_size=200",
        headers={"Authorization": f"Bearer {t.token or ''}"}, timeout=10, verify=t.ssl_verify)
    if resp.status_code != 200:
        raise RuntimeError(f"AWX did not show its jobs ({resp.status_code}).")
    for job in resp.json()["results"]:
        if str(run.pk) in str(job.get("extra_vars") or ""):
            run.external_id = str(job["id"])
            DeployRun.objects.filter(pk=run.pk).update(external_id=run.external_id)
            return run.external_id
    return ""


def _awx_cancel(run) -> None:
    """End a job that still waits in AWX while it may not start anymore."""
    from core.ssrf import safe_post

    t = run.target
    try:
        safe_post(f"{t.base_url.rstrip('/')}/api/v2/jobs/{run.external_id}/cancel/",
                  headers={"Authorization": f"Bearer {t.token or ''}"}, timeout=10,
                  verify=t.ssl_verify)
    except Exception as exc:  # noqa: BLE001 - asked again next time
        logger.warning("AWX %s did not cancel job %s: %s", t.name, run.external_id, exc)


def _awx_output(run) -> None:
    """Keep what the AWX job printed so far. Best-effort: without it there is
    only less to see."""
    from core.ssrf import safe_get

    from .models import DeployRun
    from .script_targets import LOG_LIMIT

    t = run.target
    try:
        resp = safe_get(
            f"{t.base_url.rstrip('/')}/api/v2/jobs/{run.external_id}/stdout/?format=txt",
            headers={"Authorization": f"Bearer {t.token or ''}"}, timeout=10, verify=t.ssl_verify)
        if resp.status_code != 200:
            return
        text = resp.text.replace("\x00", "")[-LOG_LIMIT:]
    except Exception as exc:  # noqa: BLE001
        logger.info("AWX %s gave no output of job %s: %s", t.name, run.external_id, exc)
        return
    if text != run.log:
        DeployRun.objects.filter(pk=run.pk).update(log=text)


def _say(target_id, text) -> None:
    """Tell at the devices that wait for this AWX that it doesn't answer; "" when
    it does again."""
    from .models import UpgradeDevice

    UpgradeDevice.objects.filter(
        status="running", phase="install", deploy_run__target_id=target_id,
        deploy_run__status="launched").exclude(detail=text).update(detail=text)


def _too_late(run) -> bool:
    return run.start_before is not None and run.start_before <= timezone.now()


def poll_awx() -> int:
    """Ask AWX how the jobs went that upgrades wait for."""
    from .models import DeployRun
    from .script_targets import finalise

    runs = DeployRun.objects.filter(
        status="launched", wait_for_result=True, target__kind="awx", target__enabled=True,
        tenant__is_active=True,
    ).filter(~Q(external_id="") | Q(unsure=True)).select_related("target").order_by("target_id", "created_at")
    down, answered, closed = set(), set(), []
    for run in runs[:POLL_LIMIT]:
        t = run.target
        if t.pk in down:
            continue
        try:
            if not run.external_id and not _awx_find(run):
                if timezone.now() > (run.finished_at or run.created_at) + AWX_LAUNCH_WAIT and finalise(
                        run.pk, "failed", "AWX gave no answer and has no job for this device, so "
                                          "nothing was started."):
                    closed.append(run.pk)
                    DeployRun.objects.filter(pk=run.pk).update(unsure=False)
                continue
            code, job = _awx_job(t, run.external_id)
        except Exception as exc:  # noqa: BLE001 - not reachable: ask again next time
            logger.warning("AWX %s did not answer: %s", t.name, exc)
            down.add(t.pk)
            _say(t.pk, "AWX doesn't answer. Danbyte asks again every minute.")
            continue
        if job and run.event in UPGRADES and job.get("status") in (
                "running", AWX_OK, *AWX_BAD):
            _awx_output(run)
            if job["status"] != "running" and not job["log_done"]:
                continue  # The last lines say how it went: next time.
        if code == 404:
            outcome, detail = "failed", f"AWX no longer has job {run.external_id}."
        elif job is None:
            down.add(t.pk)
            _say(t.pk, f"AWX doesn't show how the job goes ({code}). Danbyte asks again every "
                       "minute.")
            continue
        elif job.get("status") == AWX_OK:
            outcome, detail = "succeeded", f"AWX job {run.external_id} succeeded."
        elif job.get("status") in AWX_BAD:
            outcome = "failed"
            detail = f"AWX job {run.external_id}: {job['status']}."
            if job["status"] == "canceled" and not job.get("started") and _too_late(run):
                detail += " It still waited in AWX when it could not start anymore."
            elif why := str(job.get("job_explanation") or "").strip():
                detail += f" {why}"
            elif run.event in (UPGRADE, UPGRADE_CHECK):
                detail += " The log of the device says why."
        else:
            if job.get("status") in AWX_WAITS and _too_late(run):
                _awx_cancel(run)
            if t.pk not in answered:
                answered.add(t.pk)
                _say(t.pk, "")
            continue
        if finalise(run.pk, outcome, detail):
            closed.append(run.pk)
    on_runs_final(closed)
    return len(closed)


def _late(now) -> None:
    """Tell of the ones that were to start by now, and that nobody started."""
    from .models import UpgradeJob

    for job in UpgradeJob.objects.filter(
            status__in=UpgradeJob.EDITABLE, start_at__lte=now, late_told=False):
        if UpgradeJob.objects.filter(pk=job.pk, late_told=False).update(late_told=True):
            messages.tell(job, messages.LATE)


def _end_approvals(now) -> None:
    """Ask once for a new approval of the ones that nobody started, or went on
    with, before theirs ended. Without ``approved_images`` it was asked."""
    from .models import UpgradeJob

    S = UpgradeJob.Status
    for pk in UpgradeJob.objects.filter(
            status__in=(S.READY, S.PAUSED), approved_until__lte=now).exclude(
            approved_images="").values_list("pk", flat=True):
        with transaction.atomic():
            job = _locked(pk)
            if (job is None or job.status not in (S.READY, S.PAUSED) or solo(job.tenant)
                    or not approval_ended(job) or not job.approved_images):
                continue
            job.approved_images = ""
            if job.status == S.READY:
                job.status = S.WAITING
            job.detail = APPROVAL_ENDED
            job.save(update_fields=["approved_images", "status", "detail", "updated_at"])
            messages.tell(job, messages.ASK, APPROVAL_ENDED)


def tick(now=None) -> None:
    """Every minute: results from AWX, dispatches that never left the queue, and
    every job that may go on."""
    from .models import DeployRun, UpgradeJob
    from .script_targets import finalise

    now = now or timezone.now()
    try:
        poll_awx()
    except Exception:  # noqa: BLE001
        logger.exception("asking AWX about upgrades failed")
    for pk in DeployRun.objects.filter(
        event__in=UPGRADES, status="queued", result_deadline__lt=now
    ).values_list("pk", flat=True):
        finalise(pk, "failed", "It was never sent to the runner. Is a worker running?")
    _late(now)
    _end_approvals(now)
    due = UpgradeJob.objects.filter(
        Q(status__in=UpgradeJob.ACTIVE) | Q(devices__status="running")
        | Q(devices__copy_state="running") | Q(devices__ready_state__in=ready.BUSY))
    for job_id in list(due.values_list("pk", flat=True).distinct()):
        try:
            advance(job_id)
        except Exception:  # noqa: BLE001 - one job never holds up the others
            logger.exception("upgrade %s could not go on", job_id)

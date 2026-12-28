"""Is every device ready for its upgrade? Looked at days ahead (#395).

Nothing is installed or changed. A person asks for it, or it is done by itself
some days before a scheduled upgrade starts. It never holds an upgrade up: it says
what is wrong while there is time to do something about it.

* :func:`look` is what Danbyte can tell itself, for all devices at once;
* the runner can look too, when the upgrade says so: a dispatch of its own
  (``upgrade_check``) signs in and prints a line per thing it looked at::

      danbyte-ready: ok 9.1 GB is free, 1.2 GB is needed
      danbyte-ready: bad It isn't in install mode
      danbyte-ready: note The free space isn't known

A device goes through ``look`` and, with a runner, ``queued`` and ``sent``, to
``done``.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import upgrade_own as own
from .dispatch import UPGRADE_CHECK

logger = logging.getLogger("danbyte.deploy")

BUSY = ("look", "queued", "sent")
#: Asked again when its background job got lost.
LOST = timedelta(minutes=3)
MINUTES = 15
_LINE = re.compile(r"danbyte-ready: (ok|bad|note) ([^\r\n\x1b]{1,300})")
LINES = 20 + own.MOST


def finding(key, ok, text) -> dict:
    return {"key": key, "ok": ok, "text": text}


# ── asking for it ────────────────────────────────────────────────────────────


def why_not(job, user) -> str:
    from . import upgrades

    if job.devices.filter(ready_state__in=BUSY).exists():
        return "The devices are being checked already."
    if not job.devices.filter(status="pending").exists():
        return "No device waits for its upgrade."
    return upgrades.why_not_use(job, user, script=job.ready_runner)


def begin(job, user=None) -> None:
    """Look at the devices that still wait. With ``job`` locked. ``user``: who
    asked; without one it is by itself, with the rights of who started it."""
    now = timezone.now()
    job.ready_by, job.ready_asked_at = user, now
    if user is None:
        job.ready_auto_at = now
    # Not updated_at: it isn't a change that needs another approval.
    job.save(update_fields=["ready_by", "ready_asked_at", "ready_auto_at"])
    job.devices.filter(status="pending").update(
        ready_state="look", ready=[], ready_at=None, ready_run=None)
    _later(job)


def due(job, now) -> bool:
    """Whether a scheduled job gets its own look now."""
    if job.status != job.Status.SCHEDULED or not job.ready_days or job.ready_auto_at:
        return False
    starts = starts_at(job, now)
    return starts is not None and now >= starts - timedelta(days=job.ready_days)


def starts_at(job, now):
    """When it can start at the earliest, or None when that isn't known."""
    window = (job.maintenance.window_at(now)
              if job.in_window and job.maintenance is not None and job.maintenance.is_open else None)
    return max((t for t in (job.start_at, window and window[0]) if t), default=None)


def _later(job) -> None:
    args, tenant_id = (str(job.pk),), job.tenant_id

    def go():
        try:
            from jobs import followups

            followups.enqueue(look, *args, kind="upgrade-ready", tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - Redis down: from here
            try:
                look(*args)
            except Exception:  # noqa: BLE001 - the next tick asks again
                logger.exception("upgrade %s could not be checked for readiness", args[0])

    transaction.on_commit(go)


# ── what Danbyte can tell ────────────────────────────────────────────────────


def look(job_id) -> None:
    """A background job. What takes time is done without a lock."""
    from . import upgrades
    from .models import UpgradeJob

    job = (UpgradeJob.objects.select_related("tenant", "platform", "ready_by", "started_by", "target")
           .filter(pk=job_id).first())
    if job is None:
        return
    rows = list(job.devices.filter(ready_state="look").select_related(
        "device__device_type", "device__platform", "device__primary_ip"))
    found = _findings(job, rows)
    with transaction.atomic():
        now = upgrades._locked(job_id)
        if now is None:
            return
        at = timezone.now()
        for row in now.devices.select_for_update().filter(
                ready_state="look", pk__in=list(found)):
            row.ready = found[row.pk]
            # Without an image or an address there is nothing to give the runner.
            stuck = any(f["ok"] is False and f["key"] in ("device", "address") for f in row.ready)
            row.ready_state, row.ready_at = (
                ("queued", None) if now.ready_runner and not stuck else ("done", at))
            row.save(update_fields=["ready", "ready_state", "ready_at", "updated_at"])
        if not now.devices.filter(ready_state__in=BUSY).exists():
            _tell(now)
        upgrades.enqueue_advance(now.pk, now.tenant_id)


def _findings(job, rows) -> dict:
    from api.software_target import image_for
    from oxidized.fresh import links_of

    from . import upgrade_own, upgrades
    from .toggles import integration_enabled
    from .upgrade_pairs import partners_of, seems_down

    if not rows or job.platform is None:
        return {r.pk: [finding("device", False, "The platform was deleted.")] for r in rows}
    ids = [r.device_id for r in rows if r.device_id]
    images = upgrades.images_of(job.platform_id, job.version)
    busy, stack = upgrades.busy_devices(ids, but=job.pk), upgrades.stacked(
        [r.device for r in rows if r.device])
    pairs = partners_of(job.tenant_id, ids) if job.keep_pairs else {}
    down = _down(job.tenant_id, set().union(*pairs.values()) if pairs else set())
    backed = (links_of(job.tenant, ids) if job.backup_config
              and integration_enabled(job.tenant, "oxidized") else {})
    old = {v: upgrades.images_of(job.platform_id, v) for v in {
        r.device.software_version for r in rows if r.device} - {"", job.version}}
    servers, out = {}, {}
    for row in rows:
        device, said = row.device, []
        out[row.pk] = said
        if device is None:
            said.append(finding("device", False, "The device was deleted."))
            continue
        why = upgrades.why_not_device(device, job.platform_id, job.version, images, busy, stack,
                                      upgrades.version_unsure(job, row))
        said.append(finding("device", not why, why or "It can go to this version."))
        if device.primary_ip is None:
            said.append(finding("address", False, "It has no primary IP address, so your "
                                                  "automation can't reach it."))
        if not device.serial_number.strip():
            said.append(finding("serial", None, "It has no serial number in Danbyte, so your "
                                                "automation can't tell whether it is the right "
                                                "device."))
        if seems_down(device):
            said.append(finding("answers", False, "It doesn't answer."))
        else:
            known = _known(device)
            # Without a reading the check before the upgrade stops it.
            stops = job.check_devices and not upgrade_own.checks_of(job)
            said.append(finding("answers", known or (False if stops else None),
                                "It answers." if known else
                                "Danbyte doesn't monitor it, so it can't check it before and after."
                                if stops else
                                "Danbyte doesn't monitor it, so it can't tell whether it answers."))
        if pair := pairs.get(row.device_id):
            bad = pair & down
            said.append(finding("pair", not bad, "A device that backs it up doesn't answer."
                                if bad else "What backs it up answers, or isn't monitored."))
        image, _why = image_for(images, device.device_type)
        if image is not None:
            if image.pk not in servers:
                servers[image.pk] = _server(image)
            said.append(servers[image.pk])
        if job.backup_config:
            has = row.device_id in backed
            said.append(finding("backup", has, "Oxidized has its config." if has else
                                "Oxidized doesn't have this device, so there will be no backup."))
        version = device.software_version
        if version and version != job.version and not job.back_of_id:
            can = bool(old.get(version)) and not upgrades.why_not_device(
                device, job.platform_id, version, old[version], {}, stack, True)
            said.append(finding("back", can or None, f"It can go back to {version}." if can else
                                f"It can't go back to {version}: that has no usable software "
                                "image."))
    return out


def _known(device) -> bool:
    from .upgrade_checks import check_states, snmp_state

    snmp = snmp_state(device)
    return (snmp is not None and snmp.polled_at is not None) or check_states(device).filter(
        last_checked__isnull=False).exists()


def _down(tenant_id, ids) -> set:
    from api.models import Device

    from .upgrade_pairs import seems_down

    return {d.pk for d in Device.objects.filter(tenant_id=tenant_id, pk__in=ids) if seems_down(d)}


def _server(image) -> dict:
    """Whether the image is where it should be, as seen from Danbyte. Only a
    clear no is bad: the devices may reach a server that Danbyte can't."""
    from core.ssrf import safe_request

    if image.file and not image.source_url:
        return finding("image", True, "The image is attached in Danbyte.")
    unknown = "Danbyte can't tell whether the image is on its server."
    if not image.source_url:
        return finding("image", None, "The software image has no source URL.")
    if not image.source_url.startswith(("http://", "https://")):
        return finding("image", None, unknown)
    try:
        resp = safe_request("HEAD", image.source_url, timeout=10, allow_redirects=False)
        code, size = resp.status_code, resp.headers.get("Content-Length") or ""
        resp.close()
    except Exception:  # noqa: BLE001 - not reachable, or not allowed to look
        return finding("image", None, unknown)
    if code in (404, 410):
        return finding("image", False, "The image is not on its server: file not found.")
    if code != 200:
        return finding("image", None, unknown)
    if image.size_bytes and size.isdigit() and int(size) != image.size_bytes:
        return finding("image", False, "The image on its server has another size than the "
                                       "software image.")
    return finding("image", True, "The image is on its server.")


# ── what the runner can tell ─────────────────────────────────────────────────


def step(job) -> list[tuple]:
    """Take over what the runner said and send the next devices to it, as many at
    the same time as in a batch. With ``job`` locked. Returns what to dispatch."""
    from . import upgrades

    now = timezone.now()
    # Their upgrade began, or was cancelled: too late to look.
    job.devices.filter(ready_state__in=("look", "queued")).exclude(status="pending").update(
        ready_state="", ready=[])
    rows = list(job.devices.filter(ready_state__in=BUSY).select_related("ready_run__script_run"))
    if not rows:
        if due(job, now):
            begin(job)
        return []
    if any(r.ready_state == "look" for r in rows):
        if job.ready_asked_at and job.ready_asked_at < now - LOST:
            type(job).objects.filter(pk=job.pk).update(ready_asked_at=now)
            _later(job)
        return []
    for row in rows:
        run = row.ready_run
        if row.ready_state == "sent" and (run is None or run.status in run.FINAL_STATUSES):
            _done(row, [*row.ready, *_said(run)])
    sent = sum(r.ready_state == "sent" for r in rows)
    waits = [r for r in rows if r.ready_state == "queued"]
    starts = _send(job, waits[:max(job.batch_size - sent, 0)], upgrades) if waits else []
    if not any(r.ready_state in BUSY for r in rows):
        _tell(job)
    return starts


def _done(row, found) -> None:
    row.ready, row.ready_state, row.ready_at = found, "done", timezone.now()
    row.save(update_fields=["ready", "ready_state", "ready_at", "updated_at"])


def _said(run) -> list[dict]:
    from .upgrade_progress import text_of

    if run is None:
        return [finding("runner", False, "Its deploy run was deleted.")]
    ok = {"ok": True, "bad": False, "note": None}
    lines = dict.fromkeys((state, text.strip().rstrip('",').strip())
                          for state, text in _LINE.findall(text_of(run)))
    out = [finding("runner", ok[state], text) for state, text in lines if text][:LINES]
    if run.status != "succeeded" and not any(f["ok"] is False for f in out):
        out.append(finding(
            "runner", False, f"Your automation could not check it. {run.detail}"[:500]))
    return out or [finding(
        "runner", None, "Your automation didn't say what it found. It must print it.")]


def _send(job, rows, upgrades) -> list[tuple]:
    from api.models import Device
    from api.software_target import image_for
    from auth_api import rbac

    from .models import DeployRun

    who, starts = job.ready_by or job.started_by, []
    why_all = why_stop(job)
    devices = {} if why_all else {d.pk: d for d in rbac.restrict_queryset(
        Device.objects.filter(tenant_id=job.tenant_id, pk__in=[r.device_id for r in rows]),
        who, job.tenant, "device", "change").select_related(
        "device_type", "platform", "primary_ip", "site", "tenant")}
    images = upgrades.images_of(job.platform_id, job.version)
    for row in rows:
        device, why, context = devices.get(row.device_id), why_all, {}
        if not why and device is None:
            why = "The device was deleted, or may not be changed by who asked for this."
        if not why:
            image, why = image_for(images, device.device_type)
        if not why:
            context = upgrades.payload(job, device, image)
            context["checks"] = own.payload(own.begin(job), True, 0)
            if found := upgrades._code(context):
                why = f"{found} has {{{{ or {{% in it, which Ansible would run as code."
        if why:
            _done(row, [*row.ready, finding("runner", False, why)])
            continue
        row.ready_run = DeployRun.objects.create(
            tenant=job.tenant, target=job.target, target_name=job.target.name,
            event=UPGRADE_CHECK, device_ids=[str(device.pk)], status="queued",
            wait_for_result=True, result_deadline=timezone.now() + timedelta(
                minutes=min(job.timeout_minutes, MINUTES)))
        row.ready_state = "sent"
        row.save(update_fields=["ready_run", "ready_state", "updated_at"])
        starts.append((str(row.ready_run.pk), str(job.target_id), str(device.pk),
                       {UPGRADE_CHECK: context}, str(who.pk)))
    return starts


def why_stop(job) -> str:
    """Why nothing may be sent to the runner, or "". Asked again just before it."""
    from . import upgrades
    from .toggles import integration_enabled

    who = job.ready_by or job.started_by
    if not job.tenant.is_active or not integration_enabled(job.tenant, "upgrades"):
        return "Software upgrades are turned off."
    if who is None or not who.is_active:
        return "Who asked for this is no longer active."
    if job.platform is None:
        return "The platform was deleted."
    return upgrades.why_not_use(job, who, script=True)


def _tell(job) -> None:
    """Who works on it hears of what isn't ready, when nobody was waiting for it."""
    from . import upgrade_tell as messages

    if job.ready_by_id is not None:
        return
    bad = sum(is_ready(r.ready) is False for r in job.devices.filter(
        status="pending", ready_state="done"))
    if bad:
        messages.tell(job, messages.NOT_READY, (
            f"{'1 device is' if bad == 1 else f'{bad} devices are'} not ready for this upgrade. "
            "Open it to see why, while there is time."))


def is_ready(found) -> bool | None:
    """None: it was not looked at."""
    return all(f["ok"] is not False for f in found) if found else None

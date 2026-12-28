"""Who hears of a software upgrade, and when (#395): it waits for approval, it is
approved, a device isn't ready or its image could not be copied ahead, it should have started, it paused by
itself, or it is over. What a person does to it (pause, cancel) tells nobody.

* The people: a line in the bell, and a mail unless they turned that off
  (``notify_upgrades``). For an approval those who can give it, otherwise who
  made, changed or started it.
* The notification channels of the upgrade hear all of it.

It runs as a job, once the change is saved. What went wrong with one message
never stops another, nor the upgrade.
"""
from __future__ import annotations

import logging

from django.core.cache import cache
from django.db import transaction

logger = logging.getLogger("danbyte.deploy")

PREF = "notify_upgrades"
ASK, APPROVED, PAUSED, SUCCEEDED, FAILED = "ask", "approved", "paused", "succeeded", "failed"
NOT_COPIED, LATE, NOT_READY = "not_copied", "late", "not_ready"
#: No second mail to the same person that asks for the same approval within this.
ASKED_AGAIN = 10 * 60

_TITLE = {
    ASK: "Approve the software upgrade: {}",
    APPROVED: "Software upgrade approved: {}",
    PAUSED: "Software upgrade paused: {}",
    LATE: "Software upgrade not started: {}",
    NOT_COPIED: "Image not copied yet: {}",
    NOT_READY: "Not ready for its upgrade: {}",
    SUCCEEDED: "Software upgrade succeeded: {}",
    FAILED: "Software upgrade failed: {}",
}
_SEVERITY = {ASK: "info", APPROVED: "info", PAUSED: "warning", NOT_COPIED: "warning", LATE: "warning",
             NOT_READY: "warning", SUCCEEDED: "info",
             FAILED: "critical"}


def tell(job, what, detail="", actor=None) -> None:
    """Once this is committed. ``detail``: why, in a sentence, as it is now."""
    args = (str(job.pk), what, detail, actor.pk if actor is not None else None)

    def go():
        from planning.notifications import enqueue

        enqueue(deliver, *args)

    transaction.on_commit(go)


def approvers(job) -> list:
    """Who can approve it now. With nobody who has the right, the superusers."""
    from django.contrib.auth import get_user_model

    from planning.approval import holders

    from .upgrades import SLUG, why_not_approve

    out = [u for u in holders(job.tenant, SLUG, "approve") if not why_not_approve(job, u)]
    return out or [u for u in get_user_model().objects.filter(is_active=True, is_superuser=True)
                   if not why_not_approve(job, u)]


def workers(job) -> list:
    """Who worked on it and may still see it."""
    from django.contrib.auth import get_user_model

    from auth_api import rbac

    from .upgrades import SLUG

    ids = {job.created_by_id, job.changed_by_id, job.started_by_id} - {None}
    return [u for u in get_user_model().objects.filter(pk__in=ids, is_active=True)
            if rbac.has_action(u, job.tenant, SLUG, "view")]


def _words(job, what, detail) -> str:
    from .upgrades import needs_approval

    devices = job.devices.count()
    n = "1 device" if devices == 1 else f"{devices} devices"
    if what == ASK:
        return detail or f"{n} to {job.version}. Look at it and approve it."
    if what == APPROVED:
        return f"{n} to {job.version}. It can be started."
    if what == LATE:
        return ("Its start time has passed, but it still waits for approval." if needs_approval(job)
                else "Its start time has passed, but nobody pressed Start.")
    if what == SUCCEEDED:
        return f"{n} to {job.version}: all done."
    return detail or "Open it to see why."


def _facts(job) -> list:
    rows = list(job.devices.values_list("status", flat=True))
    event = job.maintenance
    return [
        ("Platform", job.platform_name), ("Version", job.version),
        ("Devices", str(len(rows))), ("Done", str(rows.count("succeeded"))),
        ("Failed", str(rows.count("failed") or "")),
        ("Maintenance", event.name if event is not None else ""),
    ]


def deliver(job_id, what, detail="", actor_id=None) -> None:
    from core.models import Notification

    from .models import UpgradeJob
    from .toggles import integration_enabled
    from .upgrades import needs_approval

    job = (UpgradeJob.objects.select_related("tenant", "maintenance")
           .filter(pk=job_id, tenant__is_active=True).first())
    if job is None or not integration_enabled(job.tenant, "upgrades"):
        return
    # Somebody was faster.
    if what == ASK and not needs_approval(job):
        return
    title, body = _TITLE[what].format(job.name), _words(job, what, detail)
    people = [u for u in (approvers(job) if what == ASK else workers(job)) if u.pk != actor_id]
    Notification.push(people, kind="software_upgrade", title=title, body=body,
                      url=f"/upgrades/{job.pk}", tenant=job.tenant)
    for user in people:
        try:
            _mail(job, user, what, title, body)
        except Exception:  # noqa: BLE001 - one person's mail must not stop the next one's
            logger.exception("mail about upgrade %s failed", job.pk)
    _channels(job, what, title, body)


def _mail(job, user, what, title, body) -> None:
    from core import email as ek
    from core.told import why_no_mail

    if why_no_mail(user, PREF):
        return
    key = f"upgrade-ask:{job.pk}:{user.pk}"
    if what == ASK and not cache.add(key, 1, ASKED_AGAIN):
        return
    mail = ek.compose(
        title, body, ek.facts(_facts(job)), path=f"/upgrades/{job.pk}",
        action="Look at the upgrade" if what == ASK else "Open the upgrade",
        why="You can approve software upgrades." if what == ASK
        else "You worked on this software upgrade.",
        off=ek.OWN_MAILS, kicker="Software upgrades")
    if not ek.send_mail(mail, [user.email], tenant=job.tenant, reader=user) and what == ASK:
        cache.delete(key)


def _channels(job, what, title, body) -> None:
    from monitoring.notify import About, notify_plain

    for channel in job.notify_channels.filter(enabled=True, tenant_id=job.tenant_id):
        # An incident is for what went wrong; that it is all done closes it.
        if channel.kind == "pagerduty" and what in (ASK, APPROVED, NOT_COPIED, LATE, NOT_READY):
            continue
        notify_plain(channel, title, body, {
            "kind": "software_upgrade", "kicker": "Software upgrades", "upgrade": str(job.pk),
            "state": what, "severity": _SEVERITY[what], "resolved": what == SUCCEEDED,
            "dedup_key": f"software-upgrade:{job.pk}",
        }, about=About(subject=title, lead=body, facts=_facts(job), path=f"/upgrades/{job.pk}",
                       action="Open the upgrade", kicker="Software upgrades"))

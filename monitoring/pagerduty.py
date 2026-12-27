"""PagerDuty beyond sending it alerts: asking it, and acknowledging both ways.

Sending goes through the Events API with the channel's routing key
(:mod:`monitoring.notify`). Asking goes through the REST API with an API key
that may be read-only (``api_key`` in the channel's secrets), so Danbyte needs
no address that PagerDuty can reach: :func:`poll` asks every minute.

* An alert acknowledged in Danbyte is acknowledged in PagerDuty with an event
  (:func:`write_back`), which needs no API key.
* An incident acknowledged in PagerDuty acknowledges its alert here
  (:func:`pull_acks`).
"""
from __future__ import annotations

import logging
from urllib.parse import quote

import django_rq
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.ssrf import safe_get

log = logging.getLogger("monitoring.pagerduty")

#: The name PagerDuty has as the source of an acknowledgement.
SYSTEM = "pagerduty"

#: Where an account is kept (docs.pagerduty.com/get-started/service-regions).
REGIONS = ("us", "eu")
_HOST = {"us": "pagerduty.com", "eu": "eu.pagerduty.com"}

#: PagerDuty's largest page, and how many pages one question reads.
PAGE, PAGES = 100, 20
#: Incidents looked into for the alerts they hold, per channel and minute.
LOOKUPS = 40


class PagerDutyError(Exception):
    """PagerDuty gave no answer that can be used. The text is for people."""

    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


def _host(cfg: dict) -> str:
    return _HOST.get(cfg.get("region") or "us", _HOST["us"])


def events_url(cfg: dict) -> str:
    return f"https://events.{_host(cfg)}/v2/enqueue"


def get(cfg: dict, path: str, params=None) -> dict:
    """One answer of the REST API. ``path`` parts must be quoted."""
    from .notify import _proxies, _timeout

    try:
        r = safe_get(
            f"https://api.{_host(cfg)}{path}", params=params or {},
            headers={"Authorization": f"Token token={cfg.get('api_key', '')}",
                     "Accept": "application/vnd.pagerduty+json;version=2"},
            timeout=_timeout(), proxies=_proxies(),
        )
    except Exception as exc:  # noqa: BLE001 - whatever it is, there is no answer
        log.warning("pagerduty %s: %s", path, type(exc).__name__)
        raise PagerDutyError("PagerDuty could not be reached.") from None
    if r.status_code == 200:
        try:
            data = r.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            return data
        raise PagerDutyError("PagerDuty gave an answer that can't be read.")
    raise PagerDutyError({
        401: "PagerDuty refused the API key.",
        403: "The API key may not read this in PagerDuty.",
        404: "PagerDuty doesn't have this any more.",
        429: "PagerDuty was asked too often. Danbyte asks again in a minute.",
    }.get(r.status_code, f"PagerDuty answered HTTP {r.status_code}."), r.status_code)


def get_all(cfg: dict, path: str, name: str, params=None) -> list[dict]:
    """Every page of a list."""
    rows: list[dict] = []
    for page in range(PAGES):
        data = get(cfg, path, {**(params or {}), "limit": PAGE, "offset": page * PAGE})
        rows += data.get(name) or []
        if not data.get("more"):
            return rows
    log.warning("pagerduty %s has more than %s rows", path, len(rows))
    return rows


def check_key(cfg: dict) -> None:
    """Raise when PagerDuty refuses the key. That it can't be reached now says
    nothing about the key."""
    try:
        get(cfg, "/incidents", {"limit": 1})
    except PagerDutyError as exc:
        if exc.status in (401, 403):
            raise


# ── acknowledged in Danbyte ─────────────────────────────────────────────────


def write_back(alert, acknowledged, **kwargs) -> None:
    """Queue it for the PagerDuty channels of the tenant. PagerDuty has no
    event that takes an acknowledgement back, so that stays in Danbyte."""
    from .models import Alert, NotificationChannel

    if not NotificationChannel.objects.filter(
            tenant_id=alert.tenant_id, kind="pagerduty", enabled=True).exists():
        return
    if not acknowledged:
        # What was acknowledged there before now doesn't count again.
        with transaction.atomic():
            row = Alert.objects.select_for_update().filter(pk=alert.pk).first()
            if row is not None:
                alert.detail = {**(row.detail or {}),
                                "pagerduty_cleared": timezone.now().isoformat()}
                Alert.objects.filter(pk=alert.pk).update(detail=alert.detail)
        return
    alert_id = str(alert.pk)
    transaction.on_commit(lambda: django_rq.get_queue("high").enqueue(
        send_ack, alert_id, job_timeout=120))


def send_ack(alert_id: str) -> int:
    """Acknowledge the incident of an alert in PagerDuty. Returns how many
    channels were told. A key that PagerDuty doesn't know changes nothing."""
    from .models import Alert, NotificationChannel
    from .notify import _post, _proxies, _scope_allows, _timeout, _wants

    alert = Alert.objects.filter(
        pk=alert_id, status="firing", acknowledged_at__isnull=False).first()
    if alert is None:
        return 0
    n = 0
    for channel in NotificationChannel.objects.filter(
            tenant_id=alert.tenant_id, kind="pagerduty", enabled=True,
    ).select_related("match_prefix", "match_ip"):
        cfg = channel.transport_config()
        if not cfg.get("routing_key") or not _wants(
                channel, alert.check_status, alert.severity) or not _scope_allows(
                channel, alert.address, alert.target_ip_id):
            continue
        try:
            _post(events_url(cfg), json={
                "routing_key": cfg["routing_key"], "event_action": "acknowledge",
                "dedup_key": alert.dedup_key,
            }, timeout=_timeout(), proxies=_proxies())
            n += 1
        except Exception:  # noqa: BLE001 - one channel must not break others
            log.exception("acknowledging in PagerDuty channel %s failed", channel.name)
    return n


# ── acknowledged in PagerDuty ───────────────────────────────────────────────


def _last_ack(incident: dict):
    """``(when, who)`` of the latest acknowledgement, or None."""
    found = []
    for a in incident.get("acknowledgements") or []:
        at = parse_datetime(str(a.get("at") or ""))
        if at is not None and timezone.is_aware(at):
            found.append((at, str((a.get("acknowledger") or {}).get("summary") or "")))
    return max(found, default=None)


def pull_acks(channel) -> int:
    """Acknowledge the alerts whose incident somebody acknowledged in
    PagerDuty. Returns how many."""
    from .models import Alert

    cfg = channel.transport_config()
    open_ = dict(Alert.objects.filter(
        tenant_id=channel.tenant_id, status="firing", acknowledged_at__isnull=True,
    ).order_by("opened_at").values_list("dedup_key", "opened_at"))
    if not cfg.get("api_key") or not open_:
        return 0
    first = min(open_.values())
    n = looked = 0
    # An old incident can hold a new alert, so not only those of the last days.
    for incident in get_all(cfg, "/incidents", "incidents", {
            "statuses[]": "acknowledged", "date_range": "all"}):
        ack = _last_ack(incident)
        if ack is None or ack[0] < first:
            continue
        keys = [incident["incident_key"]] if incident.get("incident_key") else None
        if keys is None:
            # With alerts below it, the incident itself has no key.
            count = (incident.get("alert_counts") or {}).get("all")
            seen = f"pagerduty:alerts:{channel.pk}:{incident.get('id')}:{count}"
            keys = cache.get(seen)
            if keys is None:
                if looked >= LOOKUPS:
                    continue  # the next minute
                looked += 1
                keys = [a.get("alert_key") for a in get_all(
                    cfg, f"/incidents/{quote(str(incident.get('id')), safe='')}/alerts",
                    "alerts")]
                cache.set(seen, keys, 86400)
        for key in keys:
            if key in open_:
                n += _acknowledge(channel.tenant_id, key, *ack)
    return n


def _acknowledge(tenant_id, key: str, at, who: str) -> int:
    from .alerts import set_acknowledged
    from .models import Alert

    with transaction.atomic():
        alert = Alert.objects.select_for_update().filter(
            tenant_id=tenant_id, dedup_key=key, status="firing", acknowledged_at__isnull=True,
        ).first()
        if alert is None or at < alert.opened_at:
            return 0
        cleared = parse_datetime(str((alert.detail or {}).get("pagerduty_cleared") or ""))
        if cleared is not None and at <= cleared:
            return 0
        set_acknowledged(alert, True, source=SYSTEM,
                         note=f"In PagerDuty, by {who}." if who else "In PagerDuty.")
    return 1


# ── every minute ────────────────────────────────────────────────────────────


def channels():
    """The channels that Danbyte can ask something, whether alerts go there or
    not."""
    from core.tenant_lock import leave_out

    from .models import NotificationChannel

    return [c for c in leave_out(NotificationChannel.objects.filter(
        kind="pagerduty")).select_related("tenant") if c.secret_set("api_key")]


def queue_poll() -> bool:
    """Ask PagerDuty in a job of its own: a slow answer must not hold up the
    alerts. Not while the last one still runs."""
    if not channels() or not cache.add("pagerduty:poll", 1, 300):
        return False
    django_rq.get_queue("default").enqueue(poll, job_timeout=280)
    return True


def poll() -> dict:
    from oncall.pagerduty import sync_all

    try:
        acks = 0
        for channel in channels():
            if not channel.enabled:
                continue
            try:
                acks += pull_acks(channel)
            except PagerDutyError as exc:
                log.warning("acknowledgements of PagerDuty channel %s: %s", channel.name, exc)
            except Exception:  # noqa: BLE001 - one channel must not break others
                log.exception("acknowledgements of PagerDuty channel %s failed", channel.name)
        return {"acknowledged": acks, "schedules": sync_all()}
    finally:
        cache.delete("pagerduty:poll")

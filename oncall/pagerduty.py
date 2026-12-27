"""A team whose schedule is kept in PagerDuty.

Its shifts are read every minute and kept as :class:`OnCallPagerDutyShift`, so
that the badge, the calendar and the API read them like any other. Danbyte
never changes them, and sends such a team no mails of its own: PagerDuty calls,
texts or mails who is on call, and decides who is next.

PagerDuty has two schedule APIs that each know only their own schedules: the
newer ``/v3/schedules`` and the older ``/schedules``. Both are asked.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api.contact_people import contact_for_user, contact_name_for
from api.models import Contact
from monitoring.pagerduty import PagerDutyError, get, get_all

from .models import OnCallPagerDutyShift, OnCallTeam
from .planning import read_until, record

log = logging.getLogger("oncall.pagerduty")

#: When what was read last is this old, people are told.
OUTDATED = timedelta(minutes=15)
#: How long a person's name and address are kept before they are asked again.
PERSON = 3600


def schedules(cfg: dict) -> list[dict]:
    """``[{id, name}]`` of the schedules in PagerDuty, of both kinds."""
    out = {}
    for path in ("/v3/schedules", "/schedules"):
        try:
            rows = get_all(cfg, path, "schedules")
        except PagerDutyError as exc:
            # An account without the newer kind.
            if path.startswith("/v3") and exc.status in (400, 404):
                continue
            raise
        for s in rows:
            if s.get("id"):
                out[str(s["id"])] = str(s.get("summary") or s.get("name") or s["id"])
    return [{"id": pk, "name": name}
            for pk, name in sorted(out.items(), key=lambda row: row[1].lower())]


def _read(cfg: dict, schedule: str, start: datetime, end: datetime) -> tuple[str, list]:
    """``(name, [(start, end, user id, name of the user)])``."""
    pk = quote(schedule, safe="")
    # Shifts with their own start and end, not cut at the edge of the window.
    window = {"since": start.isoformat(), "until": end.isoformat(), "overflow": "true"}
    try:
        data = get(cfg, f"/v3/schedules/{pk}", {
            **window, "include[]": "final_schedule"}).get("schedule") or {}
    except PagerDutyError as exc:
        if exc.status not in (400, 404):
            raise
        data = get(cfg, f"/schedules/{pk}", window).get("schedule") or {}
        rows = [(e.get("start"), e.get("end"), e.get("user") or {})
                for e in (data.get("final_schedule") or {}).get("rendered_schedule_entries") or []]
        rows = [(a, b, u.get("id"), u.get("summary")) for a, b, u in rows]
    else:
        rows = [(s.get("start_time"), s.get("end_time"), (s.get("member") or {}).get("user_id"), "")
                for s in (data.get("final_schedule") or {}).get("computed_shift_assignments")
                or []]
    out = []
    for a, b, user, name in rows:
        a, b = parse_datetime(str(a or "")), parse_datetime(str(b or ""))
        if user and a and b and timezone.is_aware(a) and timezone.is_aware(b) and a < b and (
                b > start and a < end):
            out.append((a, min(b, end), str(user), str(name or "")))
    return str(data.get("name") or data.get("summary") or schedule), sorted(out)


def _person(channel, cfg: dict, user: str, name: str) -> tuple[str, str]:
    """``(name, address)`` of a user of PagerDuty."""
    key = f"pagerduty:user:{channel.pk}:{user}"
    found = cache.get(key)
    if found is None:
        try:
            data = get(cfg, f"/users/{quote(user, safe='')}").get("user") or {}
        except PagerDutyError as exc:
            if exc.status not in (403, 404):
                raise
            data = {}  # deleted since
        found = (str(data.get("name") or name or user).strip(),
                 str(data.get("email") or "").strip())
        cache.set(key, found, PERSON)
    return found


def _contact(tenant, name: str, email: str) -> Contact:
    """Who this is in Danbyte: by the email address, or by the name when
    PagerDuty gives none. A new contact when there is nobody."""
    mine = Contact.objects.filter(tenant=tenant)
    if not email:
        found = mine.filter(name=name).first()
    else:
        found = mine.filter(email__iexact=email).order_by(
            F("user").asc(nulls_last=True), "created_at").first()
        if found is None or found.user_id is None:
            users = get_user_model().objects.filter(
                is_active=True, email__iexact=email, profile__tenants=tenant)[:2]
            if len(users) == 1:
                return contact_for_user(tenant, users[0])[0]
    if found is None:
        # As for an account: "Ann Smith", or "Ann Smith (PagerDuty)" when
        # somebody else has that name.
        found = Contact.objects.create(tenant=tenant, email=email, name=contact_name_for(
            SimpleNamespace(first_name=name, last_name="", username="PagerDuty"), tenant))
    return found


def sync(team: OnCallTeam, now: datetime | None = None) -> bool:
    """Read the schedule of one team. What was read last stays when PagerDuty
    doesn't answer, and the team says why."""
    now = now or timezone.now()
    row = OnCallTeam.objects.filter(pk=team.pk)
    channel = team.pagerduty_channel
    try:
        cfg = channel.transport_config() if channel else {}
        if not cfg.get("api_key"):
            raise PagerDutyError("The PagerDuty channel has no API key.")
        name, rows = _read(cfg, team.pagerduty_schedule, now, read_until(now))
        people = {user: _person(channel, cfg, user, said) for _, _, user, said in rows}
        with transaction.atomic():
            held = row.select_for_update().first()
            if held is None or (held.pagerduty_channel_id, held.pagerduty_schedule) != (
                    channel.pk, team.pagerduty_schedule):
                return False  # another one was picked meanwhile
            contacts = {u: _contact(team.tenant, *who).pk for u, who in people.items()}
            _store(held, [(a, b, contacts[u]) for a, b, u, _ in rows], now)
            row.update(pagerduty_schedule_name=name[:255], pagerduty_error="",
                       pagerduty_synced_at=now)
    except PagerDutyError as exc:
        row.update(pagerduty_error=str(exc)[:255])
        return False
    return True


def problem(team: OnCallTeam, now: datetime) -> str:
    """Why the schedule shown may not be what PagerDuty has now, or ""."""
    at = team.pagerduty_synced_at
    if not team.pagerduty_schedule or (at is not None and now - at < OUTDATED):
        return ""
    # Without an error nothing asked: the workers of Danbyte don't run.
    return team.pagerduty_error or "Danbyte's workers have not read it."


def _store(team, rows: list[tuple], now: datetime) -> None:
    """Replace what is still to come. Who was on call until now is written down
    first when somebody else is on now than was read before."""
    kept = OnCallPagerDutyShift.objects.filter(team=team)
    was = [(s.starts_at, s.ends_at, s.contact_id) for s in kept.filter(
        ends_at__gt=now).order_by("pk")]
    on = {c: a for a, b, c in was if a <= now}
    if set(on) == {c for a, b, c in rows if a <= now}:
        # The same shift, however PagerDuty cuts its beginning.
        rows = [(on[c] if a <= now else a, b, c) for a, b, c in rows]
        if rows == was:
            return
    else:
        record([team], now)
        team.refresh_from_db(fields=["recorded_until"])
    kept.filter(ends_at__gt=now).delete()
    kept.filter(ends_at__lte=team.recorded_until).delete()
    OnCallPagerDutyShift.objects.bulk_create([
        OnCallPagerDutyShift(team=team, starts_at=a, ends_at=b, contact_id=c)
        for a, b, c in rows])


def sync_all(now: datetime | None = None) -> int:
    """Read the schedules of all teams kept in PagerDuty. Returns how many
    could be read."""
    from core.tenant_lock import leave_out

    n = 0
    for team in leave_out(OnCallTeam.objects.exclude(pagerduty_schedule="")).select_related(
            "tenant", "pagerduty_channel"):
        try:
            n += sync(team, now)
        except Exception:  # noqa: BLE001 - one team must not break others
            log.exception("PagerDuty schedule of on-call team %s failed", team.name)
    return n

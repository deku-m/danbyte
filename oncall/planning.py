"""From the database to :mod:`oncall.engine` and back: plans, and the past.

:func:`segments` gives a team's schedule for a window: the stored turns up to
``recorded_until``, worked out after that.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from api.models import Contact
from core.timezones import resolve_timezone
from monitoring.sla_time import Holidays

from .engine import OFF, Away, Plan, Planned, Rotation, Segment, schedule
from .models import OnCallAbsence, OnCallPagerDutyShift, OnCallShift, OnCallTeam, OnCallTurn

#: Changes this close together are one change: a team is saved in several
#: writes, and the states in between never were.
ONE_CHANGE = timedelta(seconds=5)

#: How far ahead a schedule of PagerDuty is read.
PAGERDUTY_AHEAD = timedelta(days=120)


def gone(ids, tenant=None) -> frozenset:
    """Contacts that were an account which is now deactivated or deleted."""
    qs = Contact.objects.filter(pk__in=ids, user__isnull=True, account_was__isnull=False)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    return frozenset(qs.values_list("pk", flat=True))


def shut_out(ids) -> frozenset:
    """Who must not be mailed: :func:`gone`, and accounts that may not open the
    tenant any more. They stay in the rotation, where they can be replaced."""
    from auth_api.permissions import user_can_access_tenant

    return gone(ids) | frozenset(
        c.pk for c in Contact.objects.filter(
            pk__in=ids, user__isnull=False).select_related("user", "tenant")
        if not user_can_access_tenant(c.user, c.tenant))


def with_plan(qs):
    return qs.select_related(
        "fallback__user__profile", "second__user__profile", "holiday_calendar").prefetch_related(
        "rotations__members__contact__user__profile"
    )


def plans(teams, since: datetime) -> dict:
    """``{team id: Plan}`` with everything that matters from ``since`` on."""
    teams = list(teams)
    elsewhere = [t for t in teams if t.pagerduty_schedule]
    teams = [t for t in teams if not t.pagerduty_schedule]
    shifts, away = defaultdict(list), defaultdict(list)
    for s in OnCallPagerDutyShift.objects.filter(
        team__in=elsewhere, ends_at__gt=since
    ).order_by("pk") if elsewhere else ():
        shifts[s.team_id].append(Planned(None, s.contact_id, s.starts_at, s.ends_at))
    for s in OnCallShift.objects.filter(
        team__in=teams, ends_at__gt=since
    ).order_by("created_at", "pk"):
        shifts[s.team_id].append(Planned(s.pk, s.contact_id, s.starts_at, s.ends_at, s.is_cover,
                                         s.rotation_id))
    for a in OnCallAbsence.objects.filter(
        tenant__in={t.tenant_id for t in teams}, ends_at__gt=since
    ).order_by("created_at", "pk"):
        away[a.tenant_id].append(Away(a.contact_id, a.starts_at, a.ends_at, a.cover_id))
    lost = gone({m.contact_id for t in teams for r in t.rotations.all() for m in r.members.all()}
                | {s.contact for rows in shifts.values() for s in rows}
                | {a.cover for rows in away.values() for a in rows if a.cover})
    return {
        t.pk: build(t, shifts[t.pk], away[t.tenant_id], lost)
        for t in teams
    } | {
        # PagerDuty decides, also about time away and accounts.
        t.pk: Plan(zone=zone_of(t), shifts=tuple(shifts[t.pk]),
                   until=read_until(t.pagerduty_synced_at or timezone.now()))
        for t in elsewhere
    }


def read_until(at: datetime) -> datetime:
    """Up to when a schedule of PagerDuty is known that was read ``at``. The
    same all day, so that the last shift doesn't grow each minute."""
    return (at + PAGERDUTY_AHEAD).replace(hour=0, minute=0, second=0, microsecond=0)


def zone_of(team) -> ZoneInfo:
    return ZoneInfo(resolve_timezone(team.time_zone) or "UTC")


def holidays_of(team) -> Holidays:
    return Holidays(team.holiday_calendar.dates if team.holiday_calendar else ())


def build(team, shifts=(), away=(), lost=frozenset()) -> Plan:
    return Plan(
        zone=zone_of(team),
        rotations=tuple(
            Rotation(
                tuple(m.contact_id for m in r.members.all()), r.starts_on, r.turn_days,
                r.handover_at, r.pk, r.name, frozenset(r.hours_days or ()), r.hours_from,
                r.hours_to,
            ) for r in team.rotations.all()),
        hours_days=frozenset(team.hours_days or ()),
        hours_from=team.hours_from,
        hours_to=team.hours_to,
        shifts=tuple(shifts),
        away=tuple(away),
        gone=lost,
        holidays=holidays_of(team),
    )


def segments(teams, start: datetime, end: datetime) -> dict:
    """``{team id: [(Segment, stored turn or None)]}``. The past before a team
    was made is left out."""
    teams = list(teams)
    ready = plans(teams, start)
    past = defaultdict(list)
    for t in OnCallTurn.objects.filter(
        team__in=teams, ends_at__gt=start, starts_at__lt=end
    ).select_related("contact__user__profile", "instead__user__profile"):
        past[t.team_id].append(t)
    out = {}
    for team in teams:
        rows = [
            (Segment(max(t.starts_at, start), min(t.ends_at, end), t.contact_id, t.source,
                     t.instead_id, t.reason, None, t.rotation), t)
            for t in past[team.pk]
        ]
        for seg in schedule(ready[team.pk], max(start, team.recorded_until), end):
            last = rows[-1] if rows else None
            if last and last[1] is not None and last[0].end == seg.start and (
                last[0].contact, last[0].source, last[0].instead, last[0].reason, last[0].rotation,
            ) == (seg.contact, seg.source, seg.instead, seg.reason, seg.rotation):
                # One turn, cut only by when it was written down.
                rows[-1] = (Segment(last[0].start, seg.end, seg.contact, seg.source,
                                    seg.instead, seg.reason, seg.shift, seg.rotation), None)
            else:
                rows.append((seg, None))
        out[team.pk] = rows
    return out


def record(teams, now: datetime | None = None) -> None:
    """Write down who was on call until now. Called before a change."""
    now = now or timezone.now()
    due = list(
        with_plan(OnCallTeam.objects.filter(
            pk__in=[t.pk for t in teams], recorded_until__lt=now - ONE_CHANGE
        ).select_for_update(of=("self",)).order_by("pk"))
    )
    if not due:
        return
    ready = plans(due, min(t.recorded_until for t in due))
    rows = []
    for team in due:
        for seg in schedule(ready[team.pk], team.recorded_until, now):
            if seg.source != OFF:
                rows.append((team, seg))
    names = dict(Contact.objects.filter(
        pk__in={c for _, s in rows for c in (s.contact, s.instead) if c}
    ).values_list("pk", "name"))
    OnCallTurn.objects.bulk_create([
        OnCallTurn(
            team=team, starts_at=seg.start, ends_at=seg.end, source=seg.source, reason=seg.reason,
            rotation=seg.rotation,
            contact_id=seg.contact, contact_name=names.get(seg.contact, ""),
            instead_id=seg.instead, instead_name=names.get(seg.instead, ""),
        )
        for team, seg in rows
    ])
    # An UPDATE: this is bookkeeping, not an edit of the team.
    OnCallTeam.objects.filter(pk__in=[t.pk for t in due]).update(recorded_until=now)

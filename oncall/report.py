"""How many hours each person was, or will be, on call.

From the same segments as the schedule, so the two always agree. Days are those
of the team's own time zone.
"""
from __future__ import annotations

from collections.abc import Container
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from django.db.models import Q

from .engine import NOBODY, OFF, Segment, moment
from .models import OnCallNotice
from .planning import holidays_of, segments, zone_of
from .shifts import turns

HOUR = timedelta(hours=1)
NONE = timedelta(0)


@dataclass
class Row:
    """One person in one rotation of a team, or the hours of nobody. Of a
    contact that is deleted since, there is only the name."""

    contact: object | None
    name: str
    rotation: str
    shifts: int = 0
    total: timedelta = NONE
    weekend: timedelta = NONE
    holiday: timedelta = NONE
    #: The part of the total that is still to come.
    planned: timedelta = NONE
    alerts: set = field(default_factory=set)


def days_of(seg: Segment, zone):
    """The segment cut at each midnight: ``(day, how long)``."""
    at, day = seg.start, seg.start.astimezone(zone).date()
    while at < seg.end:
        day_end = min(moment(day + timedelta(days=1), time(0), zone), seg.end)
        if day_end > at:
            yield day, day_end - at
            at = day_end
        day += timedelta(days=1)


class _Deleted(str):
    """The name of a contact that is no more, in the place of its id."""


def _clip(rows, start: datetime, end: datetime):
    for seg, turn in rows:
        a, b = max(seg.start, start), min(seg.end, end)
        if a < b:
            who = seg.contact
            if who is None and seg.source != NOBODY and turn is not None:
                who = _Deleted(turn.contact_name)
            yield replace(seg, start=a, end=b, contact=who), None


def report(teams, first: date, last: date, now: datetime) -> dict:
    """``{team id: [Row]}`` from the day ``first`` until the day ``last``,
    which is not included: people by name are up to the caller."""
    teams = list(teams)
    if not teams:
        return {}
    window = {t.pk: (moment(first, time(0), zone_of(t)), moment(last, time(0), zone_of(t)))
              for t in teams}
    found = segments(teams, min(a for a, _ in window.values()), max(b for _, b in window.values()))
    out = {}
    for team in teams:
        rows = list(_clip(found[team.pk], *window[team.pk]))
        out[team.pk] = _count(team, rows, zone_of(team), holidays_of(team), now)
    _alerts(teams, window, found, out)
    return {pk: list(rows.values()) for pk, rows in out.items()}


def _row(rows: dict, who, rotation: str) -> Row:
    if (who, rotation) not in rows:
        gone = isinstance(who, _Deleted)
        rows[who, rotation] = Row(None if gone else who, who if gone else "", rotation)
    return rows[who, rotation]


def _count(team, rows, zone, holidays: Container[date], now) -> dict:
    out: dict = {}
    for seg, _ in rows:
        if seg.source == OFF:
            continue
        row = _row(out, seg.contact, seg.rotation)
        for day, long in days_of(seg, zone):
            row.total += long
            if day in holidays:
                row.holiday += long
            elif day.weekday() >= 5:
                row.weekend += long
        row.planned += max(seg.end - max(seg.start, now), NONE)
    for t in turns(rows, whole=True):
        if t.contact is not None:
            _row(out, t.contact, t.rotation).shifts += 1
    return out


def _alerts(teams, window, found, out) -> None:
    """The alerts that a channel mailed to each. Somebody who got them as the
    second person or the fallback has a row too, without hours."""
    notices = OnCallNotice.objects.filter(
        ~Q(event="resolved"), team__in=teams, waiting=False, contact__isnull=False,
        at__gte=min(a for a, _ in window.values()), at__lt=max(b for _, b in window.values()),
    ).order_by("at").values_list("team_id", "contact_id", "alert_id", "at")
    place = dict.fromkeys(out, 0)
    for team, contact, alert, at in notices:
        if not window[team][0] <= at < window[team][1]:
            continue
        rows, n = found[team], place[team]
        while n < len(rows) and rows[n][0].end <= at:
            n += 1
        place[team] = n
        on = rows[n][0] if n < len(rows) and rows[n][0].start <= at else None
        rotation = on.rotation if on and on.contact == contact else ""
        _row(out[team], contact, rotation).alerts.add(alert)


def hours(long: timedelta) -> float:
    return round(long / HOUR, 2)

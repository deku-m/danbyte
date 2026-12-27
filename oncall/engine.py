"""Who is on call: the one place that decides it.

A plain calculation on a :class:`Plan`, without the database, so the badge,
the API, the calendar and a team that is not saved yet all get the same answer.

A cover goes before a shift, a shift before the rotation. Between two of the
same kind, the one planned last goes first. Then:

* outside the team's hours nobody is on call (``off``), except in a shift that
  was planned by hand for that time;
* somebody whose account is gone leaves a gap (``none``), so that it is seen
  and filled instead of skipped;
* the turn of somebody who is away goes to their cover, or else to the next
  person of the rotation who is there.

Times are compared in UTC. A handover is a wall-clock time in the team's zone:
08:00 stays 08:00 when the clocks change.
"""
from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ROTATION, SHIFT, COVER = "rotation", "shift", "cover"
#: Nobody, though somebody should be.
NOBODY = "none"
#: Nobody, as the team is only on call at certain hours.
OFF = "off"

#: Why a person is not the one whose turn it was, or why there is nobody.
AWAY, ACCOUNT = "away", "account"

DAY = timedelta(days=1)

Id = Hashable


@dataclass(frozen=True)
class Planned:
    id: Id
    contact: Id
    start: datetime
    end: datetime
    cover: bool = False


@dataclass(frozen=True)
class Away:
    contact: Id
    start: datetime
    end: datetime
    cover: Id | None = None


@dataclass(frozen=True)
class Plan:
    """All that decides who is on call in one team."""

    zone: ZoneInfo
    members: tuple[Id, ...] = ()
    turn_days: int = 7
    starts_on: date | None = None
    handover_at: time = time(8)
    #: Weekdays (0 is Monday) with hours; none is day and night.
    hours_days: frozenset[int] = frozenset()
    hours_from: time | None = None
    hours_to: time | None = None
    #: In the order they were planned.
    shifts: tuple[Planned, ...] = ()
    away: tuple[Away, ...] = ()
    #: Contacts whose account was deactivated or deleted.
    gone: frozenset[Id] = field(default_factory=frozenset)
    #: Nothing is known from here on, which is not the same as nobody.
    until: datetime | None = None


@dataclass(frozen=True)
class Segment:
    start: datetime
    end: datetime
    contact: Id | None
    source: str
    #: Whose turn it was: somebody covered or away, or the one who left a gap.
    instead: Id | None = None
    reason: str = ""
    shift: Id | None = None

    def same(self, other: Segment) -> bool:
        return replace(self, start=other.start, end=other.end) == other


def moment(day: date, at: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, at, tzinfo=zone).astimezone(UTC)


def _turns(plan: Plan, start: datetime, end: datetime):
    """The rotation's turns that touch the window: (start, end, contact)."""
    if not plan.members or plan.starts_on is None:
        return
    days = (start.astimezone(plan.zone).date() - plan.starts_on).days
    # One turn earlier: on the day of a handover the last turn still runs.
    k = max(0, days // plan.turn_days - 1)
    while True:
        first = moment(plan.starts_on + timedelta(days=k * plan.turn_days),
                       plan.handover_at, plan.zone)
        if first >= end:
            return
        last = moment(plan.starts_on + timedelta(days=(k + 1) * plan.turn_days),
                      plan.handover_at, plan.zone)
        if last > start:
            yield first, last, plan.members[k % len(plan.members)]
        k += 1


def _hours(plan: Plan, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """The team's on-call hours in the window; all of it without hours."""
    if not plan.hours_days or plan.hours_from is None or plan.hours_to is None:
        return [(start, end)]
    out = []
    day = start.astimezone(plan.zone).date() - DAY
    last = end.astimezone(plan.zone).date()
    while day <= last:
        if day.weekday() in plan.hours_days:
            until = day if plan.hours_to > plan.hours_from else day + DAY
            out.append((moment(day, plan.hours_from, plan.zone),
                        moment(until, plan.hours_to, plan.zone)))
        day += DAY
    return out


def _absence(plan: Plan, contact: Id, at: datetime) -> Away | None:
    return next((a for a in plan.away if a.contact == contact and a.start <= at < a.end), None)


def _free(plan: Plan, contact: Id, at: datetime) -> bool:
    return contact not in plan.gone and _absence(plan, contact, at) is None


def _stand_in(plan: Plan, contact: Id, absence: Away, at: datetime) -> Id | None:
    """Who takes the turn of somebody away."""
    if absence.cover is not None and _free(plan, absence.cover, at):
        return absence.cover
    order = plan.members
    here = order.index(contact) if contact in order else -1
    for k in range(1, len(order) + 1):
        other = order[(here + k) % len(order)]
        if other != contact and _free(plan, other, at):
            return other
    return None


def next_free(plan: Plan, after: Id | None, now: datetime) -> Id | None:
    """The next person of the rotation who can be reached now."""
    return _stand_in(plan, after, Away(after, now, now), now)


def is_free(plan: Plan, contact: Id, now: datetime) -> bool:
    return _free(plan, contact, now)


def schedule(plan: Plan, start: datetime, end: datetime) -> list[Segment]:
    """The window cut into stretches with one answer each: in order, without
    gaps or overlaps. It stops where nothing more is known."""
    if plan.until is not None:
        end = min(end, plan.until)
    if end <= start:
        return []
    turns = list(_turns(plan, start, end))
    planned = [s for s in plan.shifts if s.start < end and s.end > start]
    # Weakest first, so that the last one that is on wins.
    planned = [s for s in planned if not s.cover] + [s for s in planned if s.cover]
    hours = _hours(plan, start, end)

    edges = {start, end}
    for a, b in (*((t[0], t[1]) for t in turns), *((s.start, s.end) for s in planned),
                 *hours, *((a.start, a.end) for a in plan.away)):
        edges.update(x for x in (a, b) if start < x < end)
    order = sorted(edges)

    out: list[Segment] = []
    for a, b in zip(order, order[1:], strict=False):
        seg = _decide(plan, turns, planned, hours, a, b)
        if out and out[-1].same(seg):
            out[-1] = replace(out[-1], end=b)
        else:
            out.append(seg)
    return out


def _decide(plan, turns, planned, hours, a: datetime, b: datetime) -> Segment:
    turn = next((who for s, e, who in turns if s <= a < e), None)
    now = [s for s in planned if s.start <= a < s.end]
    top = now[-1] if now else None
    if top is None:
        if not any(s <= a < e for s, e in hours):
            return Segment(a, b, None, OFF)
        if turn is None:
            return Segment(a, b, None, NOBODY)
        who, source = turn, ROTATION
    else:
        who, source = top.contact, COVER if top.cover else SHIFT
    shift = top.id if top else None

    if who in plan.gone:
        return Segment(a, b, None, NOBODY, who, ACCOUNT, shift)
    absence = _absence(plan, who, a)
    if absence is not None:
        other = _stand_in(plan, who, absence, a)
        return Segment(a, b, other, source if other is not None else NOBODY, who, AWAY, shift)
    if source == COVER:
        below = [s for s in now if not s.cover]
        instead = below[-1].contact if below else turn
        return Segment(a, b, who, source, instead if instead != who else None, "", shift)
    return Segment(a, b, who, source, shift=shift)


#: How far ahead the end of a turn is looked for.
AHEAD = 400 * DAY


def current(plan: Plan, now: datetime) -> tuple[Segment, Segment | None, bool]:
    """What holds now, who comes next (off hours passed over), and whether the
    end of the first is known: nothing may be planned to change."""
    span = 8 * DAY
    while True:
        segs = schedule(plan, now, now + span) or [Segment(now, now + span, None, NOBODY)]
        nxt = next((s for s in segs[1:] if s.source != OFF and
                    (s.contact, s.source == NOBODY) !=
                    (segs[0].contact, segs[0].source == NOBODY)), None)
        if nxt is not None or span >= AHEAD:
            return segs[0], nxt, len(segs) > 1
        span = min(span * 7, AHEAD)

"""Mails about somebody's own shift: the day before, when it begins and when it
is over.

A shift here is what a person sees as one: from when they are on call for a team
until somebody else is, over any nights and weekends outside the team's hours.
With a rotation for the day and one for the night, a week of nights is one shift.
Only for accounts, who each choose which of the three they get
(``notify_oncall_*`` in :mod:`auth_api.user_prefs`).

The mail at the beginning lists the open alerts of the team, and counts as
having heard of them (:class:`OnCallNotice`).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from api.models import Contact

from .alerting import Person, mails, sent
from .engine import AHEAD, OFF
from .models import OnCallNotice, OnCallShiftMail, OnCallTeam
from .planning import segments, shut_out, with_plan

log = logging.getLogger("oncall.shifts")

Kind = OnCallShiftMail.Kind

PREFS = {Kind.BEFORE: "notify_oncall_before", Kind.START: "notify_oncall_start",
         Kind.END: "notify_oncall_end"}

#: The hours of a team come back every week, so this sees over any gap.
WEEK = timedelta(days=8)
#: How long before a shift its mail goes out, and how short before it no more.
BEFORE, TOO_SHORT = timedelta(days=1), timedelta(hours=1)
#: A beginning or end older than this is no news.
LATE = timedelta(hours=1)
#: How long to remember what was sent.
KEEP = timedelta(days=60)
#: Alerts a mail names; the rest is counted.
SHOWN = 25


@dataclass
class Turn:
    start: datetime
    #: Null when nothing is planned to change.
    end: datetime | None
    contact: object
    instead: object = None
    #: How many alerts its person was mailed about.
    alerts: int = 0
    #: The name of the rotation it is a part of.
    rotation: str = ""


def turns(rows, whole: bool = False) -> list[Turn]:
    """The segments of a team as shifts of one person, or of nobody. ``whole``:
    a shift goes on over the hours of the team's other rotations."""
    out: list[Turn] = []
    last: dict[str, Turn] = {}
    for seg, _ in rows:
        if seg.source == OFF:
            continue
        held = out[-1] if out and out[-1].contact == seg.contact else None
        if held is None and whole and seg.contact is not None and seg.rotation:
            mine = last.get(seg.rotation)
            held = mine if mine and mine.contact == seg.contact else None
        if held is None:
            held = Turn(seg.start, seg.end, seg.contact, seg.instead, rotation=seg.rotation)
            out.append(held)
        held.end = seg.end
        last[seg.rotation] = held
    return out


def send_shift_mails(now=None) -> int:
    """Send the mails that are due. Returns how many went out."""
    from core.tenant_lock import leave_out

    now = now or timezone.now()
    OnCallShiftMail.objects.filter(shift_at__lt=now - KEEP).delete()
    teams = [t for t in with_plan(leave_out(
        # PagerDuty tells its own people.
        OnCallTeam.objects.filter(pagerduty_schedule=""))).select_related("tenant")
             if mails(t.tenant_id)]
    ready = segments(teams, now - WEEK, now + WEEK)
    n = 0
    for team in teams:
        try:
            for kind, turn, following in due(turns(ready[team.pk], whole=True), now):
                n += _send(team, kind, turn, following, now)
        except Exception:  # noqa: BLE001 - one team must not break others
            log.exception("shift mails of on-call team %s failed", team.name)
    return n


def due(rows: list[Turn], now) -> list[tuple]:
    """``[(kind, turn, the turn after it)]``."""
    out = []
    for n, turn in enumerate(rows):
        # Who follows in the same rotation, not who has the next night.
        after = next((r for r in rows[n + 1:] if r.rotation == turn.rotation),
                     rows[n + 1] if n + 1 < len(rows) else None)
        if turn.contact is None:
            continue
        # What was already on at the edge of the window began before it.
        known = turn.start > now - WEEK
        if now + TOO_SHORT <= turn.start <= now + BEFORE:
            out.append((Kind.BEFORE, turn, after))
        elif known and now - LATE < turn.start <= now < turn.end:
            out.append((Kind.START, turn, after))
        elif now - LATE < turn.end <= now:
            out.append((Kind.END, turn, after))
    return out


def _send(team, kind, turn: Turn, following, now) -> bool:
    from auth_api import user_prefs
    from core import email as ek

    contact = Contact.objects.select_related("user").filter(
        pk=turn.contact, user__is_active=True).first()
    if contact is None or not contact.email.strip() or shut_out([contact.pk]) or (
            not user_prefs.get(contact.user, PREFS[kind])):
        return False
    row, new = OnCallShiftMail.objects.get_or_create(
        team=team, contact=contact, kind=kind,
        shift_at=turn.end if kind == Kind.END else turn.start)
    if not new:
        return False
    if turn.end >= now + WEEK:
        turn.end = _end(team, turn, now)
    names = dict(Contact.objects.filter(
        pk__in={t for t in (turn.instead, following and following.contact) if t}
    ).values_list("pk", "name"))
    person = Person(contact.email.strip(), contact, [(team, OnCallNotice.Reason.START)])
    alerts = [] if kind == Kind.BEFORE else _open_alerts(team)
    if kind == Kind.END:
        turn.alerts = OnCallNotice.objects.filter(
            ~Q(event="resolved"), team=team, contact=contact, waiting=False,
            at__gte=turn.start, at__lt=turn.end).values("alert").distinct().count()
    mail = shift_mail(kind, team, turn, following, names, alerts, person)
    if not ek.send_mail(mail, [person.address], tenant=team.tenant_id):
        # Tried again the next minute.
        row.delete()
        return False
    if kind == Kind.START:
        _heard(team, person, alerts)
    return True


def _end(team, turn: Turn, now) -> datetime | None:
    """The end of a shift that is longer than the window."""
    limit = now + AHEAD
    long = next((t for t in turns(segments([team], now, limit)[team.pk], whole=True)
                 if t.contact == turn.contact and t.end > turn.start), None)
    return long.end if long and long.end < limit else None


def _open_alerts(team) -> list:
    """The firing alerts that a channel mailed to this team."""
    from monitoring.models import Alert

    return list(Alert.objects.filter(
        status="firing", flapping=False,
        pk__in=OnCallNotice.objects.filter(team=team, waiting=False).values("alert"),
    ).select_related("target_ip__assigned_device__site", "target_ip__site",
                     "target_ip__prefix__site", "template", "watched_endpoint")
        .order_by("opened_at"))


def _heard(team, person, alerts) -> None:
    """The alerts of the mail count as told, for each channel they came by."""
    by_channel: dict = {}
    for n in OnCallNotice.objects.filter(
        team=team, waiting=False, alert__in=alerts,
    ).select_related("channel"):
        by_channel.setdefault(n.channel, set()).add(n.alert_id)
    for channel, ids in by_channel.items():
        sent(channel, person, [a for a in alerts if a.pk in ids], "shift")


# ── the words ───────────────────────────────────────────────────────────────


def shift_mail(kind, team, turn: Turn, following, names: dict, alerts, person):
    return {Kind.BEFORE: _before, Kind.START: _start, Kind.END: _over}[kind](
        team, turn, following, names, alerts, person)


def _compose(team, kind, person, subject, lead, *parts, **how):
    from core import email as ek

    why = {
        Kind.BEFORE: "You get this because your on-call shift is coming up.",
        Kind.START: "You get this because your on-call shift began.",
        Kind.END: "You get this because your on-call shift ended.",
    }[kind]
    return ek.compose(subject, lead, *parts, why=why, off=ek.ON_CALL_MAILS,
                      kicker="On-call", **how)


def _clock(team, person):
    from auth_api.user_prefs import Clock

    return Clock(person.contact.user, team.tenant)


def _hours_of(team, name: str) -> str:
    """"Night, 20:00 to 08:00"."""
    row = next((r for r in team.rotations.all() if r.name == name), None) if name else None
    if row is None or not row.hours_days:
        return name
    return f"{name}, {row.hours_from:%H:%M} to {row.hours_to:%H:%M}"


def _facts(team, turn, clock, names, *more):
    from core import email as ek

    return ek.facts([
        ("Team", team.name), ("Rotation", _hours_of(team, turn.rotation)),
        ("From", clock.at(turn.start)),
        ("Until", clock.at(turn.end) if turn.end else "No end planned"),
        ("Instead of", names.get(turn.instead, "")), *more])


def _table(alerts):
    from core import email as ek
    from monitoring.notify import alert_words, severity_kind, where_is

    return ek.listing(["Target", "Where", "Severity", "Detail", "Acknowledged"], [
        [a.where, where_is(a.target_ip), (a.severity, severity_kind(a.severity)),
         alert_words(a), "Yes" if a.acknowledged_at else "No"] for a in alerts[:SHOWN]],
        heading="Open alerts", more=max(len(alerts) - SHOWN, 0))


def _count(alerts) -> str:
    if not alerts:
        return "No alerts are open."
    return "1 alert is open." if len(alerts) == 1 else f"{len(alerts)} alerts are open."


def _before(team, turn, following, names, alerts, person):
    clock = _clock(team, person)
    return _compose(
        team, Kind.BEFORE, person, f"On call from {clock.at(turn.start)}: {team.name}",
        f"You are on call for {team.name} from {clock.at(turn.start)}. If you can't, "
        "ask somebody to cover for you.",
        _facts(team, turn, clock, names), path="/on-call", action="Open On-call")


def _start(team, turn, following, names, alerts, person):
    from core import email as ek

    from .acknowledge import path

    how = {"path": "/on-call", "action": "Open On-call"}
    if any(a.acknowledged_at is None for a in alerts):
        how = {"path": path(person), "action": "Acknowledge",
               "after": (ek.also("/alerts", "Open the alerts"),)}
    return _compose(
        team, Kind.START, person, f"You are on call now: {team.name}",
        f"Your shift for {team.name} began. {_count(alerts)}",
        _facts(team, turn, _clock(team, person), names), _table(alerts), **how)


def _over(team, turn, following, names, alerts, person):
    clock = _clock(team, person)
    if following is None:
        then = "Nobody is planned after you."
    elif following.contact is None:
        then = "Nobody is on call after you."
    elif following.start > turn.end:
        then = f"{names[following.contact]} is on call from {clock.at(following.start)}."
    else:
        then = f"{names[following.contact]} is on call now."
    return _compose(
        team, Kind.END, person, f"Your on-call shift is over: {team.name}",
        f"You are no longer on call for {team.name}. {then}",
        _facts(team, turn, clock, names, ("Alerts you got", turn.alerts)), _table(alerts),
        path="/on-call", action="Open On-call")



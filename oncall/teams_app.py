"""On-call in Microsoft Teams: who is mentioned in a message, and a message when
the shift changes.

It goes through the webhook that the channel has already, so there is no Teams
app. A mention needs the address somebody signs in to Microsoft with: the one
they filled in (``teams_address`` in :mod:`auth_api.user_prefs`), or else their
email address.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from django.utils import timezone

from api.models import Contact

from .engine import OFF, current
from .models import OnCallShiftPost, OnCallTeam
from .planning import gone, plans, segments, with_plan
from .shifts import LATE, WEEK, turns

log = logging.getLogger("oncall.teams")

#: Alerts an Acknowledge button names in its address.
MOST = 40


@dataclass(frozen=True)
class Mention:
    name: str
    address: str
    teams: str


def _address(contact) -> str:
    from auth_api import user_prefs

    own = user_prefs.get(contact.user, "teams_address") if contact.user_id else ""
    return str(own or contact.email or "").strip()


def _plain(name: str) -> str:
    """A name can't end the tag it stands in, nor be a link of its own."""
    return " ".join(name.translate(str.maketrans("<>[]", "  ()")).split())


def mentions(channel, now=None) -> list[Mention]:
    """Whom to mention in this channel: who is on call for its teams, or the
    fallback contact. Nobody while a team lets its alerts wait."""
    teams = list(with_plan(channel.oncall_teams.all())) if channel.kind == "teams" else []
    if not teams:
        return []
    now = now or timezone.now()
    ready = plans(teams, now)
    reached: dict = {}
    for team in teams:
        seg = current(ready[team.pk], now)[0]
        if seg.source == OFF and team.off_hours_alerts == OnCallTeam.OffHours.WAIT:
            continue
        reached.setdefault(seg.contact or team.fallback_id, []).append(_plain(team.name))
    return _said(reached)


def _said(reached: dict) -> list[Mention]:
    lost = gone(reached)
    rows = Contact.objects.in_bulk([pk for pk in reached if pk not in lost])
    # Teams finds who is meant by the name; a tenant has no two of the same.
    return [Mention(_plain(rows[pk].name), _address(rows[pk]), " and ".join(teams))
            for pk, teams in reached.items() if pk in rows]


def acknowledge_url(alerts, event: str) -> str | None:
    """Where the Acknowledge button goes: the alerts page, which asks to sign
    in and to confirm. Not a personal link, as the whole channel can press it."""
    from core.public_url import link

    ids = [str(a.pk) for a in alerts if getattr(a, "pk", None)]
    if event == "resolved" or not ids or len(ids) > MOST:
        return None
    return link(f"/alerts?ack_ids={','.join(ids)}") or None


# ── when the shift changes ──────────────────────────────────────────────────


def post_shift_changes(now=None) -> int:
    """Tell each channel that asked for it who came on call. Returns how many
    messages went out."""
    from core.tenant_lock import leave_out
    from monitoring.models import NotificationChannel

    now = now or timezone.now()
    channels = list(leave_out(NotificationChannel.objects.filter(
        enabled=True, kind="teams", oncall_shift_changes=True, oncall_teams__isnull=False,
    )).select_related("tenant").distinct())
    if not channels:
        return 0
    OnCallShiftPost.objects.filter(shift_at__lt=now - 2 * WEEK).delete()
    teams = {t.pk: t for t in with_plan(OnCallTeam.objects.filter(
        notification_channels__in=channels).distinct())}
    ready = segments(teams.values(), now - WEEK, now + WEEK)
    n = 0
    for channel in channels:
        for pk in channel.oncall_teams.values_list("pk", flat=True):
            change = _change(turns(ready[pk]), now)
            try:
                n += bool(change and _post(channel, teams[pk], *change, now))
            except Exception:  # noqa: BLE001 - one channel must not break others
                log.exception("shift change to channel %s failed", channel.name)
    return n


def _change(rows, now):
    """``(the shift that just began, the one before it)``."""
    for before, turn in zip([None, *rows], rows, strict=False):
        if turn.start <= now < turn.end and now - LATE < turn.start:
            return turn, before
    return None


def _post(channel, team, turn, before, now) -> bool:
    from auth_api.user_prefs import Clock
    from monitoring.notify import post_teams

    row, new = OnCallShiftPost.objects.get_or_create(
        channel=channel, team=team, shift_at=turn.start)
    if not new:
        return False
    called = _plain(team.name)
    if turn.contact is None:
        said = _said({team.fallback_id: [called]})
        text = f"Nobody is on call for {called} now. Contact " + (
            said[0].name if said else _plain(team.fallback.name)) + "."
        said = []
    else:
        said = _said({turn.contact: [called]})
        until = ("" if turn.end >= now + WEEK else
                 f" until {Clock(None, channel.tenant).at(turn.end)}")
        text = f"The on-call shift of {called} changed{until and f'. It lasts{until}'}."
    was = before and before.contact and Contact.objects.filter(pk=before.contact).values_list(
        "name", flat=True).first()
    if was:
        text += f" Before this it was {_plain(was)}."
    try:
        post_teams(channel, text, said, path="/on-call", action="Open On-call")
    except Exception:
        row.delete()  # tried again the next minute
        raise
    return True

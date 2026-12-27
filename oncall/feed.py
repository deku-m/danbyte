"""A team's shifts as a calendar to subscribe to, from Outlook, Google, Apple
or a phone.

A calendar app can't sign in, so the address holds a key. It is of one user for
one team (:class:`OnCallFeed`), shows only what that user may see, and is kept
as a hash: who lost the address makes a new one, which ends the old.
"""
from __future__ import annotations

import secrets
from datetime import timedelta

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from api.models import Contact
from auth_api import rbac
from auth_api.models import hash_api_key
from auth_api.people_scope import ANOTHER, for_viewer
from auth_api.permissions import user_can_access_tenant
from core.tenant_lock import locked_ids
from planning.ical import escape, fold, stamp

from .engine import AWAY, OFF
from .models import OnCallFeed, OnCallTeam
from .planning import segments, with_plan

BACK, AHEAD = timedelta(days=30), timedelta(days=180)


def path(key: str, mine: bool = False) -> str:
    return f"/api/oncall/calendar.ics?key={key}" + ("&mine=1" if mine else "")


def make(team, user) -> str:
    """A new key for this user and team; the last one stops working."""
    key = secrets.token_urlsafe(32)
    OnCallFeed.objects.update_or_create(
        team=team, user=user,
        defaults={"key_hash": hash_api_key(key), "created_at": timezone.now()})
    return key


def _feed(key: str) -> OnCallFeed | None:
    feed = key and OnCallFeed.objects.select_related("user", "team__tenant").filter(
        key_hash=hash_api_key(key)).first()
    if not feed:
        return None
    user, tenant = feed.user, feed.team.tenant
    if not user.is_active or tenant.pk in (locked_ids() or ()) or (
            not user_can_access_tenant(user, tenant)):
        return None
    seen = rbac.restrict_queryset(
        OnCallTeam.objects.filter(pk=feed.team_id), user, tenant, "oncallteam", "view")
    return feed if rbac.has_action(user, tenant, "oncallteam", "view") and seen.exists() else None


@require_GET
def calendar_ics(request):
    """``?key=<key>[&mine=1]``: the shifts of the team, or only those of the
    user the key is of."""
    feed = _feed(request.GET.get("key", ""))
    if feed is None:
        return JsonResponse({"detail": "This calendar link is not valid any more."}, status=404)
    now = timezone.now()
    team = with_plan(OnCallTeam.objects.filter(pk=feed.team_id)).get()
    rows = [(s, turn) for s, turn in segments([team], now - BACK, now + AHEAD)[team.pk]
            if s.source != OFF]
    mine = request.GET.get("mine") == "1"
    if mine:
        me = Contact.objects.filter(tenant=team.tenant_id, user=feed.user).values_list(
            "pk", flat=True).first()
        rows = [(s, turn) for s, turn in rows if me and s.contact == me]
    seen = for_viewer(feed.user, feed.team.tenant)
    names = {c.pk: ANOTHER if seen.hides(c) else c.name for c in Contact.objects.filter(
        pk__in={pk for s, _ in rows for pk in (s.contact, s.instead) if pk})}

    def name(pk, stored: str) -> str:
        return names.get(pk) or seen.stored(stored)

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Danbyte//On-call//EN",
        f"X-WR-CALNAME:{escape(f'On-call: {team.name}')}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H",
    ]
    for seg, turn in rows:
        who = name(seg.contact, turn.contact_name if turn else "")
        instead = name(seg.instead, turn.instead_name if turn else "")
        called = f"{team.name} ({seg.rotation})" if seg.rotation else team.name
        said = f"On call: {called}" if mine else (
            f"{who} is on call: {called}" if who else f"Nobody is on call: {called}")
        lines += [
            "BEGIN:VEVENT",
            f"UID:oncall-{team.pk}-{int(seg.start.timestamp())}@danbyte",
            f"DTSTAMP:{stamp(now.isoformat())}",
            f"DTSTART:{stamp(seg.start.isoformat())}",
            f"DTEND:{stamp(seg.end.isoformat())}",
            f"SUMMARY:{escape(said)}",
        ]
        if instead:
            lines.append("DESCRIPTION:" + escape(
                f"{instead} is away" if seg.reason == AWAY else f"Instead of {instead}"))
        # Being reachable doesn't make somebody busy.
        lines += ["TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    body = "\r\n".join(fold(line) for line in lines) + "\r\n"
    answer = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    answer["Cache-Control"] = "private, no-store"
    return answer

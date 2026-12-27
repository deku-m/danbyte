"""What was done about one alert: who was mailed, when and why, and who
acknowledged it."""
from __future__ import annotations

from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from auth_api import rbac
from auth_api.people_scope import ANOTHER as ANOTHER_USER
from auth_api.people_scope import current as people_now

from .models import OnCallNotice, OnCallTeam

EVENTS = serializers.ListField(child=inline_serializer("AlertHistoryEvent", {
    "at": serializers.DateTimeField(),
    "what": serializers.ChoiceField(
        ["opened", "emailed", "waiting", "acknowledged", "resolved"]),
    "about": serializers.ChoiceField(
        ["", "firing", "reminder", "escalated", "resolved", "shift"]),
    "person": serializers.CharField(),
    "reasons": inline_serializer("AlertHistoryReason", {
        "team": serializers.CharField(),
        "reason": serializers.ChoiceField(["", *OnCallNotice.Reason.values])}, many=True),
    "addresses": serializers.IntegerField(),
    "channel": serializers.CharField(),
    "note": serializers.CharField(),
}))


def history(alert, user) -> list[dict]:
    """The events of ``alert``, oldest first. A team the reader may not see,
    and who was mailed for it, are left without a name."""
    tenant = alert.tenant
    seen = set(rbac.restrict_queryset(
        OnCallTeam.objects.filter(tenant=tenant), user, tenant, "oncallteam", "view",
    ).values_list("pk", flat=True)) if rbac.has_action(user, tenant, "oncallteam", "view") else set()
    channels = rbac.has_action(user, tenant, "notificationchannel", "view")

    def event(at, what, **more):
        return {"at": at, "what": what, "about": "", "person": "", "reasons": [],
                "addresses": 0, "channel": "", "note": "", **more}

    out = [event(alert.opened_at, "opened")]
    # What went to one person in one mail is one event, whatever the teams.
    mails: dict = {}
    for n in alert.oncall_notices.select_related("team", "channel", "contact").order_by(
            "at", "pk"):
        row = mails.get((n.mail, n.channel_id)) if n.mail else None
        if row is None:
            row = event(n.at, "waiting" if n.waiting else "emailed", about=n.event,
                        addresses=n.listed, channel=n.channel.name if channels else "")
            out.append(row)
            if n.mail:
                mails[(n.mail, n.channel_id)] = row
        if n.team_id in seen:
            row["reasons"].append({"team": n.team.name, "reason": n.reason})
            if n.contact is not None:
                row["person"] = (ANOTHER_USER if people_now().hides(n.contact)
                                 else n.contact.name)
    if alert.acknowledged_at:
        out.append(event(alert.acknowledged_at, "acknowledged",
                         person=people_now().name(alert.acknowledged_by) or "",
                         note=alert.ack_note))
    if alert.resolved_at:
        out.append(event(alert.resolved_at, "resolved"))
    return sorted(out, key=lambda e: e["at"])

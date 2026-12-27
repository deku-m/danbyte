"""Acknowledge from the mail, without signing in.

Each mail to somebody on call has a link of its own. It holds a signed id of
that mail, which says who got it and about which alerts. The token stands after
the ``#`` and is sent in the body of a POST, so it is in no log and no referrer.
Opening the link changes nothing, as mail scanners open links by themselves: it
takes a press on the button.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from django.core import signing
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import OnCallNotice
from .planning import shut_out

SALT = "oncall.acknowledge"
MAX_AGE = timedelta(days=30)
#: Alerts a page names; the rest is counted.
SHOWN = 50


def path(person) -> str:
    return f"/acknowledge#{signing.dumps(person.mail.hex, salt=SALT)}"


def _notices(token) -> list:
    """What was in the mail, or nothing when the link is no longer good."""
    from core.tenant_lock import leave_out

    try:
        mail = uuid.UUID(signing.loads(str(token or ""), salt=SALT, max_age=MAX_AGE))
    except (signing.BadSignature, ValueError, TypeError):
        return []
    rows = list(leave_out(OnCallNotice.objects.filter(mail=mail), "team__tenant").select_related(
        "contact__user", "alert__target_ip__assigned_device", "alert__template",
        "alert__watched_endpoint").order_by("alert__opened_at"))
    # A mailbox may outlive the account, or its access to the tenant.
    if not rows or rows[0].contact is None or shut_out([rows[0].contact_id]):
        return []
    return rows


@extend_schema(
    request=inline_serializer("OnCallAcknowledge", {
        "token": serializers.CharField(), "confirm": serializers.BooleanField(default=False)}),
    responses=inline_serializer("OnCallAcknowledged", {
        "count": serializers.IntegerField(),
        "open": serializers.IntegerField(),
        "alerts": inline_serializer("OnCallAcknowledgedAlert", {
            "target": serializers.CharField(),
            "device": serializers.CharField(),
            "text": serializers.CharField(),
            "severity": serializers.CharField(),
            "state": serializers.ChoiceField(["open", "acknowledged", "resolved"]),
        }, many=True),
    }),
)
@api_view(["POST"])
@permission_classes([AllowAny])
def acknowledge_view(request):
    """The alerts of the mail that ``token`` came in. With ``confirm`` those
    that are still open are acknowledged, by the person who got the mail."""
    from monitoring.alerts import set_acknowledged

    rows = _notices(request.data.get("token"))
    if not rows:
        return Response({"detail": "This link is not valid any more."}, status=404)
    alerts = list({r.alert_id: r.alert for r in rows}.values())
    if request.data.get("confirm") is True:
        contact = rows[0].contact
        note = "With the link in the mail"
        if contact.user_id is None:
            note = f"By {contact.name}, with the link in the mail"
        for alert in alerts:
            if _state(alert) == "open":
                set_acknowledged(alert, True, actor=contact.user, note=note)
    return Response({
        "count": len(alerts),
        "open": sum(_state(a) == "open" for a in alerts),
        "alerts": [_said(a) for a in alerts[:SHOWN]],
    })


def _state(alert) -> str:
    if alert.status != "firing":
        return "resolved"
    return "acknowledged" if alert.acknowledged_at else "open"


def _said(alert) -> dict:
    from monitoring.notify import alert_words

    device = getattr(alert.target_ip, "assigned_device", None)
    return {"target": alert.where, "device": getattr(device, "name", ""),
            "text": alert_words(alert), "severity": alert.severity, "state": _state(alert)}

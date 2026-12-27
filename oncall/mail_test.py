"""A test mail to one person of a team, to see that alerts can reach them.

It refuses for the same reasons that an alert would not be mailed, and says
which one it is.
"""
from __future__ import annotations

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from api.models import Contact

from .models import OnCallTeam
from .planning import gone, shut_out

#: Seconds between two tests to the same person.
AGAIN = 30


class Refused(Exception):
    """Why no mail was sent, in words for whoever asked."""


def people(team: OnCallTeam):
    """Everybody that an alert of the team can go to."""
    return Contact.objects.filter(tenant=team.tenant_id).filter(
        Q(oncall_memberships__rotation__team=team)
        | Q(pk__in=[c for c in (team.fallback_id, team.second_id) if c])
        | Q(pk__in=team.shifts.filter(ends_at__gt=timezone.now()).values("contact"))
    ).select_related("user__profile").distinct().order_by("name")


def test_mail(team, sender: str):
    from core import email as ek

    return ek.compose(
        f"Test: on-call for {team.name}",
        "Nothing is wrong. Alerts reach you at this address when you are on call.",
        ek.facts([("Team", team.name), ("Sent by", sender)]),
        path="/on-call", action="Open On-call", kicker="Test",
        why=f"You get this because {sender} tested the on-call emails of {team.name}.")


def send(team, contact, sender: str) -> None:
    """Raises :class:`Refused`, or what went wrong at the mail server."""
    from core import email as ek
    from core.effective_settings import effective_email

    if team.pagerduty_schedule:
        raise Refused("PagerDuty alerts this team. Danbyte sends it no emails.")
    if not effective_email(team.tenant_id).email_enabled:
        raise Refused("Email delivery is off. Turn it on under Settings, Email & Delivery.")
    if gone([contact.pk]):
        raise Refused(f"The account of {contact.name} is no longer active, so alerts skip them.")
    if shut_out([contact.pk]):
        raise Refused(f"{contact.name} has no access to this tenant any more, so alerts skip them.")
    address = contact.email.strip()
    if not address:
        raise Refused(f"{contact.name} has no email address.")
    key = f"oncall:test-mail:{team.pk}:{contact.pk}"
    if not cache.add(key, 1, AGAIN):
        raise Refused(f"{contact.name} was sent a test just now. Wait {AGAIN} seconds.")
    try:
        ek.send_mail(test_mail(team, sender), [address], tenant=team.tenant_id,
                     reader=contact.user, fail_silently=False)
    except Exception:
        cache.delete(key)
        raise

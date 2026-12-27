"""Whom a mail channel reaches through its on-call teams.

:func:`people` says who gets a message now. :func:`monitoring.notify.mail_channel`
sends it and keeps what was sent (:class:`OnCallNotice`), so that the end of an
alert also reaches somebody whose turn is over.

A team that is on call at certain hours only can let its alerts wait
(``OnCallTeam.off_hours_alerts``). :func:`send_waiting` sends those that still
fire once the hours begin.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from api.models import Contact

from .engine import OFF, current
from .models import OnCallNotice, OnCallTeam
from .planning import plans, shut_out, with_plan

log = logging.getLogger("oncall.alerting")

Reason = OnCallNotice.Reason

_WHY = {
    Reason.ON: "you are on call for {}",
    Reason.NEXT: "you are the next on call for {}",
    Reason.NOBODY: "nobody is on call for {} and you are its fallback",
    Reason.OFF: "it is outside the on-call hours of {} and you are its fallback",
    Reason.NO_EMAIL: "the person on call for {} can't be mailed and you are its fallback",
    Reason.TOLD: "you got the alert when you were on call for {}",
}


@dataclass
class Person:
    """One address, and for which teams it gets the message."""

    address: str
    contact: object
    #: ``[(team, reason)]``
    teams: list = field(default_factory=list)

    @property
    def why(self) -> str:
        said = " and ".join(_WHY[reason].format(team.name) for team, reason in self.teams)
        return f"You get this because {said}."


def people(channel, alerts=(), event: str = "", now=None) -> tuple[list[Person], list]:
    """``(people, waiting)``: who gets a message about ``alerts`` now, and the
    teams for which those alerts wait until their hours begin.

    A message about no alert, such as a failed backup, never waits: outside
    the hours it goes to whoever is on call next."""
    teams = list(with_plan(channel.oncall_teams.all())) if channel.kind == "email" else []
    if not teams:
        return [], []
    now = now or timezone.now()
    ids = [a.pk for a in alerts]
    earlier = list(OnCallNotice.objects.filter(channel=channel, alert__in=ids)
                   .select_related("contact")) if ids else []
    ready = plans(teams, now)
    found = {t.pk: current(ready[t.pk], now)[:2] for t in teams}
    contacts = Contact.objects.in_bulk(
        {s.contact for pair in found.values() for s in pair if s and s.contact})
    lost = shut_out({*contacts, *(t.fallback_id for t in teams)}
                    | {n.contact_id for n in earlier if n.contact_id})

    out: dict[str, Person] = {}

    def add(contact, team, reason) -> bool:
        address = (contact.email or "").strip()
        if not address or contact.pk in lost:
            return False
        person = out.setdefault(address.lower(), Person(address, contact))
        if all(t.pk != team.pk for t, _ in person.teams):
            person.teams.append((team, reason))
        return True

    waiting = []
    for team in teams:
        seg, nxt = found[team.pk]
        who, reason = seg.contact, Reason.ON
        told = [n for n in earlier if n.team_id == team.pk and not n.waiting]
        if event == "resolved":
            for n in told:
                if n.contact is not None:
                    add(n.contact, team, Reason.ON if n.contact_id == who else Reason.TOLD)
            if not told and any(n.team_id == team.pk for n in earlier):
                continue  # it waited, so nobody knows of it
        if seg.source == OFF and team.off_hours_alerts == OnCallTeam.OffHours.WAIT:
            if alerts:
                if event != "resolved":
                    waiting.append(team)
                continue
            who, reason = (nxt.contact if nxt else None), Reason.NEXT
        if who is not None and add(contacts[who], team, reason):
            continue
        reason = (Reason.NO_EMAIL if who is not None else
                  Reason.OFF if seg.source == OFF else Reason.NOBODY)
        if not add(team.fallback, team, reason):
            log.warning("nobody of on-call team %s can be mailed for channel %s",
                        team.name, channel.name)
    return list(out.values()), waiting


def channels_of(user, tenant):
    """``(channel, team)`` for each channel that mails this user when it is
    their turn, or when it is nobody's."""
    from monitoring.models import NotificationChannel

    contact = Contact.objects.filter(tenant=tenant, user=user).first()
    if contact is None:
        return
    teams = {t.pk: t for t in OnCallTeam.objects.filter(tenant=tenant).filter(
        Q(fallback=contact) | Q(rotation__members__contact=contact)
        | Q(shifts__contact=contact, shifts__ends_at__gt=timezone.now())
    ).distinct()}
    for channel in NotificationChannel.objects.filter(
        tenant=tenant, kind="email", enabled=True, oncall_teams__in=teams,
    ).select_related("match_prefix", "match_ip", "match_device").prefetch_related(
        "oncall_teams").distinct():
        yield channel, next(t for t in channel.oncall_teams.all() if t.pk in teams)


def sent(channel, person: Person, alerts, event: str) -> None:
    """Keep that this person got the alerts."""
    now = timezone.now()
    OnCallNotice.objects.bulk_create([
        OnCallNotice(alert=a, channel=channel, team=team, contact=person.contact,
                     address=person.address, event=event, reason=reason, at=now)
        for a in alerts for team, reason in person.teams
    ])


def wait(channel, teams, alerts) -> None:
    """Keep the alerts for when the hours of these teams begin."""
    now = timezone.now()
    OnCallNotice.objects.bulk_create([
        OnCallNotice(alert=a, channel=channel, team=t, waiting=True, at=now)
        for a in alerts for t in teams
    ], ignore_conflicts=True)


def send_waiting(now=None) -> int:
    """Send the alerts that waited for a team whose hours have begun. What was
    resolved or acknowledged meanwhile is dropped. A mail that fails is tried
    again the next minute. Returns how many mails went out."""
    from core.tenant_lock import leave_out
    from monitoring.models import NotificationChannel

    now = now or timezone.now()
    over = ~Q(alert__status="firing") | Q(alert__acknowledged_at__isnull=False)
    OnCallNotice.objects.filter(over, waiting=True).delete()
    n = 0
    for channel in leave_out(NotificationChannel.objects.filter(
        enabled=True, oncall_notices__waiting=True,
    )).select_related("tenant").distinct():
        try:
            n += _send_waiting(channel, now)
        except Exception:  # noqa: BLE001 - one channel must not break others
            log.exception("waiting alerts of channel %s failed", channel.name)
    return n


def _send_waiting(channel, now) -> int:
    from core import email as ek
    from core.effective_settings import effective_email
    from monitoring.notify import (
        active_silence,
        alert_about,
        alert_group_about,
        channel_mail,
    )

    if not effective_email(channel.tenant_id).email_enabled:
        return 0
    n = 0
    with transaction.atomic():
        # Another worker that is at it holds these rows.
        rows = list(OnCallNotice.objects.filter(channel=channel, waiting=True)
                    .select_related("alert__target_ip", "alert__template",
                                    "alert__watched_endpoint")
                    .select_for_update(of=("self",), skip_locked=True).order_by("alert__opened_at"))
        teams = set(channel.oncall_teams.values_list("pk", flat=True))
        by_team: dict = {}
        for row in rows:
            if row.team_id not in teams:
                row.delete()
            elif not row.alert.flapping and active_silence(row.alert, now) is None:
                by_team.setdefault(row.team_id, []).append(row)
        if not by_team:
            return 0
        # Asked as if for one of them, so that a team still outside its hours
        # says that it waits.
        reached, _still = people(channel, [rows[0].alert], "firing", now)
        for person in reached:
            for team, reason in person.teams:
                held = by_team.get(team.pk)
                if not held:
                    continue
                alerts = [r.alert for r in held]
                about = (alert_about(alerts[0], "firing", alerts[0].where) if len(alerts) == 1
                         else alert_group_about(alerts, "firing"))
                one = Person(person.address, person.contact, [(team, reason)])
                mail = channel_mail(channel, about, why=(
                    f"{one.why} It waited until the on-call hours began."))
                if ek.send_mail(mail, [person.address], tenant=channel.tenant_id):
                    OnCallNotice.objects.filter(pk__in=[r.pk for r in held]).delete()
                    sent(channel, one, alerts, "firing")
                    n += 1
    return n

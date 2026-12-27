"""Write down the past before anything that decides it changes.

On the models' own signals, so the API, the admin and a deactivated account
(``api.contact_people`` saves the contact it leaves behind) all pass here.
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Q
from django.db.models.signals import pre_delete, pre_save
from django.dispatch import receiver
from django.utils import timezone

from api.models import Contact
from core.tenant_delete import going
from monitoring.models import HolidayCalendar

from .models import OnCallAbsence, OnCallMember, OnCallRotation, OnCallShift, OnCallTeam
from .planning import record


def _record(qs) -> None:
    with transaction.atomic():
        record(list(qs.only("pk")))


def _skip(raw=False, origin=None, **kwargs) -> bool:
    """A loaded fixture, or a team that goes with its past: turns written now
    would be left without a team, as Django has gathered what it deletes."""
    if raw or going():
        return True
    return origin is not None and (getattr(origin, "model", None) or type(origin)) not in (
        OnCallRotation, OnCallMember, OnCallShift, OnCallAbsence, Contact,
        HolidayCalendar)


@receiver(pre_save, sender=OnCallTeam, dispatch_uid="oncall:team")
def _team(sender, instance, **kwargs):
    if _skip(**kwargs):
        return
    if instance._state.adding:
        instance.recorded_until = instance.recorded_until or timezone.now()
        return
    _record(OnCallTeam.objects.filter(pk=instance.pk))
    # The instance may be older than what was just written.
    instance.recorded_until = (
        OnCallTeam.objects.filter(pk=instance.pk).values_list("recorded_until", flat=True).first()
        or instance.recorded_until
    )


@receiver([pre_save, pre_delete], sender=OnCallRotation, dispatch_uid="oncall:rotation")
@receiver([pre_save, pre_delete], sender=OnCallShift, dispatch_uid="oncall:shift")
def _of_team(sender, instance, **kwargs):
    if not _skip(**kwargs):
        _record(OnCallTeam.objects.filter(pk=instance.team_id))


@receiver([pre_save, pre_delete], sender=OnCallMember, dispatch_uid="oncall:member")
def _member(sender, instance, **kwargs):
    if not _skip(**kwargs):
        _record(OnCallTeam.objects.filter(rotations=instance.rotation_id))


@receiver([pre_save, pre_delete], sender=OnCallAbsence, dispatch_uid="oncall:absence")
def _absence(sender, instance, **kwargs):
    if not _skip(**kwargs):
        _record(OnCallTeam.objects.filter(tenant=instance.tenant_id))


@receiver([pre_save, pre_delete], sender=HolidayCalendar, dispatch_uid="oncall:holidays")
def _holidays(sender, instance, **kwargs):
    if not instance._state.adding and not _skip(**kwargs):
        _record(OnCallTeam.objects.filter(holiday_calendar=instance.pk))


@receiver([pre_save, pre_delete], sender=Contact, dispatch_uid="oncall:contact")
def _contact(sender, instance, update_fields=None, **kwargs):
    """Only what changes whether somebody can be on call: the account."""
    if instance._state.adding or _skip(**kwargs):
        return
    deleting = kwargs.get("signal") is pre_delete
    if not deleting:
        if update_fields is not None and not {"user", "account_was"} & set(update_fields):
            return
        was = Contact.objects.filter(pk=instance.pk).values_list("user_id", "account_was").first()
        if was == (instance.user_id, instance.account_was):
            return
    _record(OnCallTeam.objects.filter(tenant=instance.tenant_id).filter(
        Q(rotations__members__contact=instance.pk) | Q(shifts__contact=instance.pk)
        | Q(pagerduty_shifts__contact=instance.pk)
        | Q(tenant__oncall_absences__contact=instance.pk)
        | Q(tenant__oncall_absences__cover=instance.pk)
    ).distinct())

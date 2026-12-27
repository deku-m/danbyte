"""On-call teams, their rotations, shifts and time away (#245).

Everybody on call is an ``api.Contact``: an account of Danbyte (the contact
linked to it) or somebody without one, such as a supplier's service desk.

Who is on call is never stored for the future. :mod:`oncall.engine` works it
out from a team's rotation, the shifts planned by hand and the time away. What
is past is stored (:class:`OnCallTurn`), written just before anything changes
(:mod:`oncall.signals`), so that a new rotation doesn't rewrite who was on call
last month.
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from api.models import Contact
from core.models import Tenant, TimestampedModel

HEX_COLOR = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Use a color like #2563eb.")


class OnCallTeam(TimestampedModel):
    """A group that shares one phone: one person of it is on call at a time."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="oncall_teams")
    name = models.CharField(max_length=64)
    description = models.CharField(max_length=255, blank=True, default="")
    color = models.CharField(max_length=7, default="#2563eb", validators=[HEX_COLOR])
    time_zone = models.CharField(
        max_length=63, help_text="IANA zone of the handover and the on-call hours."
    )
    fallback = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="oncall_fallback_of",
        help_text="Whom to contact when nobody is on call.",
    )
    # On call only at these hours; no days is day and night. An end at or
    # before the start is on the next day.
    hours_days = models.JSONField(
        default=list, blank=True, help_text="Weekdays with on-call hours, 0 (Mon) to 6 (Sun), and 7 for holidays."
    )
    hours_from = models.TimeField(null=True, blank=True)
    hours_to = models.TimeField(null=True, blank=True)
    # A day in it is a holiday for the hours, not the weekday it falls on.
    holiday_calendar = models.ForeignKey(
        "monitoring.HolidayCalendar", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="oncall_teams", help_text="The public holidays of the team.",
    )

    class OffHours(models.TextChoices):
        FALLBACK = "fallback", "Send them to the fallback"
        WAIT = "wait", "Wait until the hours begin"

    off_hours_alerts = models.CharField(
        max_length=8, choices=OffHours.choices, default=OffHours.FALLBACK,
        help_text="What happens with an alert outside the on-call hours.",
    )
    # When nobody acknowledges an alert, it goes to the next one every so many
    # minutes: who is on call, then ``second``, then the fallback.
    pass_on_minutes = models.PositiveSmallIntegerField(
        default=15, validators=[MaxValueValidator(1440)],
        help_text="Minutes until an alert nobody acknowledged goes to the next person. 0 is never.",
    )
    second = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        help_text="Who gets it then; empty is the next person of the rotation.",
    )
    # A schedule that is kept in PagerDuty (:mod:`oncall.pagerduty`): the
    # rotation, the shifts and the hours above don't count then.
    pagerduty_channel = models.ForeignKey(
        "monitoring.NotificationChannel", on_delete=models.RESTRICT, null=True, blank=True,
        related_name="pagerduty_teams",
        help_text="The PagerDuty channel whose API key reads the schedule.",
    )
    pagerduty_schedule = models.CharField(
        max_length=64, blank=True, default="",
        help_text="ID of a schedule in PagerDuty; empty when Danbyte keeps the schedule.",
    )
    pagerduty_schedule_name = models.CharField(
        max_length=255, blank=True, default="", editable=False)
    pagerduty_synced_at = models.DateTimeField(null=True, editable=False)
    pagerduty_error = models.CharField(max_length=255, blank=True, default="", editable=False)
    # Up to when the past is in ``turns``.
    recorded_until = models.DateTimeField(editable=False)

    class Meta:
        ordering = ["name"]
        verbose_name = "on-call team"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_oncallteam_tenant_name"),
        ]

    def __str__(self) -> str:
        return self.name


class OnCallRotation(TimestampedModel):
    """People of a team who take turns, in order. A team can have several, each
    at its own hours: the first by ``position`` that is on at a time counts."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="rotations")
    position = models.PositiveSmallIntegerField(default=0)
    name = models.CharField(
        max_length=32, blank=True, default="", help_text="Such as Day. Empty when it is the only one.")
    turn_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(365)]
    )
    starts_on = models.DateField(help_text="The day the first person's first turn starts.")
    handover_at = models.TimeField(help_text="Local time in the team's time zone.")
    # As those of the team, and within them; no days is always.
    hours_days = models.JSONField(
        default=list, blank=True, help_text="Weekdays it is on, 0 (Mon) to 6 (Sun), and 7 for holidays.")
    hours_from = models.TimeField(null=True, blank=True)
    hours_to = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        verbose_name = "on-call rotation"
        constraints = [
            models.UniqueConstraint(
                fields=["team", "name"], name="uniq_oncallrotation_team_name"),
        ]

    def __str__(self) -> str:
        return f"Rotation of {self.team}"


class OnCallMember(models.Model):
    """One place in a rotation. A contact in a rotation can't be deleted: the
    turns of everybody after them would move."""

    rotation = models.ForeignKey(OnCallRotation, on_delete=models.CASCADE, related_name="members")
    contact = models.ForeignKey(
        Contact, on_delete=models.PROTECT, related_name="oncall_memberships"
    )
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["position"]
        verbose_name = "on-call rotation member"
        constraints = [
            models.UniqueConstraint(
                fields=["rotation", "position"], name="uniq_oncallmember_position"
            ),
            models.UniqueConstraint(
                fields=["rotation", "contact"], name="uniq_oncallmember_contact"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.position + 1}. {self.contact}"


class OnCallShift(TimestampedModel):
    """A shift planned by hand. A cover takes over from somebody."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="oncall_shifts")
    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="shifts")
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="oncall_shifts")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_cover = models.BooleanField(
        default=False, help_text="Goes before other shifts and the rotation."
    )
    rotation = models.ForeignKey(
        OnCallRotation, on_delete=models.CASCADE, null=True, blank=True, related_name="shifts",
        help_text="Only at the times of this rotation; empty is all the time.",
    )
    note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["starts_at"]
        verbose_name = "on-call shift"
        indexes = [models.Index(fields=["team", "ends_at"], name="oncall_shift_team_end")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="oncall_shift_ends_after_start",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.contact} for {self.team}"


class OnCallAbsence(TimestampedModel):
    """Time away of one person. Their turns, in every team, go to ``cover`` or
    to the next person of the rotation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="oncall_absences")
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="oncall_absences")
    cover = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        help_text="Who takes the turns; empty is the next person of the rotation.",
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        ordering = ["starts_at"]
        verbose_name = "on-call time away"
        verbose_name_plural = "on-call time away"
        indexes = [models.Index(fields=["tenant", "ends_at"], name="oncall_absence_tenant_end")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="oncall_absence_ends_after_start",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.contact} away"


class OnCallTurn(models.Model):
    """What was: one stretch of the past in which a team had the same person,
    or nobody. Off hours are not kept. The names stay when a contact goes."""

    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="turns")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    source = models.CharField(max_length=8)
    reason = models.CharField(max_length=8, blank=True, default="")
    rotation = models.CharField(max_length=32, blank=True, default="")
    contact = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    contact_name = models.CharField(max_length=128, blank=True, default="")
    instead = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    instead_name = models.CharField(max_length=128, blank=True, default="")

    class Meta:
        ordering = ["starts_at"]
        verbose_name = "past on-call turn"
        indexes = [models.Index(fields=["team", "ends_at"], name="oncall_turn_team_end")]

    def __str__(self) -> str:
        return f"{self.contact_name or 'Nobody'} for {self.team}"


class OnCallNotice(models.Model):
    """An alert that a channel mailed to somebody because of a team, or one
    that waits for the team's hours (``waiting``, without a person yet). Without
    a team it went to the addresses of the channel: ``listed`` says how many."""

    class Reason(models.TextChoices):
        ON = "on", "On call"
        NEXT = "next", "Next on call"
        NOBODY = "nobody", "Nobody on call"
        OFF = "off", "Outside the hours"
        NO_EMAIL = "no_email", "No email address"
        TOLD = "told", "Was told before"
        SECOND = "second", "Nobody acknowledged it"
        LAST = "last", "Nobody acknowledged it, fallback"
        START = "start", "Shift began"
        LISTED = "listed", "Address of the channel"

    alert = models.ForeignKey(
        "monitoring.Alert", on_delete=models.CASCADE, related_name="oncall_notices"
    )
    channel = models.ForeignKey(
        "monitoring.NotificationChannel", on_delete=models.CASCADE, related_name="oncall_notices"
    )
    team = models.ForeignKey(
        OnCallTeam, on_delete=models.CASCADE, related_name="notices", null=True, blank=True
    )
    contact = models.ForeignKey(
        Contact, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    address = models.EmailField(blank=True, default="")
    event = models.CharField(max_length=16, blank=True, default="")
    reason = models.CharField(max_length=8, choices=Reason.choices, blank=True, default="")
    waiting = models.BooleanField(default=False)
    listed = models.PositiveSmallIntegerField(default=0)
    #: The same for all that went in one mail: its link to acknowledge.
    mail = models.UUIDField(null=True, blank=True, db_index=True)
    at = models.DateTimeField()

    class Meta:
        ordering = ["at"]
        verbose_name = "on-call notice"
        indexes = [models.Index(fields=["channel", "alert"], name="oncall_notice_channel_alert")]
        constraints = [
            models.UniqueConstraint(
                fields=["alert", "channel", "team"], condition=models.Q(waiting=True),
                name="uniq_oncallnotice_waiting",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.alert_id} to {self.address or 'nobody yet'}"


class OnCallShiftMail(models.Model):
    """That somebody was mailed about a shift, so that it happens once."""

    class Kind(models.TextChoices):
        BEFORE = "before", "The day before"
        START = "start", "It began"
        END = "end", "It is over"

    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="shift_mails")
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    #: The beginning of the shift, or its end.
    shift_at = models.DateTimeField()

    class Meta:
        verbose_name = "on-call shift mail"
        constraints = [
            models.UniqueConstraint(
                fields=["team", "contact", "kind", "shift_at"], name="uniq_oncallshiftmail"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.shift_at} to {self.contact_id}"


class OnCallFeed(models.Model):
    """The calendar link of one user for one team. It opens that calendar and
    nothing else, so it is safer in an address than an API token."""

    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="feeds")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="oncall_feeds"
    )
    key_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "on-call calendar link"
        constraints = [
            models.UniqueConstraint(fields=["team", "user"], name="uniq_oncallfeed"),
        ]

    def __str__(self) -> str:
        return f"{self.team} for {self.user}"


class OnCallShiftPost(models.Model):
    """That a chat channel was told of a shift change, so that it happens once."""

    channel = models.ForeignKey(
        "monitoring.NotificationChannel", on_delete=models.CASCADE, related_name="+"
    )
    team = models.ForeignKey(OnCallTeam, on_delete=models.CASCADE, related_name="+")
    shift_at = models.DateTimeField()

    class Meta:
        verbose_name = "on-call shift message"
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "team", "shift_at"], name="uniq_oncallshiftpost"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.team} at {self.shift_at}"


class OnCallPagerDutyShift(models.Model):
    """A shift read from PagerDuty, for a team whose schedule is kept there."""

    team = models.ForeignKey(
        OnCallTeam, on_delete=models.CASCADE, related_name="pagerduty_shifts"
    )
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="+")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        ordering = ["pk"]
        verbose_name = "on-call shift of PagerDuty"
        indexes = [models.Index(fields=["team", "ends_at"], name="oncall_pdshift_team_end")]

    def __str__(self) -> str:
        return f"{self.contact} for {self.team}"

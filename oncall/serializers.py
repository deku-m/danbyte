"""Serializers of on-call teams, shifts and time away."""
from __future__ import annotations

import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers
from rest_framework.fields import empty

from api.models import Contact
from api.serializers import (
    ContactMiniSerializer,
    NumIdModelSerializer,
    TenantScopedPrimaryKeyRelatedField,
)
from audit.bulk import log_field_change
from core.timezones import resolve_timezone
from monitoring.models import HolidayCalendar, NotificationChannel

from .engine import schedule
from .models import OnCallAbsence, OnCallMember, OnCallRotation, OnCallShift, OnCallTeam
from .planning import gone, plans, with_plan

#: A form is open for a while before it is sent.
GRACE = timedelta(minutes=5)

#: How far ahead anything is planned. What a rotation does until then is worked
#: out turn by turn.
FURTHEST = timedelta(days=5 * 366)

GONE = "The account of this contact is no longer active."


def _still_there(contact):
    if contact is not None and gone([contact.pk]):
        raise serializers.ValidationError(GONE)
    return contact


def _days(value):
    return sorted(set(value))


def _check_hours(attrs, now) -> None:
    """Days need a time from and to; without days there are none."""
    if not now("hours_days"):
        attrs.update(hours_from=None, hours_to=None)
        return
    for name in ("hours_from", "hours_to"):
        if now(name) is None:
            raise serializers.ValidationError({name: "Needed with on-call days."})


class RotationSerializer(serializers.Serializer):
    """People who take turns, in order. The first rotation in the list that is on
    at a time counts."""

    id = serializers.UUIDField(
        required=False, help_text="Of one that the team has; without it a new one is made.")
    name = serializers.CharField(max_length=32, required=False, allow_blank=True, default="",
                                 help_text="Needed when there is more than one.")

    members = serializers.SerializerMethodField()
    member_ids = TenantScopedPrimaryKeyRelatedField(
        queryset=Contact.objects.all(), many=True, write_only=True, allow_empty=False,
        help_text="Contacts, in the order of their turns.",
    )
    turn_days = serializers.IntegerField(min_value=1, max_value=365, default=7)
    starts_on = serializers.DateField(help_text="The day the first turn starts.")
    handover_at = serializers.TimeField(help_text="In the team's time zone.")
    hours_days = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=7), required=False, default=list,
        help_text="Weekdays it is on, 0 (Mon) to 6 (Sun), and 7 for public holidays. Empty is "
                  "always.")
    hours_from = serializers.TimeField(required=False, allow_null=True, default=None)
    hours_to = serializers.TimeField(required=False, allow_null=True, default=None)

    @extend_schema_field(ContactMiniSerializer(many=True))
    def get_members(self, obj):
        rows = [m.contact for m in obj.members.all()]
        return [
            {**ContactMiniSerializer(c, context=self.context).data,
             "account_gone": c.user_id is None and c.account_was is not None}
            for c in rows
        ]

    def validate_member_ids(self, value):
        ids = [c.pk for c in value]
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Somebody is in the rotation twice.")
        # Who was in it already may stay: saving the name of a team must not
        # fail on an account that was deactivated since.
        team = getattr(self.root, "instance", None)
        kept = set()
        if isinstance(team, OnCallTeam):
            kept = set(OnCallMember.objects.filter(rotation__team=team).values_list(
                "contact_id", flat=True))
        lost = gone(set(ids) - kept)
        if lost:
            names = ", ".join(sorted(c.name for c in value if c.pk in lost))
            raise serializers.ValidationError(f"No longer an active account: {names}.")
        return value

    def validate_hours_days(self, value):
        return _days(value)

    def validate(self, attrs):
        # A rotation is always given as a whole, also when the team is not.
        for name, f in self.fields.items():
            if f.read_only or name in attrs:
                continue
            if f.required:
                raise serializers.ValidationError({name: "This field is required."})
            if f.default is not empty:
                # Not get_default(): that skips the field when the team is partial.
                attrs[name] = f.default() if callable(f.default) else f.default
        attrs["name"] = attrs["name"].strip()
        _check_hours(attrs, attrs.get)
        return attrs


def _zone(value):
    zone = resolve_timezone(value)
    if not zone:
        raise serializers.ValidationError("Not a known time zone.")
    return zone


class PreviewSerializer(serializers.Serializer):
    """A rotation in a form that is still open. Somebody picked who has no
    contact yet is ``null``: the contact is made when the team is saved."""

    time_zone = serializers.CharField(max_length=63)
    member_ids = serializers.ListField(
        child=serializers.UUIDField(allow_null=True), min_length=1, max_length=500)
    turn_days = serializers.IntegerField(min_value=1, max_value=365)
    starts_on = serializers.DateField()
    handover_at = serializers.TimeField()

    def validate_time_zone(self, value):
        return _zone(value)


_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "holidays")


def _summary(team) -> str:
    """The rotations as one text of the change log."""
    out = []
    for r in OnCallRotation.objects.filter(team=team):
        names = ", ".join(r.members.order_by("position").values_list("contact__name", flat=True))
        days = "1 day" if r.turn_days == 1 else f"{r.turn_days} days"
        text = f"{names}; {days} each from {r.starts_on} at {r.handover_at:%H:%M}"
        if r.hours_days:
            text += (f"; {', '.join(_WEEKDAYS[d] for d in r.hours_days)}"
                     f" {r.hours_from:%H:%M} to {r.hours_to:%H:%M}")
        out.append(f"{r.name}: {text}" if r.name else text)
    return " | ".join(out)


class OnCallTeamSerializer(NumIdModelSerializer):
    fallback = ContactMiniSerializer(read_only=True)
    fallback_id = TenantScopedPrimaryKeyRelatedField(
        source="fallback", queryset=Contact.objects.all(), write_only=True
    )
    second = ContactMiniSerializer(read_only=True, allow_null=True)
    second_id = TenantScopedPrimaryKeyRelatedField(
        source="second", queryset=Contact.objects.all(), write_only=True, required=False,
        allow_null=True,
    )
    rotations = RotationSerializer(many=True, required=False, max_length=10)
    hours_days = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=7), required=False,
        help_text="Weekdays with on-call hours, 0 (Mon) to 6 (Sun), and 7 for public "
                  "holidays. Empty is day and night.",
    )
    holiday_calendar = serializers.SerializerMethodField()
    holiday_calendar_id = TenantScopedPrimaryKeyRelatedField(
        source="holiday_calendar", queryset=HolidayCalendar.objects.all(), write_only=True,
        required=False, allow_null=True, help_text="Its days are holidays, not weekdays.")

    schedule_from = serializers.SerializerMethodField(
        help_text="Where the schedule is kept: danbyte or pagerduty.")
    pagerduty_channel = serializers.SerializerMethodField()
    pagerduty_channel_id = TenantScopedPrimaryKeyRelatedField(
        source="pagerduty_channel", queryset=NotificationChannel.objects.filter(kind="pagerduty"),
        write_only=True, required=False, allow_null=True,
        help_text="A PagerDuty channel with an API key.",
    )

    class Meta:
        model = OnCallTeam
        fields = [
            "id", "name", "description", "color", "time_zone", "fallback", "fallback_id",
            "rotations", "hours_days", "hours_from", "hours_to", "holiday_calendar",
            "holiday_calendar_id", "off_hours_alerts",
            "pass_on_minutes", "second", "second_id",
            "schedule_from", "pagerduty_channel", "pagerduty_channel_id", "pagerduty_schedule",
            "pagerduty_schedule_name", "pagerduty_synced_at", "pagerduty_error",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "pagerduty_schedule_name",
                            "pagerduty_synced_at", "pagerduty_error"]

    def get_schedule_from(self, obj) -> str:
        return "pagerduty" if obj.pagerduty_schedule else "danbyte"

    @extend_schema_field(inline_serializer("OnCallPagerDutyChannel", {
        "id": serializers.UUIDField(), "name": serializers.CharField()}, allow_null=True))
    def get_pagerduty_channel(self, obj):
        c = obj.pagerduty_channel
        return {"id": str(c.pk), "name": c.name} if c else None

    @extend_schema_field(inline_serializer("OnCallHolidayCalendar", {
        "id": serializers.UUIDField(), "name": serializers.CharField()}, allow_null=True))
    def get_holiday_calendar(self, obj):
        c = obj.holiday_calendar
        return {"id": str(c.pk), "name": c.name} if c else None

    def validate_time_zone(self, value):
        return _zone(value)

    def validate_fallback_id(self, value):
        if self.instance is not None and self.instance.fallback_id == value.pk:
            return value
        return _still_there(value)

    def validate_second_id(self, value):
        if value is not None and self.instance is not None and (
                self.instance.second_id == value.pk):
            return value
        return _still_there(value)

    def validate_pagerduty_schedule(self, value):
        # It becomes part of an address that is asked with the API key.
        if not re.fullmatch(r"[A-Za-z0-9_-]*", value):
            raise serializers.ValidationError("Not the ID of a schedule in PagerDuty.")
        return value

    def validate_rotations(self, value):
        names = [r["name"].strip().lower() for r in value]
        if len(value) > 1 and not all(names):
            raise serializers.ValidationError("Give each rotation a name.")
        if len(set(names)) != len(names):
            raise serializers.ValidationError("Two rotations have the same name.")
        ids = [r["id"] for r in value if r.get("id")]
        held = set() if self.instance is None else set(
            self.instance.rotations.values_list("pk", flat=True))
        if len(set(ids)) != len(ids) or set(ids) - held:
            raise serializers.ValidationError("Not a rotation of this team.")
        return value

    def validate_hours_days(self, value):
        return _days(value)

    def validate(self, attrs):
        attrs = super().validate(attrs)

        def now(name):
            return attrs.get(name, getattr(self.instance, name, None))

        self._check_pagerduty(attrs, now)
        fallback = attrs.get("fallback")
        if fallback is not None and not fallback.email and self.instance is not None and (
                self.instance.notification_channels.exists()):
            raise serializers.ValidationError({"fallback_id": (
                "Needs an email address: a channel mails its alerts to this team.")})
        _check_hours(attrs, now)
        return attrs

    def _check_pagerduty(self, attrs, now) -> None:
        if not now("pagerduty_schedule"):
            if now("pagerduty_channel") is not None:
                if attrs.get("pagerduty_channel") is not None:
                    raise serializers.ValidationError(
                        {"pagerduty_schedule": "Pick a schedule of PagerDuty."})
                attrs["pagerduty_channel"] = None
        else:
            channel = now("pagerduty_channel")
            if channel is None:
                raise serializers.ValidationError(
                    {"pagerduty_channel_id": "Pick the PagerDuty channel it is read through."})
            if not channel.secret_set("api_key"):
                raise serializers.ValidationError(
                    {"pagerduty_channel_id": "This channel has no API key."})
            mails = [] if self.instance is None else list(
                self.instance.notification_channels.filter(kind="email").order_by("name")
                .values_list("name", flat=True))
            if mails:
                raise serializers.ValidationError({"pagerduty_schedule": (
                    "PagerDuty alerts this team then. Take it off these email channels first: "
                    f"{', '.join(mails)}.")})
        was = self.instance
        if (now("pagerduty_channel"), now("pagerduty_schedule")) != (
                (was.pagerduty_channel, was.pagerduty_schedule) if was else (None, "")):
            attrs.update(pagerduty_schedule_name="", pagerduty_synced_at=None, pagerduty_error="")

    @transaction.atomic
    def create(self, validated_data):
        rotations = validated_data.pop("rotations", None)
        team = super().create(validated_data)
        if rotations:
            self._set_rotations(team, rotations)
        return team

    @transaction.atomic
    def update(self, instance, validated_data):
        rotations = validated_data.pop("rotations", None)
        was = instance.pagerduty_channel_id, instance.pagerduty_schedule
        team = super().update(instance, validated_data)
        if was != (team.pagerduty_channel_id, team.pagerduty_schedule):
            team.pagerduty_shifts.all().delete()
        if rotations is not None:
            self._set_rotations(team, rotations)
        return team

    def _set_rotations(self, team, data):
        """The rotations as they are given. One without an ``id`` is new."""
        before = _summary(team)
        held = {r.pk: r for r in OnCallRotation.objects.filter(team=team)}
        kept = {d["id"] for d in data if d.get("id")}
        for pk, row in held.items():
            if pk not in kept:
                row.delete()
        # Two that swap their names pass through one that nobody has.
        for pk in kept:
            OnCallRotation.objects.filter(pk=pk).update(name=f"~{pk.hex[:30]}")
        for n, d in enumerate(data):
            row = held.get(d.get("id")) or OnCallRotation(team=team)
            row.position = n
            for name in ("name", "turn_days", "starts_on", "handover_at", "hours_days",
                         "hours_from", "hours_to"):
                setattr(row, name, d[name])
            row.save()
            people = d["member_ids"]
            if list(row.members.values_list("contact_id", flat=True)) != [c.pk for c in people]:
                row.members.all().delete()
                OnCallMember.objects.bulk_create(
                    OnCallMember(rotation=row, contact=c, position=i)
                    for i, c in enumerate(people)
                )
        log_field_change(team, "rotations", before, _summary(team))
        # Read again by the answer: the cached ones are what they were.
        getattr(team, "_prefetched_objects_cache", {}).clear()


class OnCallTeamMiniSerializer(serializers.ModelSerializer):
    schedule_from = serializers.SerializerMethodField()
    rotations = serializers.SerializerMethodField()

    class Meta:
        model = OnCallTeam
        fields = ["id", "name", "color", "time_zone", "schedule_from", "rotations"]

    @extend_schema_field(inline_serializer("OnCallRotationMini", {
        "id": serializers.UUIDField(), "name": serializers.CharField()}, many=True))
    def get_rotations(self, obj):
        return [{"id": str(r.pk), "name": r.name} for r in obj.rotations.all()]

    def get_schedule_from(self, obj) -> str:
        return "pagerduty" if obj.pagerduty_schedule else "danbyte"


def _check_times(serializer, attrs) -> None:
    """The past can't be planned: who was on call then is written down."""
    was = serializer.instance
    now = timezone.now()
    # Whole seconds: a browser cuts what is smaller, and one shift right after
    # another would seem to overlap it.
    for name in ("starts_at", "ends_at"):
        if name in attrs:
            attrs[name] = attrs[name].replace(microsecond=0)
    start = attrs.get("starts_at", getattr(was, "starts_at", None))
    end = attrs.get("ends_at", getattr(was, "ends_at", None))
    if was is not None and was.ends_at <= now:
        raise serializers.ValidationError("This is over and can't be changed.")
    if end <= start:
        raise serializers.ValidationError({"ends_at": "Must be after the start."})
    if end <= now:
        raise serializers.ValidationError({"ends_at": "Must be in the future."})
    if end > now + FURTHEST:
        raise serializers.ValidationError({"ends_at": "At most 5 years ahead."})
    if (was is None or start != was.starts_at) and start < now - GRACE:
        raise serializers.ValidationError({"starts_at": "Can't be in the past."})


class OnCallShiftSerializer(NumIdModelSerializer):
    team = OnCallTeamMiniSerializer(read_only=True)
    team_id = TenantScopedPrimaryKeyRelatedField(
        source="team", queryset=OnCallTeam.objects.all(), write_only=True
    )
    contact = ContactMiniSerializer(read_only=True)
    contact_id = TenantScopedPrimaryKeyRelatedField(
        source="contact", queryset=Contact.objects.all(), write_only=True
    )

    rotation_id = serializers.PrimaryKeyRelatedField(
        source="rotation", queryset=OnCallRotation.objects.all(), required=False, allow_null=True,
        help_text="Only at the times of this rotation of the team; null is all the time.",
    )

    class Meta:
        model = OnCallShift
        fields = [
            "id", "team", "team_id", "contact", "contact_id", "starts_at", "ends_at",
            "rotation_id", "is_cover", "note", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {"is_cover": {
            "required": False,
            "help_text": "Goes before other shifts and the rotation. Left out: true when "
                         "somebody else would be on call at that time.",
        }}

    def validate_team_id(self, value):
        if self.instance is not None and self.instance.team_id != value.pk:
            raise serializers.ValidationError("A shift stays with its team. Add a new one.")
        if value.pagerduty_schedule:
            raise serializers.ValidationError("The schedule of this team is kept in PagerDuty.")
        return value

    def validate_contact_id(self, value):
        if self.instance is not None and self.instance.contact_id == value.pk:
            return value
        return _still_there(value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        _check_times(self, attrs)
        team = attrs.get("team") or self.instance.team
        rotation = attrs.get("rotation")
        if rotation is not None and rotation.team_id != team.pk:
            raise serializers.ValidationError({"rotation_id": "Not a rotation of this team."})
        if self.instance is None and "is_cover" not in attrs:
            attrs["is_cover"] = _takes_over(attrs)
        return attrs


def _takes_over(attrs) -> bool:
    team = with_plan(OnCallTeam.objects.filter(pk=attrs["team"].pk)).get()
    plan = plans([team], attrs["starts_at"])[team.pk]
    only = attrs.get("rotation")
    return any((s.contact is not None or s.instead is not None)
               and (only is None or s.rotation == only.name)
               for s in schedule(plan, attrs["starts_at"], attrs["ends_at"]))


class OnCallAbsenceSerializer(NumIdModelSerializer):
    contact = ContactMiniSerializer(read_only=True)
    contact_id = TenantScopedPrimaryKeyRelatedField(
        source="contact", queryset=Contact.objects.all(), write_only=True
    )
    cover = ContactMiniSerializer(read_only=True, allow_null=True)
    cover_id = TenantScopedPrimaryKeyRelatedField(
        source="cover", queryset=Contact.objects.all(), write_only=True, required=False,
        allow_null=True,
    )

    class Meta:
        model = OnCallAbsence
        fields = ["id", "contact", "contact_id", "cover", "cover_id", "starts_at", "ends_at",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_cover_id(self, value):
        return _still_there(value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        _check_times(self, attrs)
        who = attrs.get("contact", getattr(self.instance, "contact", None))
        cover = attrs.get("cover", getattr(self.instance, "cover", None))
        if cover is not None and cover == who:
            raise serializers.ValidationError({"cover_id": "Pick somebody else."})
        return attrs

"""On-call API: teams, shifts, time away, and who is on call."""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import permissions, serializers
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from api.contact_people import contact_for_pick, display_name
from api.models import Contact
from api.params import uuid_param
from api.serializers import ContactMiniSerializer
from api.views import _get_active_tenant
from api.viewsets import TenantScopedViewSet
from auth_api import rbac
from auth_api.people_scope import current as people_now
from monitoring.models import MonitoringSettings, NotificationChannel
from monitoring.pagerduty import PagerDutyError

from . import feed, mail_test, pagerduty
from .engine import NOBODY, OFF, Away, Plan, Rotation, Segment, current, schedule
from .models import OnCallAbsence, OnCallFeed, OnCallShift, OnCallTeam
from .planning import ONE_CHANGE, gone, plans, segments, with_plan
from .report import hours, report
from .serializers import (
    OnCallAbsenceSerializer,
    OnCallShiftSerializer,
    OnCallTeamMiniSerializer,
    OnCallTeamSerializer,
    PreviewSerializer,
)

log = logging.getLogger("oncall.viewsets")

#: The longest window ``schedule/`` works out at once.
MAX_DAYS = 100
#: The same for ``report/``: a year and a month.
REPORT_DAYS = 400
TYPES = ("oncallteam", "oncallshift", "oncallabsence")


def _instant(value: str | None, name: str) -> datetime:
    """A moment of the query: a date is its midnight in the server's zone."""
    try:
        at = parse_datetime(value or "")
        if at is None and (day := parse_date(value or "")):
            at = datetime.combine(day, datetime.min.time())
    except ValueError:
        at = None
    # Counting on from the last years a date can hold goes past its end.
    if at is None or not 1900 <= at.year <= 9000:
        raise ValidationError({name: "Expected a date or a date and time (ISO 8601)."})
    return at if timezone.is_aware(at) else timezone.make_aware(at)


class OnCallTeamViewSet(TenantScopedViewSet):
    queryset = OnCallTeam.objects.all().order_by("name")
    serializer_class = OnCallTeamSerializer
    rbac_action_map = {"preview": "view", "calendar_link": "view", "test_mail": "change"}

    def get_queryset(self):
        return with_plan(super().get_queryset()).select_related("pagerduty_channel", "tenant")

    def create(self, request, *args, **kwargs):
        return self._read(super().create(request, *args, **kwargs))

    def update(self, request, *args, **kwargs):
        return self._read(super().update(request, *args, **kwargs))

    def _read(self, response):
        """Answer with who is on call in a PagerDuty schedule that was just
        picked. After the change is saved: PagerDuty may take a while."""
        team = self.get_queryset().filter(pk=response.data["id"]).first()
        if team is not None and team.pagerduty_schedule and team.pagerduty_synced_at is None:
            try:
                pagerduty.sync(team)
            except Exception:  # noqa: BLE001 - the team is saved; it is tried again each minute
                log.exception("reading the PagerDuty schedule of %s failed", team.name)
            team = self.get_queryset().get(pk=team.pk)
            response.data = self.get_serializer(team).data
        return response

    def perform_destroy(self, instance):
        names = list(instance.notification_channels.order_by("name")
                     .values_list("name", flat=True))
        if names:
            raise ValidationError({"detail": (
                "Alerts go to this team. Take it off these channels first: "
                f"{', '.join(names)}.")})
        super().perform_destroy(instance)

    @extend_schema(request=PreviewSerializer, responses=inline_serializer("OnCallPreview", {
        "turns": inline_serializer("OnCallPreviewTurn", {
            "starts_at": serializers.DateTimeField(),
            "ends_at": serializers.DateTimeField(allow_null=True),
            "member": serializers.IntegerField(allow_null=True),
            "instead": serializers.IntegerField(allow_null=True),
            "contact": ContactMiniSerializer(allow_null=True),
            "reason": serializers.ChoiceField(["", "away", "account"]),
        }, many=True),
    }))
    @action(detail=False, methods=["post"])
    def preview(self, request):
        """The coming turns of a rotation that is not saved yet: at most four.

        ``member`` and ``instead`` are places in ``member_ids``. ``contact``
        is set when somebody outside the rotation covers a turn."""
        tenant = self._tenant_or_403()
        ser = PreviewSerializer(data=request.data, context=self.get_serializer_context())
        ser.is_valid(raise_exception=True)
        given = ser.validated_data
        # Somebody without a contact yet stands at their place in the list.
        ids = [pk or n for n, pk in enumerate(given["member_ids"])]
        known = {pk for pk in ids if not isinstance(pk, int)}
        now = timezone.now()
        away = tuple(_away(tenant, now))
        plan = Plan(
            zone=ZoneInfo(given["time_zone"]), away=away,
            rotations=(Rotation(tuple(ids), given["starts_on"], given["turn_days"],
                                given["handover_at"]),),
            gone=gone(known | {a.cover for a in away if a.cover}, tenant),
        )
        end = now + timedelta(days=min(5 * given["turn_days"], 400))
        rows = schedule(plan, now, end)
        # Before the first turn there is nothing to show.
        rows = [s for s in rows if s.contact is not None or s.instead is not None][:4]
        people = _People([s for s in rows if s.contact not in ids])
        place = {pk: n for n, pk in reversed(list(enumerate(ids)))}
        return Response({"turns": [{
            # Null: as far as was looked, nothing changes.
            "starts_at": s.start, "ends_at": s.end if s.end < end else None, "member": place.get(s.contact),
            "instead": place.get(s.instead), "reason": s.reason,
            "contact": None if s.contact in place else people.one(s.contact),
        } for s in rows]})


    @extend_schema(
        methods=["GET"], responses=inline_serializer("OnCallCalendarLink", {
            "created_at": serializers.DateTimeField(allow_null=True)}))
    @extend_schema(
        methods=["POST"], request=None, responses=inline_serializer("OnCallNewCalendarLink", {
            "path": serializers.CharField(), "mine": serializers.CharField(),
            "created_at": serializers.DateTimeField()}))
    @extend_schema(methods=["DELETE"], responses={204: None})
    @action(detail=True, methods=["get", "post", "delete"], url_path="calendar-link")
    def calendar_link(self, request, pk=None):
        """Your own link to this team's calendar, for a calendar app.

        POST makes one and shows it once; the last one stops working. DELETE
        ends it."""
        team = self.get_object()
        mine = OnCallFeed.objects.filter(team=team, user=request.user)
        if request.method == "DELETE":
            mine.delete()
            return Response(status=204)
        made = {}
        if request.method == "POST":
            key = feed.make(team, request.user)
            made = {"path": feed.path(key), "mine": feed.path(key, mine=True)}
        return Response({**made, "created_at": mine.values_list("created_at", flat=True).first()})

    @extend_schema(methods=["GET"], responses=inline_serializer("OnCallTestMailPeople", {
        "people": ContactMiniSerializer(many=True)}))
    @extend_schema(
        methods=["POST"],
        request=inline_serializer("OnCallTestMail", {"contact_id": serializers.UUIDField()}),
        responses=inline_serializer("OnCallTestMailSent", {"address": serializers.CharField()}))
    @action(detail=True, methods=["get", "post"], url_path="test-mail")
    def test_mail(self, request, pk=None):
        """GET lists whom alerts of this team can go to; POST mails one of
        them a test. The answer is 400 with the reason when an alert would not
        reach them either, and 502 with that of the mail server."""
        team = self.get_object()
        if request.method == "GET":
            return Response({"people": ContactMiniSerializer(
                mail_test.people(team), many=True).data})
        uid = serializers.UUIDField().run_validation(request.data.get("contact_id"))
        contact = mail_test.people(team).filter(pk=uid).first()
        if contact is None:
            raise ValidationError({"contact_id": "Not somebody of this team."})
        try:
            mail_test.send(team, contact, display_name(request.user))
        except mail_test.Refused as exc:
            raise ValidationError({"detail": str(exc)}) from None
        except Exception as exc:  # noqa: BLE001 - say why the mail server refused
            from core.email import describe_smtp_error

            log.warning("test mail of on-call team %s failed", team.name, exc_info=True)
            return Response({"detail": describe_smtp_error(exc)}, status=502)
        return Response({"address": contact.email.strip()})


def _away(tenant, since):
    for a in OnCallAbsence.objects.filter(tenant=tenant, ends_at__gt=since).order_by("created_at"):
        yield Away(a.contact_id, a.starts_at, a.ends_at, a.cover_id)


class _EndsAfter:
    """``?ends_after=``: only what is not over at that time."""

    def get_queryset(self):
        qs = super().get_queryset()
        after = self.request.query_params.get("ends_after")
        return qs.filter(ends_at__gt=_instant(after, "ends_after")) if after else qs


class OnCallShiftViewSet(_EndsAfter, TenantScopedViewSet):
    queryset = OnCallShift.objects.select_related("team", "contact__user__profile").prefetch_related(
        "team__rotations").order_by("starts_at")
    serializer_class = OnCallShiftSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        team = uuid_param(self.request, "team")
        return qs.filter(team_id=team) if team else qs


class OnCallAbsenceViewSet(_EndsAfter, TenantScopedViewSet):
    queryset = OnCallAbsence.objects.select_related(
        "contact__user__profile", "cover__user__profile").order_by("starts_at")
    serializer_class = OnCallAbsenceSerializer


# ── who is on call ──────────────────────────────────────────────────────────


class _People:
    """The contacts of some segments, read once."""

    def __init__(self, segs):
        ids = {c for s in segs for c in (s.contact, s.instead) if c and not isinstance(c, int)}
        self.rows = {
            c.pk: ContactMiniSerializer(c).data
            for c in Contact.objects.filter(pk__in=ids).select_related("user__profile")
        }

    def one(self, pk, name: str = ""):
        """A contact; of a deleted one, only the name that was written down."""
        if pk in self.rows:
            return self.rows[pk]
        return {"id": None, "name": people_now().stored(name)} if name else None

    def segment(self, seg: Segment, turn=None) -> dict:
        return {
            "starts_at": seg.start,
            "ends_at": seg.end,
            "source": seg.source,
            "reason": seg.reason,
            "contact": self.one(seg.contact, turn.contact_name if turn else ""),
            "instead": self.one(seg.instead, turn.instead_name if turn else ""),
            "shift_id": seg.shift,
            "rotation": seg.rotation,
        }


def _teams(request):
    """The tenant and its teams that the caller may see."""
    tenant = _get_active_tenant(request)
    if tenant is None:
        raise PermissionDenied("No active tenant selected.")
    if not rbac.has_action(request.user, tenant, "oncallteam", "view"):
        raise PermissionDenied("You can't view on-call teams.")
    qs = rbac.restrict_queryset(
        OnCallTeam.objects.filter(tenant=tenant), request.user, tenant, "oncallteam", "view")
    return tenant, list(with_plan(qs.order_by("name")))


_SEGMENT = {
    "starts_at": serializers.DateTimeField(),
    "ends_at": serializers.DateTimeField(allow_null=True),
    "source": serializers.ChoiceField(["rotation", "shift", "cover", "none", "off"]),
    "reason": serializers.ChoiceField(["", "away", "account"]),
    "contact": ContactMiniSerializer(allow_null=True),
    "instead": ContactMiniSerializer(allow_null=True),
    "shift_id": serializers.UUIDField(allow_null=True),
    "rotation": serializers.CharField(help_text="Its name; empty when the team has only one."),
}


@extend_schema(responses=inline_serializer("OnCallCurrent", {
    "active": serializers.BooleanField(),
    "badge": inline_serializer("OnCallBadge", {
        "show": serializers.BooleanField(), "hide_inactive": serializers.BooleanField()}),
    "teams": inline_serializer("OnCallCurrentTeam", {
        "team": OnCallTeamMiniSerializer(),
        "state": serializers.ChoiceField(["on", "nobody", "off"]),
        "contact": ContactMiniSerializer(allow_null=True),
        "instead": ContactMiniSerializer(allow_null=True),
        "source": serializers.CharField(),
        "reason": serializers.CharField(),
        "rotation": serializers.CharField(),
        "starts_at": serializers.DateTimeField(),
        "ends_at": serializers.DateTimeField(allow_null=True),
        "fallback": ContactMiniSerializer(),
        "use_fallback": serializers.BooleanField(),
        "outdated": serializers.CharField(),
        "outdated_since": serializers.DateTimeField(allow_null=True),
        "next": inline_serializer("OnCallNext", {
            "contact": ContactMiniSerializer(allow_null=True),
            "starts_at": serializers.DateTimeField()}, allow_null=True),
    }, many=True),
}))
@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def current_view(request):
    """Who is on call now, for each team.

    ``use_fallback`` is true when nobody is: contact ``fallback`` then.
    ``ends_at`` is null when nothing is planned to change. ``outdated`` says why
    a schedule kept in PagerDuty could not be read since ``outdated_since``."""
    tenant, teams = _teams(request)
    now = timezone.now()
    ready = plans(teams, now)
    found = {t.pk: current(ready[t.pk], now) for t in teams}
    since = _since(teams, now)
    people = _People([s for a, b, _ in found.values() for s in (a, b) if s])
    rows = []
    for team in teams:
        seg, nxt, ends = found[team.pk]
        rows.append({
            "team": OnCallTeamMiniSerializer(team).data,
            "state": {NOBODY: "nobody", OFF: "off"}.get(seg.source, "on"),
            "contact": people.one(seg.contact),
            "instead": people.one(seg.instead),
            "source": seg.source,
            "reason": seg.reason,
            "rotation": seg.rotation,
            "starts_at": since.get(team.pk, now),
            "ends_at": seg.end if ends else None,
            "fallback": ContactMiniSerializer(team.fallback).data,
            "use_fallback": seg.contact is None,
            "outdated": pagerduty.problem(team, now),
            "outdated_since": team.pagerduty_synced_at,
            "next": {"contact": people.one(nxt.contact), "starts_at": nxt.start} if nxt else None,
        })
    ms = MonitoringSettings.for_tenant(tenant)
    return Response({
        "active": any(r["state"] == "on" for r in rows),
        "badge": {"show": ms.oncall_badge and bool(rows),
                  "hide_inactive": ms.oncall_badge_hide_inactive},
        "teams": rows,
    })


def _whole(teams, start, end) -> dict:
    """The segments of a window, the first and the last with their own start
    and end instead of the window's edge. The end is None when nothing is
    planned to change."""
    found = segments(teams, start, end)
    began = _since([t for t in teams if found[t.pk] and found[t.pk][0][0].start == start], start)
    ready = plans(teams, end)
    for team in teams:
        rows = found[team.pk]
        if not rows:
            continue
        if team.pk in began:
            rows[0] = (replace(rows[0][0], start=began[team.pk]), rows[0][1])
        last, turn = rows[-1]
        if last.end == end and turn is not None:
            rows[-1] = (replace(last, end=turn.ends_at), turn)
        elif last.end == end:
            on, _next, ends = current(ready[team.pk], end)
            if on.same(last):
                rows[-1] = (replace(last, end=on.end if ends else None), turn)
    return found


def _since(teams, now) -> dict:
    """When what holds now began, looked for up to a year back."""
    out, left, days = {}, list(teams), 8
    while left:
        start = now - timedelta(days=days)
        again = []
        for pk, rows in segments(left, start, now + ONE_CHANGE).items():
            begin = next((s.start for s, _ in reversed(rows) if s.start <= now), now)
            if begin > start or days >= 365:
                out[pk] = begin
            else:
                again.append(pk)
        left = [t for t in left if t.pk in again]
        days = min(days * 7, 365)
    return out


@extend_schema(
    parameters=[
        OpenApiParameter("start", OpenApiTypes.STR, required=True,
                         description="A date, or a date and time."),
        OpenApiParameter("end", OpenApiTypes.STR, required=True,
                         description=f"Not included. At most {MAX_DAYS} days after start."),
    ],
    responses=inline_serializer("OnCallSchedule", {
        "teams": inline_serializer("OnCallScheduleTeam", {
            "team": OnCallTeamMiniSerializer(),
            "fallback": ContactMiniSerializer(),
            "segments": inline_serializer("OnCallSegment", _SEGMENT, many=True),
        }, many=True),
    }),
)
@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def schedule_view(request):
    """Who was, is and will be on call between ``start`` and ``end``.

    ``source`` is ``none`` when nobody is on call though somebody should be,
    and ``off`` outside the team's hours. ``instead`` is whose turn it was. The
    first and the last may reach outside the window; ``ends_at`` is null when
    nothing is planned to change."""
    _tenant, teams = _teams(request)
    start = _instant(request.query_params.get("start"), "start")
    end = _instant(request.query_params.get("end"), "end")
    if end <= start:
        raise ValidationError({"end": "Must be after the start."})
    if end - start > timedelta(days=MAX_DAYS, hours=1):  # a summer time change
        raise ValidationError({"end": f"At most {MAX_DAYS} days after the start."})
    found = _whole(teams, start, end)
    people = _People([s for rows in found.values() for s, _ in rows])
    return Response({"teams": [
        {
            "team": OnCallTeamMiniSerializer(t).data,
            "fallback": ContactMiniSerializer(t.fallback).data,
            "segments": [people.segment(s, turn) for s, turn in found[t.pk]],
        }
        for t in teams
    ]})


def _day(value: str | None, name: str):
    try:
        day = parse_date(value or "")
    except ValueError:
        day = None
    if day is None or not 1900 <= day.year <= 9000:
        raise ValidationError({name: "Expected a date (YYYY-MM-DD)."})
    return day


@extend_schema(
    parameters=[
        OpenApiParameter("start", OpenApiTypes.DATE, required=True),
        OpenApiParameter("end", OpenApiTypes.DATE, required=True,
                         description=f"Not included. At most {REPORT_DAYS} days after start."),
        OpenApiParameter("team", OpenApiTypes.UUID, description="Only this team."),
    ],
    responses=inline_serializer("OnCallReport", {
        "rows": inline_serializer("OnCallReportRow", {
            "team": OnCallTeamMiniSerializer(),
            "rotation": serializers.CharField(),
            "contact": ContactMiniSerializer(allow_null=True),
            "shifts": serializers.IntegerField(),
            "hours": serializers.FloatField(),
            "weekend_hours": serializers.FloatField(),
            "holiday_hours": serializers.FloatField(),
            "planned_hours": serializers.FloatField(),
            "alerts": serializers.IntegerField(),
        }, many=True),
    }),
)
@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def report_view(request):
    """How many hours each person is on call from the day ``start`` until the
    day ``end``, in the time zone of each team.

    ``contact`` is null for the hours when nobody was, though somebody should
    have been. ``weekend_hours`` and ``holiday_hours`` are parts of ``hours``; a
    holiday in a weekend is only a holiday. ``planned_hours`` is the part that
    is still to come."""
    _tenant, teams = _teams(request)
    start = _day(request.query_params.get("start"), "start")
    end = _day(request.query_params.get("end"), "end")
    if end <= start:
        raise ValidationError({"end": "Must be after the start."})
    if (end - start).days > REPORT_DAYS:
        raise ValidationError({"end": f"At most {REPORT_DAYS} days after the start."})
    if only := uuid_param(request, "team"):
        teams = [t for t in teams if str(t.pk) == str(only)]
    found = report(teams, start, end, timezone.now())
    people = _People([Segment(None, None, r.contact, "") for rows in found.values() for r in rows])
    out = []
    for team in teams:
        mini = OnCallTeamMiniSerializer(team).data
        rows = [(people.one(r.contact, r.name), r) for r in found[team.pk]]
        order = {r.name: n for n, r in enumerate(team.rotations.all())}
        # Nobody last; then as the team has its rotations, and by name.
        rows.sort(key=lambda x: (x[0] is None, order.get(x[1].rotation, len(order)),
                                 (x[0] or {}).get("name", "").lower()))
        out += [{
            "team": mini, "rotation": r.rotation, "contact": who, "shifts": r.shifts,
            "hours": hours(r.total), "weekend_hours": hours(r.weekend),
            "holiday_hours": hours(r.holiday), "planned_hours": hours(r.planned),
            "alerts": len(r.alerts),
        } for who, r in rows]
    return Response({"rows": out})


@extend_schema(
    request=inline_serializer("OnCallPerson", {"user_id": serializers.IntegerField(min_value=1)}),
    responses=ContactMiniSerializer,
)
@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def person_view(request):
    """The contact of a user of Danbyte, made when they have none, to put
    them in a team, a shift or time away."""
    tenant = _get_active_tenant(request)
    if tenant is None:
        raise PermissionDenied("No active tenant selected.")
    if not any(rbac.has_action(request.user, tenant, t, a) for t in TYPES
               for a in ("add", "change")):
        raise PermissionDenied("You can't change who is on call.")
    uid = serializers.IntegerField(min_value=1).run_validation(request.data.get("user_id"))
    with transaction.atomic():
        contact = contact_for_pick(request.user, tenant, uid)
    return Response(ContactMiniSerializer(contact).data)


@extend_schema(
    parameters=[
        OpenApiParameter("channel", OpenApiTypes.UUID, required=True,
                         description="A PagerDuty channel with an API key."),
    ],
    responses=inline_serializer("OnCallPagerDutySchedule", {
        "id": serializers.CharField(), "name": serializers.CharField()}, many=True),
)
@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def pagerduty_schedules_view(request):
    """The schedules in PagerDuty, to pick one for a team."""
    tenant = _get_active_tenant(request)
    if tenant is None:
        raise PermissionDenied("No active tenant selected.")
    if not any(rbac.has_action(request.user, tenant, "oncallteam", a) for a in ("add", "change")):
        raise PermissionDenied("You can't change on-call teams.")
    if not rbac.has_action(request.user, tenant, "notificationchannel", "view"):
        raise PermissionDenied("You can't view channels.")
    channel = rbac.restrict_queryset(
        NotificationChannel.objects.filter(tenant=tenant, kind="pagerduty"),
        request.user, tenant, "notificationchannel", "view",
    ).filter(pk=uuid_param(request, "channel")).first()
    if channel is None or not channel.secret_set("api_key"):
        raise ValidationError({"channel": "Not a PagerDuty channel with an API key."})
    try:
        return Response(pagerduty.schedules(channel.transport_config()))
    except PagerDutyError as exc:
        raise ValidationError({"detail": str(exc)}) from None

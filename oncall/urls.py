"""On-call API URLs - mounted under /api/oncall/ by api/api_urls.py."""
from __future__ import annotations

from django.urls import path
from rest_framework.routers import DefaultRouter

from .acknowledge import acknowledge_view
from .feed import calendar_ics
from .viewsets import (
    OnCallAbsenceViewSet,
    OnCallShiftViewSet,
    OnCallTeamViewSet,
    current_view,
    pagerduty_schedules_view,
    person_view,
    report_view,
    schedule_view,
)

router = DefaultRouter()
router.register(r"teams", OnCallTeamViewSet, basename="oncall-team")
router.register(r"shifts", OnCallShiftViewSet, basename="oncall-shift")
router.register(r"time-away", OnCallAbsenceViewSet, basename="oncall-absence")

urlpatterns = [
    path("current/", current_view, name="oncall-current"),
    path("schedule/", schedule_view, name="oncall-schedule"),
    path("report/", report_view, name="oncall-report"),
    path("calendar.ics", calendar_ics, name="oncall-calendar-ics"),
    path("acknowledge/", acknowledge_view, name="oncall-acknowledge"),
    path("people/", person_view, name="oncall-person"),
    path("pagerduty-schedules/", pagerduty_schedules_view, name="oncall-pagerduty-schedules"),
    *router.urls,
]

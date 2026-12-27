"""On-call API URLs - mounted under /api/oncall/ by api/api_urls.py."""
from __future__ import annotations

from django.urls import path
from rest_framework.routers import DefaultRouter

from .acknowledge import acknowledge_view
from .viewsets import (
    OnCallAbsenceViewSet,
    OnCallShiftViewSet,
    OnCallTeamViewSet,
    current_view,
    person_view,
    schedule_view,
)

router = DefaultRouter()
router.register(r"teams", OnCallTeamViewSet, basename="oncall-team")
router.register(r"shifts", OnCallShiftViewSet, basename="oncall-shift")
router.register(r"time-away", OnCallAbsenceViewSet, basename="oncall-absence")

urlpatterns = [
    path("current/", current_view, name="oncall-current"),
    path("schedule/", schedule_view, name="oncall-schedule"),
    path("acknowledge/", acknowledge_view, name="oncall-acknowledge"),
    path("people/", person_view, name="oncall-person"),
    *router.urls,
]

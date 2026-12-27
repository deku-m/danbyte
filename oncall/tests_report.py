"""The report of on-call hours."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from monitoring.models import HolidayCalendar

from .engine import ROTATION, Segment
from .models import OnCallTeam, OnCallTurn
from .report import days_of
from .tests import _Base

REPORT = "/api/oncall/report/"


class ReportTests(_Base):
    """A finished month, written down as it was: September 2025 begins on a
    Monday."""

    def setUp(self):
        super().setUp()
        self.team = OnCallTeam.objects.get(pk=self._team(time_zone="UTC")["id"])

    def _was(self, contact, start, end, **kw):
        kw = {"source": ROTATION, "contact_name": contact.name if contact else "", **kw}
        return OnCallTurn.objects.create(
            team=self.team, contact=contact, starts_at=datetime(2025, 9, *start, tzinfo=UTC),
            ends_at=datetime(2025, 9, *end, tzinfo=UTC), **kw)

    def _rows(self, **kw):
        r = self.client.get(REPORT, {"start": "2025-09-01", "end": "2025-10-01", **kw})
        self.assertEqual(r.status_code, 200, r.content)
        return [(x["contact"] and x["contact"]["name"], x["rotation"], x["shifts"], x["hours"],
                 x["weekend_hours"], x["holiday_hours"], x["planned_hours"])
                for x in r.json()["rows"]]

    def test_hours_of_each_person(self):
        self._was(self.ann, (1, 8), (8, 8))
        self._was(self.bob, (8, 8), (13, 12))
        self._was(None, (13, 12), (14, 0), source="none")
        self._was(None, (14, 0), (15, 0), source="off")
        self._was(self.ann, (15, 0), (15, 6, 30))
        self.assertEqual(self._rows(), [
            ("Ann", "", 2, 174.5, 48.0, 0.0, 0.0),
            ("Bob", "", 1, 124.0, 12.0, 0.0, 0.0),
            (None, "", 0, 12.0, 12.0, 0.0, 0.0),
        ])
        # Cut at the edges of the days that are asked for.
        self.assertEqual(self._rows(start="2025-09-06", end="2025-09-08"),
                         [("Ann", "", 1, 48.0, 48.0, 0.0, 0.0)])

    def test_a_week_of_nights_is_one_shift(self):
        for day in range(1, 6):
            self._was(self.ann, (day, 8), (day, 20), rotation="Day")
            self._was(self.bob, (day, 20), (day + 1, 8), rotation="Night")
        self.assertEqual(self._rows(), [
            ("Ann", "Day", 1, 60.0, 0.0, 0.0, 0.0),
            ("Bob", "Night", 1, 60.0, 8.0, 0.0, 0.0),
        ])

    def test_a_holiday_in_a_weekend_is_only_a_holiday(self):
        self.team.holiday_calendar = HolidayCalendar.objects.create(
            tenant=self.tenant, name="NL",
            dates=[{"date": "2020-09-06", "name": "", "yearly": True}])
        self.team.save()
        self._was(self.ann, (5, 0), (8, 0))
        self.assertEqual(self._rows(), [("Ann", "", 1, 72.0, 24.0, 24.0, 0.0)])

    def test_somebody_deleted_since_keeps_their_hours(self):
        turn = self._was(self.ann, (1, 0), (2, 0))
        self._was(self.bob, (2, 0), (3, 0))
        OnCallTurn.objects.filter(pk=turn.pk).update(contact=None)
        self.assertEqual([r[:3] for r in self._rows()], [("Ann", "", 1), ("Bob", "", 1)])

    def test_what_is_still_to_come(self):
        start = (self.now - timedelta(days=2)).date()
        r = self.client.get(REPORT, {"start": start.isoformat(),
                                     "end": (start + timedelta(days=14)).isoformat()})
        rows = r.json()["rows"]
        self.assertEqual([x["contact"]["name"] for x in rows], ["Ann", "Bob"])
        self.assertEqual(rows[1]["hours"], 168.0)
        self.assertEqual(rows[1]["planned_hours"], 168.0)
        self.assertLessEqual(rows[0]["planned_hours"], rows[0]["hours"])

    def test_who_may_see_it(self):
        self._as(self._user("viewer", ["oncallteam"]))
        self.assertEqual(self._rows(), [])
        self._as(self._user("nobody", ["oncallabsence"]))
        self.assertEqual(self.client.get(REPORT, {"start": "2025-09-01", "end": "2025-10-01"})
                         .status_code, 403)
        self.client.logout()
        self.assertIn(self.client.get(REPORT).status_code, (401, 403))

    def test_what_it_refuses(self):
        for start, end in (("", ""), ("2025-09-01", "2025-09-01"), ("2025-01-01", "2026-06-01"),
                           ("2025-02-31", "2025-03-01"), ("0001-01-01", "0001-02-01")):
            r = self.client.get(REPORT, {"start": start, "end": end})
            self.assertEqual(r.status_code, 400, (start, end))

    def test_a_day_the_clocks_change(self):
        from zoneinfo import ZoneInfo

        seg = Segment(datetime(2026, 3, 28, 23, tzinfo=UTC), datetime(2026, 3, 29, 22, tzinfo=UTC),
                      1, ROTATION)
        self.assertEqual(list(days_of(seg, ZoneInfo("Europe/Amsterdam"))),
                         [(date(2026, 3, 29), timedelta(hours=23))])

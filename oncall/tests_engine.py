"""Who is on call, worked out from a plan (no database)."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from .engine import NOBODY, OFF, Away, Plan, Planned, Rotation, current, schedule

AMS = ZoneInfo("Europe/Amsterdam")
MONDAY = date(2026, 6, 1)


def at(day: int, hour: int = 0, minute: int = 0) -> datetime:
    """Local time in Amsterdam, ``day`` days after the first Monday."""
    return datetime.combine(MONDAY + timedelta(days=day), time(hour, minute), tzinfo=AMS)


def plan(**kw) -> Plan:
    """One rotation of a, b and c, unless ``rotations`` are given."""
    own = {k: kw.pop(k) for k in ("members", "starts_on", "turn_days") if k in kw}
    return Plan(**{"zone": AMS, "rotations": (rota(**own),), **kw})


def rota(members=("a", "b", "c"), **kw) -> Rotation:
    return Rotation(members, **{"starts_on": MONDAY, "handover_at": time(8), **kw})


DAY = {"name": "Day", "id": 1, "hours_days": frozenset(range(7)),
       "hours_from": time(8), "hours_to": time(20)}
NIGHT = {**DAY, "name": "Night", "id": 2, "hours_from": time(20), "hours_to": time(8)}


def who(p: Plan, start, end):
    return [(s.contact, s.source) for s in schedule(p, start, end)]


class EngineTests(SimpleTestCase):
    def test_the_rotation_takes_turns_at_the_handover(self):
        segs = schedule(plan(), at(0, 8), at(28, 8))
        self.assertEqual([s.contact for s in segs], ["a", "b", "c", "a"])
        self.assertEqual(segs[0].end, at(7, 8))

    def test_nobody_before_the_first_turn(self):
        self.assertEqual(who(plan(), at(-1), at(0, 9)), [(None, NOBODY), ("a", "rotation")])

    def test_the_handover_stays_at_the_same_local_time(self):
        """The clocks go back on 25 October 2026: that turn is an hour longer."""
        p = plan(starts_on=date(2026, 10, 19))
        first, second = schedule(p, datetime(2026, 10, 19, 12, tzinfo=UTC),
                                 datetime(2026, 10, 27, tzinfo=UTC))
        self.assertEqual(first.end, datetime(2026, 10, 26, 7, tzinfo=UTC))
        self.assertEqual(second.contact, "b")

    def test_a_cover_goes_before_a_shift_and_a_shift_before_the_rotation(self):
        p = plan(shifts=(Planned(1, "z", at(1), at(2), cover=True), Planned(2, "y", at(1), at(3))))
        segs = schedule(p, at(0, 9), at(4))
        self.assertEqual([(s.contact, s.source) for s in segs],
                         [("a", "rotation"), ("z", "cover"), ("y", "shift"), ("a", "rotation")])
        self.assertEqual(segs[1].instead, "y")

    def test_the_cover_planned_last_wins(self):
        p = plan(shifts=(Planned(1, "y", at(1), at(3), True), Planned(2, "z", at(2), at(3), True)))
        self.assertEqual([c for c, _ in who(p, at(1), at(3))], ["y", "z"])

    def test_away_goes_to_the_next_who_is_there(self):
        p = plan(away=(Away("a", at(1), at(3)), Away("b", at(2), at(3))))
        segs = schedule(p, at(0, 9), at(4))
        self.assertEqual([s.contact for s in segs], ["a", "b", "c", "a"])
        self.assertEqual((segs[1].instead, segs[1].reason), ("a", "away"))

    def test_away_goes_to_the_chosen_cover_unless_they_are_away_too(self):
        p = plan(away=(Away("a", at(1), at(3), "z"), Away("z", at(2), at(3))))
        self.assertEqual([c for c, _ in who(p, at(1), at(3))], ["z", "b"])

    def test_everybody_away_leaves_a_gap(self):
        p = plan(members=("a",), away=(Away("a", at(1), at(2)),))
        seg = schedule(p, at(1), at(2))[0]
        self.assertEqual((seg.contact, seg.source, seg.instead), (None, NOBODY, "a"))

    def test_an_account_that_is_gone_leaves_a_gap(self):
        segs = schedule(plan(gone=frozenset("b")), at(0, 9), at(15))
        self.assertEqual([s.contact for s in segs], ["a", None, "c"])
        self.assertEqual((segs[1].instead, segs[1].reason), ("b", "account"))

    def test_outside_the_hours_is_not_a_gap(self):
        p = plan(hours_days=frozenset(range(5)), hours_from=time(8), hours_to=time(18))
        self.assertEqual(who(p, at(4, 9), at(7, 9)),
                         [("a", "rotation"), (None, OFF), ("b", "rotation")])

    def test_hours_may_run_past_midnight(self):
        """Friday night belongs to Friday."""
        p = plan(hours_days=frozenset({4}), hours_from=time(18), hours_to=time(8))
        segs = [s for s in schedule(p, at(3), at(7)) if s.contact]
        self.assertEqual([(s.start, s.end) for s in segs], [(at(4, 18), at(5, 8))])

    def test_day_and_night(self):
        """The night of Sunday is of the old week until the handover."""
        p = plan(rotations=(rota(("a", "b"), **DAY), rota(("x", "y"), **NIGHT)))
        segs = schedule(p, at(6, 8), at(7, 21))
        self.assertEqual([(s.contact, s.rotation) for s in segs],
                         [("a", "Day"), ("x", "Night"), ("b", "Day"), ("y", "Night")])
        self.assertEqual([s.start for s in segs[1:]], [at(6, 20), at(7, 8), at(7, 20)])

    def test_the_first_rotation_that_is_on_counts(self):
        weekend = {**DAY, "name": "Weekend", "hours_days": frozenset({5, 6}),
                   "hours_from": time(0), "hours_to": time(0)}
        p = plan(rotations=(rota(("w",), **weekend), rota(("a",), name="Week")))
        self.assertEqual([c for c, _ in who(p, at(4), at(6))], ["a", "w"])
        # One that has not begun leaves its hours to the next.
        later = plan(rotations=(rota(("w",), **{**weekend, "starts_on": MONDAY + timedelta(30)}),
                                rota(("a",), name="Week")))
        self.assertEqual([c for c, _ in who(later, at(4), at(7))], ["a"])

    def test_hours_without_a_rotation_are_a_gap(self):
        p = plan(rotations=(rota(("a",), **DAY),))
        self.assertEqual(who(p, at(1, 9), at(2, 9)),
                         [("a", "rotation"), (None, NOBODY), ("a", "rotation")])

    def test_holidays(self):
        """A day in the calendar is a holiday, not the weekday it falls on."""
        tuesday = {MONDAY + timedelta(1)}
        office = {"hours_from": time(8), "hours_to": time(18)}
        week = frozenset(range(5))
        p = plan(hours_days=week, **office, holidays=tuesday)
        self.assertEqual(who(p, at(1), at(2)), [(None, OFF)])
        p = plan(hours_days=week | {7}, **office, holidays=tuesday)
        self.assertEqual(who(p, at(1, 8), at(1, 18)), [("a", "rotation")])
        p = plan(hours_days=frozenset(range(7)), **office, holidays=tuesday)
        self.assertEqual(who(p, at(1, 8), at(1, 18)), [("a", "rotation")])
        # A rotation for weekends and holidays takes over.
        off = {**DAY, "name": "Weekend", "hours_days": frozenset({5, 6, 7}),
               "hours_from": time(0), "hours_to": time(0)}
        p = plan(rotations=(rota(("w",), **off), rota(("a",), name="Week")), holidays=tuesday)
        self.assertEqual([c for c, _ in who(p, at(0, 8), at(3))], ["a", "w", "a"])

    def test_away_goes_to_the_next_of_the_same_rotation(self):
        p = plan(rotations=(rota(("a", "b"), **DAY), rota(("x", "y"), **NIGHT)),
                 away=(Away("x", at(0), at(7)),))
        self.assertEqual([c for c, _ in who(p, at(1, 8), at(2, 8))], ["a", "y"])

    def test_a_cover_of_only_the_nights(self):
        p = plan(rotations=(rota(("a",), **DAY), rota(("x",), **NIGHT)),
                 shifts=(Planned(9, "z", at(1), at(3), True, 2),))
        segs = schedule(p, at(1, 8), at(3, 8))
        self.assertEqual([(s.contact, s.instead) for s in segs],
                         [("a", None), ("z", "x"), ("a", None), ("z", "x"), ("x", None)])

    def test_a_planned_shift_counts_outside_the_hours(self):
        p = plan(hours_days=frozenset({0}), hours_from=time(8), hours_to=time(18),
                 shifts=(Planned(1, "z", at(2), at(3)),))
        self.assertEqual(who(p, at(2), at(3)), [("z", "shift")])

    def test_segments_have_no_gaps_or_overlaps(self):
        p = plan(turn_days=1, hours_days=frozenset({0, 2, 5}), hours_from=time(22),
                 hours_to=time(6), away=(Away("b", at(3, 4), at(9, 1), "z"),),
                 shifts=(Planned(1, "y", at(1, 3), at(6, 5), True), Planned(2, "c", at(4), at(5))))
        segs = schedule(p, at(-3), at(40))
        self.assertEqual((segs[0].start, segs[-1].end), (at(-3), at(40)))
        for one, two in zip(segs, segs[1:], strict=False):
            self.assertEqual(one.end, two.start)
            self.assertFalse(one.same(two))

    def test_current_says_who_is_next_past_the_off_hours(self):
        p = plan(hours_days=frozenset(range(5)), hours_from=time(8), hours_to=time(18))
        now, nxt, ends = current(p, at(4, 9))
        self.assertEqual((now.contact, now.end, ends), ("a", at(4, 18), True))
        self.assertEqual((nxt.contact, nxt.start), ("b", at(7, 8)))

    def test_one_person_alone_has_no_end(self):
        now, nxt, ends = current(plan(members=("a",)), at(3))
        self.assertEqual((now.contact, nxt, ends), ("a", None, False))

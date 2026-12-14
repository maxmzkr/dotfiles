#!/usr/bin/env python3
"""Tests for the moonlight gate.

The gate decides whether an unattended session may spend subscription usage
right now, so the tests concentrate on the three places a wrong answer costs
something: missing or stale usage data (never `work` on a guess), clock
arithmetic across midnight, weekends and DST, and a machine that suspends
mid-wait. Each test builds the one usage payload it needs.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

import moonlight_gate as gate

TZ = ZoneInfo("America/Chicago")


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


def epoch(dt):
    return dt.timestamp()


def cfg(**kw):
    return gate.Config(**kw)


def usage(five=None, five_reset=None, week=None, week_reset=None, observed=None):
    u = {}
    if five is not None:
        u["five_hour"] = {"used_percentage": five, "resets_at": epoch(five_reset)}
    if week is not None:
        u["seven_day"] = {"used_percentage": week, "resets_at": epoch(week_reset)}
    if observed is not None:
        u["observed_at"] = epoch(observed)
    return u


def fresh(now, **kw):
    """Usage observed one minute ago with a window that has room."""
    kw.setdefault("observed", now - timedelta(minutes=1))
    return usage(**kw)


class TestDecide(unittest.TestCase):
    def test_weekday_afternoon_sleeps_until_offline(self):
        now = at(2026, 12, 8, 14)  # Tue
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 8, 18),
                                   week=10, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 8, 17))

    def test_evening_with_room_works(self):
        now = at(2026, 12, 8, 18)
        # week started Mon 12-07 00:00 -> ~1.75 days elapsed = 25%
        d = gate.decide(now, fresh(now, five=10, five_reset=at(2026, 12, 8, 21),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "work")

    def test_five_hour_at_40_sleeps_until_window_reset(self):
        now = at(2026, 12, 8, 18)
        d = gate.decide(now, fresh(now, five=40, five_reset=at(2026, 12, 8, 19, 30),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 8, 19, 30))

    def test_weekly_over_pace_sleeps_until_pace_catches_up(self):
        now = at(2026, 12, 9, 0)  # Wed, 2/7 of the week elapsed
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 9, 3),
                                   week=35, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 7) + timedelta(days=7 * 0.35))
        self.assertEqual(d.until, at(2026, 12, 9, 10, 48))

    def test_last_day_ignores_pace_but_keeps_floor(self):
        reset = at(2026, 12, 14)
        now = reset - timedelta(hours=12)
        d = gate.decide(now, fresh(now, five=5, five_reset=now + timedelta(hours=2),
                                   week=95, week_reset=reset), cfg(), 5)
        self.assertEqual(d.action, "work")
        d = gate.decide(now, fresh(now, five=5, five_reset=now + timedelta(hours=2),
                                   week=98.5, week_reset=reset), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, reset)

    def test_no_window_start_after_0400_on_weekday(self):
        now = at(2026, 12, 9, 4, 30)  # Wed
        d = gate.decide(now, fresh(now, five=5, five_reset=now - timedelta(hours=1),
                                   week=5, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 9, 9))

    def test_window_start_at_0359_allowed(self):
        now = at(2026, 12, 9, 3, 59)
        d = gate.decide(now, fresh(now, five=5, five_reset=now - timedelta(hours=1),
                                   week=5, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "work")

    def test_sunday_night_protects_monday_morning(self):
        reset = at(2026, 12, 14, 12)
        now = at(2026, 12, 14, 4, 30)  # Mon
        d = gate.decide(now, fresh(now, week=5, week_reset=reset), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 14, 9))
        now = at(2026, 12, 13, 20)  # Sun
        d = gate.decide(now, fresh(now, week=5, week_reset=at(2026, 12, 14, 12)), cfg(), 5)
        self.assertEqual(d.action, "work")

    def test_saturday_noon_works(self):
        now = at(2026, 12, 12, 12)
        d = gate.decide(now, fresh(now, five=5, five_reset=now + timedelta(hours=2),
                                   week=50, week_reset=at(2026, 12, 14, 12)), cfg(), 5)
        self.assertEqual(d.action, "work")

    def test_missing_usage_refreshes(self):
        d = gate.decide(at(2026, 12, 8, 18), None, cfg(), 5)
        self.assertEqual(d.action, "refresh")

    def test_stale_usage_refreshes(self):
        now = at(2026, 12, 8, 18)
        u = usage(five=5, five_reset=at(2026, 12, 8, 21), week=10,
                  week_reset=at(2026, 12, 14), observed=now - timedelta(minutes=20))
        d = gate.decide(now, u, cfg(poll_minutes=15), 5)
        self.assertEqual(d.action, "refresh")

    def test_stale_usage_at_0430_sleeps_instead_of_refreshing(self):
        now = at(2026, 12, 9, 4, 30)
        u = usage(five=5, five_reset=now - timedelta(hours=1), week=10,
                  week_reset=at(2026, 12, 14), observed=now - timedelta(minutes=20))
        d = gate.decide(now, u, cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 9, 9))

    def test_missing_weekly_window_never_works(self):
        now = at(2026, 12, 8, 18)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 8, 21)), cfg(), 5)
        self.assertNotEqual(d.action, "work")

    def test_dst_fall_back_keeps_offline_at_local_1700(self):
        # 2026-11-01 is the fall-back Sunday: Fri is CDT (-5), Mon is CST (-6).
        now = at(2026, 10, 30, 10)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 10, 30, 12),
                                   week=5, week_reset=at(2026, 11, 2, 12)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 10, 30, 17))
        self.assertEqual(d.until.utcoffset(), timedelta(hours=-5))

        now = at(2026, 11, 2, 4, 30)
        u = fresh(now, five=5, five_reset=now - timedelta(hours=1), week=5,
                  week_reset=at(2026, 11, 8, 12))
        d = gate.decide(now, u, cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 11, 2, 9))
        self.assertEqual(d.until.utcoffset(), timedelta(hours=-6))

    def test_summary_at_online_after_a_night(self):
        now = at(2026, 12, 9, 9, 2)
        d = gate.decide(now, None, cfg(), 5, night_ran=True)
        self.assertEqual(d.action, "summary")

    def test_no_summary_after_ten_minutes_or_without_a_night(self):
        d = gate.decide(at(2026, 12, 9, 9, 11), None, cfg(), 5, night_ran=True)
        self.assertEqual(d.action, "sleep")
        d = gate.decide(at(2026, 12, 9, 9, 2), None, cfg(), 5, night_ran=False)
        self.assertEqual(d.action, "sleep")


class TestMeasureR(unittest.TestCase):
    def sample(self, five, week, reset=1000):
        return {"five_hour": {"used_percentage": five, "resets_at": reset},
                "seven_day": {"used_percentage": week, "resets_at": 99999}}

    def test_measure_r_median_of_rising_pairs(self):
        history = [
            self.sample(10, 1), self.sample(20, 2),   # 10 / 0.10 -> 1 / 0.1 = 10
            self.sample(40, 3),                       # 1 / 0.2 = 5
            self.sample(50, 3.5),                     # 0.5 / 0.1 = 5
            self.sample(60, 3.5),                     # week flat: ignored
            self.sample(5, 4, reset=2000),            # new window: not paired
        ]
        self.assertEqual(gate.measure_r(history), 5)

    def test_measure_r_none_without_history(self):
        self.assertIsNone(gate.measure_r([]))
        self.assertIsNone(gate.measure_r([self.sample(10, 1), self.sample(20, 2)]))


class TestDirs(unittest.TestCase):
    def test_empty_env_values_fall_back_to_defaults_not_cwd(self):
        # claude --bg can hand a session MOONLIGHT_DIR= (empty); "" must not mean ".".
        with mock.patch.dict(gate.os.environ, {"MOONLIGHT_DIR": "", "MOONLIGHT_CACHE_DIR": "", "HOME": "/h"}):
            self.assertEqual((gate.moonlight_dir(), gate.cache_dir()),
                             (gate.Path("/h/notes/moonlight"), gate.Path("/h/.cache/claude")))


class TestSleepUntil(unittest.TestCase):
    def test_sleep_until_returns_after_target_even_if_clock_jumps(self):
        clock = [1000.0]
        slept = []

        def fake_sleep(n):
            slept.append(n)
            clock[0] += 5000  # the machine suspended mid-sleep

        with mock.patch.object(gate.time, "time", lambda: clock[0]), \
             mock.patch.object(gate.time, "sleep", fake_sleep):
            gate.sleep_until(1000.0 + 3600)
        self.assertEqual(slept, [60])

    def test_sleep_until_steps_never_exceed_sixty_seconds(self):
        clock = [0.0]
        slept = []

        def fake_sleep(n):
            slept.append(n)
            clock[0] += n

        with mock.patch.object(gate.time, "time", lambda: clock[0]), \
             mock.patch.object(gate.time, "sleep", fake_sleep):
            gate.sleep_until(150.0)
        self.assertEqual(slept, [60, 60, 30])


if __name__ == "__main__":
    unittest.main()

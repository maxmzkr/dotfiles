#!/usr/bin/env python3
"""Tests for the moonlight gate.

The gate decides whether an unattended session may spend subscription usage
right now, so the tests concentrate on the three places a wrong answer costs
something: missing or stale usage data (never `work` on a guess), clock
arithmetic across midnight, weekends and DST, and a machine that suspends
mid-wait. Each test builds the one usage payload it needs.
"""
import contextlib
import io
import json
import tempfile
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
    kw.setdefault("tz", "America/Chicago")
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

    # With r=15 a 40% window is 6 weekly points, and one poll plus the stop grace
    # can overshoot by 2, so work stops at 100 - 10 - 2 = 88%.

    def test_pace_counts_sunday_to_thursday_up_to_the_reserve(self):
        # Week resets Sun 15:00. Tue 17:00 is 9 + 24 + 17 = 50 of the 120 counted
        # hours, so the line is 90% * 50/120 = 37.5%.
        now = at(2026, 12, 15, 17)
        d = gate.decide(now, fresh(now, five=0, five_reset=now - timedelta(minutes=1),
                                   week=30, week_reset=at(2026, 12, 20, 15)), cfg(), 15)
        self.assertEqual(d.action, "work")

    def test_weekly_over_pace_sleeps_until_pace_catches_up(self):
        # 40% is 40/90 of the 120 counted hours = 53h20m: Tue 20:20.
        now = at(2026, 12, 15, 17)
        d = gate.decide(now, fresh(now, five=0, five_reset=now - timedelta(minutes=1),
                                   week=40, week_reset=at(2026, 12, 20, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 15, 20, 20)))

    def test_weekly_catch_up_before_work_morning_wakes_at_online(self):
        # 47.25% is 63 counted hours: Wed 06:00, too close to the work morning.
        now = at(2026, 12, 15, 22)
        d = gate.decide(now, fresh(now, five=0, five_reset=now - timedelta(minutes=1),
                                   week=47.25, week_reset=at(2026, 12, 20, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 16, 9)))

    def test_weekly_catch_up_in_work_hours_wakes_at_offline(self):
        # 50% is 66h40m counted: Wed 09:40, in work hours.
        now = at(2026, 12, 16, 0)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 16, 3),
                                   week=50, week_reset=at(2026, 12, 20, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 16, 17)))

    def test_over_pace_on_thursday_waits_for_the_final_stretch(self):
        # Rest days add nothing, so 80% is only reached at Sun 01:40. But 8 points
        # are left before 88%: 2 windows plus a spare = 15h before the reset, Sun 00:00.
        now = at(2026, 12, 10, 22)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 10, 23),
                                   week=80, week_reset=at(2026, 12, 13, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 13, 0)))

    def test_friday_work_hours_sleep_through_the_rest_night(self):
        # 13 points left before 88%: 3 windows plus a spare = 20h before the reset.
        now = at(2026, 12, 11, 16)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 11, 18),
                                   week=75, week_reset=at(2026, 12, 13, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 12, 19)))

    def test_more_left_over_starts_the_final_stretch_earlier(self):
        # 38 points left: 7 windows plus a spare = 40h before the reset, Fri 23:00.
        now = at(2026, 12, 11, 18)
        d = gate.decide(now, fresh(now, five=0, five_reset=now - timedelta(minutes=1),
                                   week=50, week_reset=at(2026, 12, 13, 15)), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 11, 23)))

    def test_final_stretch_ignores_pace_until_the_reserve(self):
        # Sun 10:00: the line is at 86.25%, but the final stretch only keeps the reserve.
        now = at(2026, 12, 13, 10)
        u = lambda week: fresh(now, five=5, five_reset=at(2026, 12, 13, 12),
                               week=week, week_reset=at(2026, 12, 13, 15))
        self.assertEqual(gate.decide(now, u(87), cfg(), 15).action, "work")
        d = gate.decide(now, u(88), cfg(), 15)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 13, 15)))

    def test_five_hour_reset_before_work_morning_wakes_at_online(self):
        now = at(2026, 12, 9, 1)  # Wed
        d = gate.decide(now, fresh(now, five=40, five_reset=at(2026, 12, 9, 5, 30),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_saturday_wakes_are_not_moved(self):
        now = at(2026, 12, 12, 1)  # Sat
        d = gate.decide(now, fresh(now, five=40, five_reset=at(2026, 12, 12, 5, 30),
                                   week=50, week_reset=at(2026, 12, 14, 12)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 12, 5, 30)))
        now = at(2026, 12, 12, 7, 50)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 12, 8),
                                   week=50, week_reset=at(2026, 12, 14, 12)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("work", at(2026, 12, 12, 8, 5)))

    def test_task_stops_before_window_resets_into_work_morning(self):
        now = at(2026, 12, 9, 7, 42)  # Wed; the window resets at 08:00
        d = gate.decide(now, fresh(now, five=10, five_reset=at(2026, 12, 9, 8),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_window_running_into_work_hours_is_not_spent(self):
        # Wed 08:49: Max's own session opened a window that resets at 13:30, inside work hours.
        # Working in it would spend his morning's budget, so sleep until online.
        now = at(2026, 12, 9, 8, 49)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 9, 13, 30),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_work_poll_is_pulled_to_the_stop_point_before_a_morning_reset(self):
        now = at(2026, 12, 9, 7, 30)
        d = gate.decide(now, fresh(now, five=10, five_reset=at(2026, 12, 9, 8),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("work", at(2026, 12, 9, 7, 40)))
        d = gate.decide(d.until, fresh(d.until, five=10, five_reset=at(2026, 12, 9, 8),
                                       week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_window_resetting_just_before_latest_start_still_stops_the_task(self):
        # Resets 03:50: a task still calling at the next poll could start 04:05-09:05.
        reset = at(2026, 12, 9, 3, 50)
        now = at(2026, 12, 9, 3, 31)
        d = gate.decide(now, fresh(now, five=10, five_reset=reset,
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_window_resetting_early_in_the_night_does_not_stop_the_task(self):
        now = at(2026, 12, 9, 0, 55)
        d = gate.decide(now, fresh(now, five=10, five_reset=at(2026, 12, 9, 1),
                                   week=20, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("work", at(2026, 12, 9, 1, 10)))

    def test_no_window_start_after_0400_on_weekday(self):
        now = at(2026, 12, 9, 4, 30)  # Wed
        d = gate.decide(now, fresh(now, five=5, five_reset=now - timedelta(hours=1),
                                   week=5, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual(d.action, "sleep")
        self.assertEqual(d.until, at(2026, 12, 9, 9))

    def test_window_start_at_0359_allowed(self):
        # The poll lands inside the window this turn just started, so it is not moved.
        now = at(2026, 12, 9, 3, 59)
        d = gate.decide(now, fresh(now, five=5, five_reset=now - timedelta(hours=1),
                                   week=5, week_reset=at(2026, 12, 14)), cfg(), 5)
        self.assertEqual((d.action, d.until), ("work", at(2026, 12, 9, 4, 14)))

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
        self.assertEqual((d.action, d.until), ("refresh", at(2026, 12, 8, 18, 1)))

    def test_refresh_backoff_waits_a_poll(self):
        d = gate.decide(at(2026, 12, 8, 18), None, cfg(poll_minutes=15), 5, backoff=True)
        self.assertEqual((d.action, d.until), ("refresh", at(2026, 12, 8, 18, 15)))

    def test_refresh_wake_past_latest_start_sleeps_until_online(self):
        now = at(2026, 12, 9, 3, 59) + timedelta(seconds=30)  # wake at 04:00:30
        d = gate.decide(now, None, cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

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

    def test_missing_weekly_window_refreshes(self):
        now = at(2026, 12, 8, 18)
        d = gate.decide(now, fresh(now, five=5, five_reset=at(2026, 12, 8, 21)), cfg(), 5)
        self.assertEqual(d.action, "refresh")

    def test_missing_weekly_window_at_0430_sleeps_until_online(self):
        now = at(2026, 12, 9, 4, 30)
        d = gate.decide(now, fresh(now), cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 9, 9)))

    def test_five_hour_without_a_percentage_sleeps_until_reset(self):
        now = at(2026, 12, 8, 18)
        u = fresh(now, week=10, week_reset=at(2026, 12, 14))
        u["five_hour"] = {"resets_at": epoch(at(2026, 12, 8, 20))}
        d = gate.decide(now, u, cfg(), 5)
        self.assertEqual((d.action, d.until), ("sleep", at(2026, 12, 8, 20)))

    def test_poll_across_fall_back_is_fifteen_real_minutes(self):
        # 2026-11-01 01:50 CDT; 02:00 CDT falls back to 01:00 CST.
        now = datetime(2026, 11, 1, 6, 50, tzinfo=timezone.utc).astimezone(TZ)
        d = gate.decide(now, fresh(now, five=5, five_reset=now + timedelta(hours=2),
                                   week=5, week_reset=at(2026, 11, 2, 12)), cfg(), 5)
        self.assertEqual(d.action, "work")
        self.assertEqual(d.until.astimezone(timezone.utc), datetime(2026, 11, 1, 7, 5, tzinfo=timezone.utc))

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


class TestCheckCli(unittest.TestCase):
    def check(self, config_text):
        with tempfile.TemporaryDirectory() as d:
            mdir = gate.Path(d) / "m"
            mdir.mkdir()
            (mdir / "config.json").write_text(config_text)
            out = io.StringIO()
            env = {"MOONLIGHT_DIR": str(mdir), "MOONLIGHT_CACHE_DIR": str(gate.Path(d) / "c")}
            with mock.patch.dict(gate.os.environ, env), contextlib.redirect_stdout(out):
                rc = gate.main(["moonlight_gate.py", "check"])
        return rc, json.loads(out.getvalue())

    def test_malformed_config_answers_sleep_with_the_problem(self):
        rc, d = self.check("{not json")
        self.assertEqual((rc, d["action"]), (0, "sleep"))
        self.assertIn("not valid JSON", d["reason"])
        self.assertIsNotNone(d["until"])

    def test_unknown_tz_answers_sleep_with_the_problem(self):
        rc, d = self.check('{"tz": "Mars/Olympus"}')
        self.assertEqual((rc, d["action"]), (0, "sleep"))
        self.assertIn("unknown tz 'Mars/Olympus'", d["reason"])

    def test_bad_online_answers_sleep_with_the_problem(self):
        rc, d = self.check('{"online": "nine"}')
        self.assertEqual((rc, d["action"]), (0, "sleep"))
        self.assertIn("online", d["reason"])


class TestErrorDecision(unittest.TestCase):
    def detroit(self, y, mo, d, h, mi=0):
        return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo("America/Detroit"))

    def test_error_wake_past_latest_start_moves_to_next_online(self):
        now = self.detroit(2026, 12, 8, 3, 50)  # Tue; +15m is 04:05, after latest_start
        d = gate.error_decision(now, "config error: x")
        self.assertEqual((d.action, d.until), ("sleep", self.detroit(2026, 12, 8, 9)))

    def test_error_wake_in_work_hours_moves_to_offline(self):
        d = gate.error_decision(self.detroit(2026, 12, 8, 11), "config error: x")
        self.assertEqual(d.until, self.detroit(2026, 12, 8, 17))

    def test_error_wake_overnight_before_latest_start_stays(self):
        now = self.detroit(2026, 12, 8, 1)
        d = gate.error_decision(now, "config error: x")
        self.assertEqual(d.until, now + timedelta(minutes=15))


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

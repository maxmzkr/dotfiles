#!/usr/bin/env python3
"""The gate moonlight calls to decide: work, sleep, refresh or summary.

An unattended session spends the same subscription usage Max needs during the
day, so the answer comes from a script that can be tested rather than from the
model's reading of a clock. `decide` is pure; everything that touches the
filesystem or the wall clock lives in the CLI wrappers below it.

Three details carry most of the risk:
  * Every answer carries the time to wake, and every coordinator wake is an
    API call. A wake after a window's reset starts a new window, so a wake that
    would start one running into a work morning is moved to that morning's
    `online` (see `clamp_wake`), and a task whose window resets into the
    morning is stopped before the reset. `work` answers are not moved: a task
    is running then, and its poll has to land inside the window it is using.
  * All arithmetic on instants happens in UTC. Adding 5 hours to an aware
    datetime in a DST zone does wall-clock arithmetic, which is an hour off
    across a change; only "which local date and time is 09:00" uses the zone.
  * `sleep-until` loops on the wall clock in steps of at most 60s, because a
    single `sleep N` keeps counting through a suspend and overshoots.

Usage:
  moonlight_gate.py check [--backoff]
  moonlight_gate.py sleep-until <iso8601>
"""
import json
import math
import os
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
WINDOW = timedelta(hours=5)
WEEK = timedelta(days=7)
# How long the coordinator gives a task between asking it to stop and `claude stop`.
STOP_GRACE = timedelta(minutes=5)
REFRESH_WAIT = timedelta(minutes=1)
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class Config:
    tz: str = "America/Detroit"
    offline: str = "17:00"
    online: str = "09:00"
    weekend: list = field(default_factory=lambda: ["sat", "sun"])
    bq_nightly_usd: float = 10
    slot_hour_usd: float = 0.06
    ondemand_tib_usd: float = 6.25
    poll_minutes: int = 15
    stall_minutes: int = 30
    context_restart_pct: int = 60
    # Nights starting on these days don't run (from that day's offline to the
    # next other day's online), and their hours add nothing to the weekly pace.
    rest_days: list = field(default_factory=lambda: ["fri", "sat"])
    # Weekly % kept unused at all times, for Max to use on a page.
    weekly_reserve_pct: float = 10


@dataclass
class Decision:
    action: Literal["work", "sleep", "refresh", "summary"]
    until: datetime | None
    reason: str


def moonlight_dir() -> Path:
    return Path(os.environ.get("MOONLIGHT_DIR") or "~/notes/moonlight").expanduser()


def cache_dir() -> Path:
    return Path(os.environ.get("MOONLIGHT_CACHE_DIR") or "~/.cache/claude").expanduser()


class ConfigError(ValueError):
    pass


def load_config(path: Path) -> Config:
    """Missing file or missing keys take defaults; unknown keys are ignored.

    Raises ConfigError naming the problem for a file that is not a JSON object,
    an unknown tz, or a value of the wrong shape.
    """
    try:
        raw = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raw = {}
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} is not a JSON object")
    known = {k: v for k, v in raw.items() if k in Config.__dataclass_fields__}
    cfg = Config(**known)
    try:
        ZoneInfo(cfg.tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as e:
        raise ConfigError(f"{path}: unknown tz {cfg.tz!r}") from e
    for key in ("offline", "online"):
        try:
            h, m = _hm(getattr(cfg, key))
            if not (0 <= h < 24 and 0 <= m < 60):
                raise ValueError
        except (ValueError, AttributeError, TypeError) as e:
            raise ConfigError(f"{path}: {key} must be \"HH:MM\", got {getattr(cfg, key)!r}") from e
    if not isinstance(cfg.weekend, list) or not set(DAY_NAMES) - set(cfg.weekend):
        raise ConfigError(f"{path}: weekend must be a list of day names leaving a work day")
    if not isinstance(cfg.rest_days, list) or not set(cfg.rest_days) <= set(DAY_NAMES) \
            or not set(DAY_NAMES) - set(cfg.rest_days):
        raise ConfigError(f"{path}: rest_days must be a list of day names leaving a day that runs")
    r = cfg.weekly_reserve_pct
    if not isinstance(r, (int, float)) or isinstance(r, bool) or not 0 <= r < 100:
        raise ConfigError(f"{path}: weekly_reserve_pct must be a number from 0 to below 100, got {r!r}")
    for key in ("poll_minutes", "stall_minutes", "context_restart_pct"):
        v = getattr(cfg, key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            raise ConfigError(f"{path}: {key} must be a positive number, got {v!r}")
    return cfg


# --- clock helpers ---------------------------------------------------------

def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


def _at_local(day, hhmm: str, tz: ZoneInfo) -> datetime:
    h, m = _hm(hhmm)
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def _is_weekend(day, cfg: Config) -> bool:
    return DAY_NAMES[day.weekday()] in cfg.weekend


def _next_online(now: datetime, cfg: Config, tz: ZoneInfo) -> datetime:
    """First `online` instant after now on a non-weekend local date."""
    day = now.astimezone(tz).date()
    for _ in range(10):
        cand = _at_local(day, cfg.online, tz)
        if cand.astimezone(UTC) > now.astimezone(UTC) and not _is_weekend(day, cfg):
            return cand
        day += timedelta(days=1)
    raise ValueError("no non-weekend day in config")


def _is_work_time(now: datetime, cfg: Config, tz: ZoneInfo) -> bool:
    local = now.astimezone(tz)
    if _is_weekend(local.date(), cfg):
        return False
    return _at_local(local.date(), cfg.online, tz) <= local < _at_local(local.date(), cfg.offline, tz)


def _is_rest_day(day, cfg: Config) -> bool:
    return DAY_NAMES[day.weekday()] in cfg.rest_days


def _counted_spans(start: datetime, end: datetime, cfg: Config, tz: ZoneInfo):
    """UTC (from, to) spans of [start, end) on local dates that are not rest days."""
    start_u, end_u = start.astimezone(UTC), end.astimezone(UTC)
    day = start.astimezone(tz).date()
    while True:
        day_u = _at_local(day, "00:00", tz).astimezone(UTC)
        next_u = _at_local(day + timedelta(days=1), "00:00", tz).astimezone(UTC)
        if day_u >= end_u:
            return
        lo, hi = max(day_u, start_u), min(next_u, end_u)
        if lo < hi and not _is_rest_day(day, cfg):
            yield lo, hi
        day += timedelta(days=1)


def _counted_seconds(start: datetime, end: datetime, cfg: Config, tz: ZoneInfo) -> float:
    return sum((hi - lo).total_seconds() for lo, hi in _counted_spans(start, end, cfg, tz))


def _counted_instant(start: datetime, seconds: float, cfg: Config, tz: ZoneInfo) -> datetime:
    """First instant after `start` with `seconds` of counted time behind it."""
    left = seconds
    for lo, hi in _counted_spans(start, start + 2 * WEEK, cfg, tz):
        span = (hi - lo).total_seconds()
        if left <= span:
            return lo + timedelta(seconds=round(left))
        left -= span
    raise ValueError("counted time does not reach the target within two weeks")


def _rest_intervals(start: datetime, end: datetime, cfg: Config, tz: ZoneInfo):
    """Rest intervals (local datetimes) that overlap [start, end), oldest first.

    One interval runs from the offline of the first rest day in a run of rest
    days to the online of the first day after the run.
    """
    day = start.astimezone(tz).date() - timedelta(days=7)
    last = end.astimezone(tz).date()
    while day <= last:
        if _is_rest_day(day, cfg) and not _is_rest_day(day - timedelta(days=1), cfg):
            e = day + timedelta(days=1)
            while _is_rest_day(e, cfg):
                e += timedelta(days=1)
            lo, hi = _at_local(day, cfg.offline, tz), _at_local(e, cfg.online, tz)
            if hi > start and lo < end:
                yield lo, hi
        day += timedelta(days=1)


def _from_epoch(s: float, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(s, tz)


def clamp_wake(wake: datetime, five_reset: float | None, cfg: Config, tz: ZoneInfo) -> datetime:
    """Move a coordinator wake that would cost the work day.

    A wake at or after the 5-hour reset (or with no known window) starts a new
    window, so one that lands within 5h before a work-morning `online` moves to
    that `online`. A wake inside work hours moves to that day's `offline`. A
    wake exactly at `online` stays: that is the morning-summary turn, and Max's
    first message would start that window anyway.
    """
    wake_u = wake.astimezone(UTC)
    online = _next_online(wake - timedelta(microseconds=1), cfg, tz)  # first online >= wake
    online_u = online.astimezone(UTC)
    if wake_u == online_u:
        return wake
    starts_window = five_reset is None or wake_u.timestamp() >= five_reset
    if starts_window and wake_u > online_u - WINDOW:
        return online
    if _is_work_time(wake, cfg, tz):
        return _at_local(wake.astimezone(tz).date(), cfg.offline, tz)
    return wake


# --- the decision ----------------------------------------------------------

def decide(now: datetime, usage: dict | None, cfg: Config, r: float,
           night_ran: bool = False, backoff: bool = False) -> Decision:
    """First matching rule wins; `until` is when the coordinator should wake.

    Sleep and refresh wakes go through `clamp_wake`. A `work` wake is the next
    poll, pulled earlier when the task has to be stopped before a reset.
    """
    tz = ZoneInfo(cfg.tz)
    now = now.astimezone(tz)
    now_u = now.astimezone(UTC)
    usage = usage or {}
    poll = timedelta(minutes=cfg.poll_minutes)
    week = usage.get("seven_day")

    # The weekly reserve, less what one poll and the stop grace can overshoot it
    # by: a task spending a whole 40% window's share (0.4 * r) in an hour.
    reserve = cfg.weekly_reserve_pct
    stop_at = 100 - reserve - 0.4 * r * ((poll + STOP_GRACE) / timedelta(hours=1))

    # The last rest of the week ends early enough to spend what's left down to
    # the reserve before the reset, in 40% windows, with one window to spare.
    reset = _from_epoch(week["resets_at"], tz) if week and week.get("resets_at") else None
    last_rest = final_start = None
    if reset is not None:
        for lo, hi in _rest_intervals(reset - WEEK, reset, cfg, tz):
            last_rest = (lo, hi)
        need = max(stop_at - week.get("used_percentage", 100), 0)
        want = reset - (math.ceil(need / (0.4 * r)) + 1) * WINDOW
        if last_rest is not None:
            final_start = min(max(last_rest[0], want), last_rest[1], reset)

    def rest_end(t: datetime) -> datetime | None:
        """Where the rest period holding `t` ends, or None outside one."""
        for lo, hi in _rest_intervals(t, t + timedelta(seconds=1), cfg, tz):
            end = final_start if (lo, hi) == last_rest else hi
            if lo <= t < end:
                return end
        return None

    # 1. Off-hours only.
    if _is_work_time(now, cfg, tz):
        online_today = _at_local(now.date(), cfg.online, tz)
        if night_ran and now_u - online_today.astimezone(UTC) <= timedelta(minutes=10):
            return Decision("summary", None, "first minutes of the work day after a night that ran")
        offline = _at_local(now.date(), cfg.offline, tz)
        return Decision("sleep", rest_end(offline) or offline, "work hours")

    # 1b. Rest nights don't run.
    if (end := rest_end(now)) is not None:
        return Decision("sleep", end, "rest night")

    next_online = _next_online(now, cfg, tz)
    latest_start = next_online.astimezone(UTC) - WINDOW
    five = usage.get("five_hour") or {}
    five_reset = five.get("resets_at")
    window_open = five_reset is not None and five_reset > now_u.timestamp()
    # With no window open, this turn's own API call has just started one.
    start_blocked = not window_open and now_u > latest_start

    def sleep(until: datetime, reason: str) -> Decision:
        wake = clamp_wake(until, five_reset, cfg, tz)
        return Decision("sleep", rest_end(wake) or wake, reason)

    # 2. A task still calling after the reset would start a window into the
    # work morning. Stop it while one poll plus the stop grace still fits.
    stop_by = None
    if window_open:
        reset_u = datetime.fromtimestamp(five_reset, UTC)
        if reset_u + poll + STOP_GRACE > latest_start:
            stop_by = reset_u - poll - STOP_GRACE
            if now_u >= stop_by:
                return Decision("sleep", next_online,
                                "the 5-hour window resets too close to the work morning to start another")

    # 2b. A window that resets after the next `online` is Max's work-morning
    # window (his own session opened it): spending it costs his day.
    if window_open and five_reset > next_online.astimezone(UTC).timestamp():
        return Decision("sleep", next_online, "the open 5-hour window runs into the work morning")

    # 3. Missing, stale or lapsed data: take one cheap turn and re-check.
    observed = usage.get("observed_at")
    week_lapsed = bool(week) and week.get("resets_at", 0) <= now_u.timestamp()
    stale = observed is None or now_u.timestamp() - observed > poll.total_seconds()
    if stale or week_lapsed or not week:
        if start_blocked:
            return Decision("sleep", next_online, "stale usage, and a refresh would start a window into the work morning")
        wait = poll if backoff else REFRESH_WAIT
        want = (now_u + wait).astimezone(tz)
        until = clamp_wake(want, five_reset, cfg, tz)
        if until != want:
            return Decision("sleep", until, "stale usage, and the refresh wake would start a window into the work morning")
        return Decision("refresh", until, "usage missing, stale or lapsed" if week else "no weekly figure reported")

    # 4. 5-hour window budget.
    if window_open and five.get("used_percentage", 100) >= 40:
        return sleep(_from_epoch(five_reset, tz), "5-hour window at or over 40%")

    # 5. Weekly reserve and pace. Until the last rest ends, the line rises over
    # the week's counted (non-rest) hours to 100 - reserve at the reset and stays
    # flat on rest days. After it, only the reserve holds.
    used = week.get("used_percentage", 100)
    if used >= stop_at:
        return sleep(reset, "weekly usage at the reserve")
    if final_start is None or now < final_start:
        week_start = reset.astimezone(UTC) - WEEK
        total = _counted_seconds(week_start, reset, cfg, tz)
        elapsed = _counted_seconds(week_start, now_u, cfg, tz)
        cap = 100 - reserve
        if used > cap * elapsed / total:
            target = used / cap * total
            wake = final_start if final_start is not None else reset
            if target < total:
                wake = min(wake, _counted_instant(week_start, target, cfg, tz).astimezone(tz))
            return sleep(wake, "weekly usage over pace")

    # 6. Do not start a window that runs into a work morning.
    if start_blocked:
        return Decision("sleep", next_online, "a new window would run past the next online time")

    until = now_u + poll
    if stop_by is not None:
        until = min(until, stop_by)
    return Decision("work", until.astimezone(tz), "within budget")


def measure_r(history: list[dict]) -> float | None:
    """Median weekly % per full 5-hour window over consecutive rising pairs."""
    ratios = []
    for a, b in zip(history, history[1:]):
        fa, fb = a.get("five_hour"), b.get("five_hour")
        wa, wb = a.get("seven_day"), b.get("seven_day")
        if not (fa and fb and wa and wb) or fa.get("resets_at") != fb.get("resets_at"):
            continue
        try:
            d5 = fb["used_percentage"] - fa["used_percentage"]
            d7 = wb["used_percentage"] - wa["used_percentage"]
        except (KeyError, TypeError):
            continue
        if d5 > 0 and d7 > 0:
            ratios.append(d7 / d5 * 100)
    if len(ratios) < 3:
        return None
    return statistics.median(ratios)


# --- CLI -------------------------------------------------------------------

def sleep_until(target_epoch: float) -> None:
    while True:
        remaining = target_epoch - time.time()
        if remaining <= 0:
            return
        time.sleep(min(60, remaining))


def night_ran(now: datetime, mdir: Path) -> bool:
    day = now.date().isoformat()
    return (mdir / "mornings" / f"{day}.md").exists() and not (mdir / "mornings" / f"{day}.printed").exists()


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _read_history(path: Path) -> list[dict]:
    out = []
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def _print_decision(d: Decision) -> None:
    print(json.dumps({"action": d.action, "until": d.until.isoformat() if d.until else None,
                      "reason": d.reason}))


def error_decision(now: datetime, reason: str) -> Decision:
    """The sleep answered for a broken config: the default schedule's clamp still applies."""
    cfg = Config()
    tz = ZoneInfo(cfg.tz)
    until = clamp_wake(now.astimezone(tz) + timedelta(minutes=cfg.poll_minutes), None, cfg, tz)
    return Decision("sleep", until, reason)


def cmd_check(backoff: bool = False) -> int:
    try:
        cfg = load_config(moonlight_dir() / "config.json")
    except ConfigError as e:
        # A traceback reads as a crash; a decision keeps the loop alive until Max fixes it.
        _print_decision(error_decision(datetime.now(UTC), f"config error: {e}"))
        return 0
    cache = cache_dir()
    usage = _read_json(cache / "usage.json")
    history_path = cache / "usage-history.jsonl"
    history = _read_history(history_path)
    if usage and (not history or history[-1] != usage):
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with history_path.open("a") as f:
            f.write(json.dumps(usage) + "\n")
        history.append(usage)
    now = datetime.now(ZoneInfo(cfg.tz))
    if not isinstance(usage, dict):
        usage = None
    d = decide(now, usage, cfg, measure_r(history) or 5, night_ran(now, moonlight_dir()), backoff)
    _print_decision(d)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) in (2, 3) and argv[1] == "check" and argv[2:] in ([], ["--backoff"]):
        return cmd_check(backoff=len(argv) == 3)
    if len(argv) == 3 and argv[1] == "sleep-until":
        target = datetime.fromisoformat(argv[2])
        if target.tzinfo is None:
            target = target.astimezone()
        sleep_until(target.timestamp())
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

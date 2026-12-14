#!/usr/bin/env python3
"""The gate moonlight calls to decide: work, sleep, refresh or summary.

An unattended session spends the same subscription usage Max needs during the
day, so the answer comes from a script that can be tested rather than from the
model's reading of a clock. `decide` is pure; everything that touches the
filesystem or the wall clock lives in the CLI wrappers below it.

Two details carry most of the risk:
  * All arithmetic on instants happens in UTC. Adding 5 hours to an aware
    datetime in a DST zone does wall-clock arithmetic, which is an hour off
    across a change; only "which local date and time is 09:00" uses the zone.
  * `sleep-until` loops on the wall clock in steps of at most 60s, because a
    single `sleep N` keeps counting through a suspend and overshoots.

Usage:
  moonlight_gate.py check
  moonlight_gate.py sleep-until <iso8601>
"""
import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

UTC = timezone.utc
WINDOW = timedelta(hours=5)
WEEK = timedelta(days=7)
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class Config:
    tz: str = "America/Chicago"
    offline: str = "17:00"
    online: str = "09:00"
    weekend: list = field(default_factory=lambda: ["sat", "sun"])
    bq_nightly_usd: float = 10
    slot_hour_usd: float = 0.06
    ondemand_tib_usd: float = 6.25
    poll_minutes: int = 15
    stall_minutes: int = 30
    context_restart_pct: int = 60


@dataclass
class Decision:
    action: Literal["work", "sleep", "refresh", "summary"]
    until: datetime | None
    reason: str


def moonlight_dir() -> Path:
    return Path(os.environ.get("MOONLIGHT_DIR") or "~/notes/moonlight").expanduser()


def cache_dir() -> Path:
    return Path(os.environ.get("MOONLIGHT_CACHE_DIR") or "~/.cache/claude").expanduser()


def load_config(path: Path) -> Config:
    """Missing file or missing keys take defaults; unknown keys are ignored."""
    try:
        raw = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raw = {}
    known = {k: v for k, v in raw.items() if k in Config.__dataclass_fields__}
    return Config(**known)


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


def _from_epoch(s: float, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(s, tz)


# --- the decision ----------------------------------------------------------

def decide(now: datetime, usage: dict | None, cfg: Config, r: float,
           night_ran: bool = False) -> Decision:
    """First matching rule wins; `until` is the earliest time the answer could change."""
    tz = ZoneInfo(cfg.tz)
    now = now.astimezone(tz)
    now_u = now.astimezone(UTC)
    usage = usage or {}

    # 1. Off-hours only.
    if _is_work_time(now, cfg, tz):
        online_today = _at_local(now.date(), cfg.online, tz)
        if night_ran and now_u - online_today.astimezone(UTC) <= timedelta(minutes=10):
            return Decision("summary", None, "first minutes of the work day after a night that ran")
        return Decision("sleep", _at_local(now.date(), cfg.offline, tz), "work hours")

    next_online = _next_online(now, cfg, tz)
    five = usage.get("five_hour")
    week = usage.get("seven_day")
    window_open = bool(five) and five.get("resets_at", 0) > now_u.timestamp()
    # Starting a window now must not run into the next work morning.
    start_blocked = not window_open and now_u + WINDOW > next_online.astimezone(UTC)

    # 2. Missing, stale or lapsed data: take one cheap turn and re-check.
    observed = usage.get("observed_at")
    poll = timedelta(minutes=cfg.poll_minutes)
    week_lapsed = bool(week) and week.get("resets_at", 0) <= now_u.timestamp()
    if observed is None or now_u.timestamp() - observed > poll.total_seconds() or week_lapsed:
        if start_blocked:
            return Decision("sleep", next_online, "stale usage, and a refresh would start a window into the work morning")
        return Decision("refresh", None, "usage missing, stale or lapsed")
    if not week:
        # Fresh data that still has no weekly window: a refresh would not help.
        return Decision("sleep", _from_epoch(observed, tz) + poll, "no weekly figure reported")

    # 3. 5-hour window budget.
    if window_open and five["used_percentage"] >= 40:
        return Decision("sleep", _from_epoch(five["resets_at"], tz), "5-hour window at or over 40%")

    # 4. Weekly pace, or the floor in the last day.
    reset = _from_epoch(week["resets_at"], tz)
    used = week["used_percentage"]
    if reset.astimezone(UTC) - now_u <= timedelta(hours=24):
        if used >= 100 - 0.4 * r:
            return Decision("sleep", reset, "weekly usage at the end-of-week floor")
    else:
        week_start = reset.astimezone(UTC) - WEEK
        elapsed = now_u - week_start
        if used > 100 * elapsed / WEEK:
            catch_up = (week_start + used / 100 * WEEK).astimezone(tz)
            return Decision("sleep", catch_up, "weekly usage over pace")

    # 5. Do not start a window that runs into a work morning.
    if start_blocked:
        return Decision("sleep", next_online, "a new window would run past the next online time")

    return Decision("work", None, "within budget")


def measure_r(history: list[dict]) -> float | None:
    """Median weekly % per full 5-hour window over consecutive rising pairs."""
    ratios = []
    for a, b in zip(history, history[1:]):
        fa, fb = a.get("five_hour"), b.get("five_hour")
        wa, wb = a.get("seven_day"), b.get("seven_day")
        if not (fa and fb and wa and wb) or fa.get("resets_at") != fb.get("resets_at"):
            continue
        d5 = fb["used_percentage"] - fa["used_percentage"]
        d7 = wb["used_percentage"] - wa["used_percentage"]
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


def cmd_check() -> int:
    cfg = load_config(moonlight_dir() / "config.json")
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
    d = decide(now, usage, cfg, measure_r(history) or 5, night_ran(now, moonlight_dir()))
    print(json.dumps({"action": d.action, "until": d.until.isoformat() if d.until else None,
                      "reason": d.reason}))
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "check":
        return cmd_check()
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

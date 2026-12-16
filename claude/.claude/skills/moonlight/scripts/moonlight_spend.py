#!/usr/bin/env python3
"""BigQuery spend ledger for unattended moonlight sessions.

  moonlight_spend.py record <project>:<location>.<job_id>
  moonlight_spend.py allow <estimated_usd>      exit 3 if over the nightly budget
  moonlight_spend.py estimate <dry-run-bytes>   on-demand dollars, the pre-query proxy

The ledger is <MOONLIGHT_DIR>/spend/<night-date>.json, where night-date is the
date of the `offline` that started the night, so 03:00 belongs to the evening before.
"""
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from moonlight_gate import Config, load_config, moonlight_dir


def job_cost_usd(total_slot_ms: int, total_bytes_billed: int, reservation: bool, cfg: Config) -> float:
    if reservation:
        return total_slot_ms / 3.6e6 * cfg.slot_hour_usd
    return total_bytes_billed / 2**40 * cfg.ondemand_tib_usd


def night_date(now: datetime, cfg: Config) -> date:
    """Before `online` local time the night began on the previous day."""
    local = now.astimezone(ZoneInfo(cfg.tz))
    h, m = (int(x) for x in cfg.online.split(":"))
    if (local.hour, local.minute) < (h, m):
        return local.date() - timedelta(days=1)
    return local.date()


def _ledger_path(now: datetime, cfg: Config) -> Path:
    return moonlight_dir() / "spend" / f"{night_date(now, cfg)}.json"


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {"total_usd": 0.0, "jobs": []}


def parse_ref(ref: str) -> tuple[str, str, str]:
    try:
        project, rest = ref.split(":", 1)
        location, job_id = rest.split(".", 1)
    except ValueError:
        raise ValueError(f"bad job ref {ref!r}, want <project>:<location>.<job_id>") from None
    if not (project and location and job_id):
        raise ValueError(f"bad job ref {ref!r}, want <project>:<location>.<job_id>")
    return project, location, job_id


def bq_show(ref: str) -> dict:
    project, location, job_id = parse_ref(ref)
    out = subprocess.run(
        ["bq", "show", "--format=json", "-j", f"--project_id={project}",
         f"--location={location}", job_id],
        check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def record(ref: str, fetch_job, cfg: Config, now: datetime) -> tuple[float, float]:
    """Returns (this job's cost, new nightly total)."""
    job = fetch_job(ref)
    stats = job.get("statistics", {})
    reservation = bool(stats.get("reservation_id")
                       or (job.get("configuration") or {}).get("reservation")
                       or stats.get("reservation_usage") or stats.get("reservationId"))
    slot_ms = int(stats.get("totalSlotMs") or 0)
    nbytes = int((stats.get("query") or {}).get("totalBytesBilled") or 0)
    # Load, copy and extract jobs on BigQuery's shared default-pipeline pool are not billed.
    if stats.get("reservation_id") == "default-pipeline":
        usd = 0.0
    else:
        usd = job_cost_usd(slot_ms, nbytes, reservation, cfg)
    project, _, job_id = parse_ref(ref)
    path = _ledger_path(now, cfg)
    ledger = _load(path)
    ledger["jobs"].append({"job_id": job_id, "project": project, "usd": usd,
                           "slot_ms": slot_ms, "bytes": nbytes})
    ledger["total_usd"] = sum(j["usd"] for j in ledger["jobs"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=2))
    tmp.replace(path)
    return usd, ledger["total_usd"]


def allow(est_usd: float, cfg: Config, now: datetime) -> tuple[int, float]:
    """Returns (exit code, remaining budget before this estimate)."""
    remaining = cfg.bq_nightly_usd - _load(_ledger_path(now, cfg))["total_usd"]
    return (0 if est_usd <= remaining else 3), remaining


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("record", "allow", "estimate"):
        print(__doc__, file=sys.stderr)
        return 2
    cfg = load_config(moonlight_dir() / "config.json")
    now = datetime.now(ZoneInfo(cfg.tz))
    cmd, arg = argv[1], argv[2]
    try:
        if cmd == "estimate":
            print(f"{int(arg) / 2**40 * cfg.ondemand_tib_usd:.4f}")
            return 0
        if cmd == "record":
            parse_ref(arg)
            usd, total = record(arg, bq_show, cfg, now)
            print(f"cost ${usd:.6f}  night total ${total:.6f}")
            return 0
        est = float(arg)
    except ValueError as e:
        print(f"usage error: {e}", file=sys.stderr)
        return 2
    code, remaining = allow(est, cfg, now)
    if code:
        print(f"over budget: ${remaining:.2f} remaining of ${cfg.bq_nightly_usd}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))

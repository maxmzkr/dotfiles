#!/usr/bin/env python3
"""Stop hook that keeps a moonlight task session working its leads.

A moonlight session is a background Claude working one markdown task file,
unattended. Left alone it ends its turn the first time it has something to say,
usually with leads still open or a finding nobody measured, and the usage budget
that was meant to buy the investigation goes unspent. This hook refuses the stop
while the task file's `## Leads` has an open lead (not tagged `needs-max`) or
`## Findings` has an `unmeasured` line, and tells the session which to take next.

It is registered globally, so it must be inert everywhere else: a session is a
moonlight session only if MOONLIGHT_TASK names its task (inherited by
`claude --bg` and by its hooks). Any unexpected exception allows the stop; a
bug here must never trap or break a session.

MOONLIGHT_TASK is inherited by every process a moonlight session starts, so a
nested `claude -p` run from its Bash is held to the same task file.

Escapes, so a session can never be trapped: a missing task file allows; a
`tasks/<slug>.stop` file allows once and is deleted; and three consecutive
blocks with the task file's content unchanged allow and append a `stalled`
line to the task's `## Log`, so the coordinator reviews instead of the session
burning usage in a loop.
"""
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

MAX_BLOCKS = 3
STALLED = "stalled: no progress after 3 continues"
NO_LEADS = "add a ## Leads checklist to the task file"

ITEM = re.compile(r"^\s*[-*]\s+\[([ xX-])\]\s*(.*)$")
STATES = {" ": "open", "x": "done", "X": "done", "-": "dead"}


@dataclass
class Lead:
    state: Literal["open", "done", "dead"]
    text: str
    needs_max: bool


def _section(task_md: str, name: str) -> Optional[list]:
    """Lines under `## name`, up to the next `## ` heading; None if absent."""
    lines = task_md.splitlines()
    for i, line in enumerate(lines):
        if re.match(rf"^##\s+{re.escape(name)}\s*$", line):
            body = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return body
    return None


def parse_leads(task_md: str) -> Optional[list]:
    body = _section(task_md, "Leads")
    if body is None:
        return None
    leads = []
    for line in body:
        m = ITEM.match(line)
        if m:
            text = m.group(2).strip()
            leads.append(Lead(STATES[m.group(1)], text, bool(re.search(r"\bneeds-max\b", text))))
    return leads


def unmeasured(task_md: str) -> list:
    body = _section(task_md, "Findings") or []
    return [re.sub(r"^[-*]\s+", "", ln.strip()) for ln in body if re.search(r"\bunmeasured\b", ln)]


def content_hash(task_md: str) -> str:
    return hashlib.sha256(task_md.encode()).hexdigest()


def decide(task_md, stop_requested: bool, prior: dict):
    """Return (block reason or None, new state). State has "stalled": True when
    the no-progress rule fired, so the caller can log it."""
    if task_md is None or stop_requested:
        return None, {"hash": "", "blocks": 0}
    h = content_hash(task_md)
    same = prior.get("hash") == h
    blocks = prior.get("blocks", 0) if same else 0
    if blocks >= MAX_BLOCKS:
        return None, {"hash": "", "blocks": 0, "stalled": True}

    reason = None
    leads = parse_leads(task_md)
    if leads is None:
        reason = NO_LEADS
    else:
        open_leads = [ld for ld in leads if ld.state == "open" and not ld.needs_max]
        if open_leads:
            reason = f"continue with: {open_leads[0].text}"
        else:
            un = unmeasured(task_md)
            if un:
                reason = f"continue with: {un[0]}"
    if reason is None:
        return None, {"hash": "", "blocks": 0}
    return reason, {"hash": h, "blocks": blocks + 1}


def append_log(path: Path, line: str) -> None:
    lines = path.read_text().splitlines()
    for i, ln in enumerate(lines):
        if re.match(r"^##\s+Log\s*$", ln):
            end = len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("## "):
                    end = j
                    break
            while end > i + 1 and not lines[end - 1].strip():
                end -= 1
            lines.insert(end, f"- {line}")
            break
    else:
        lines += ["", "## Log", f"- {line}"]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    try:
        sys.stdin.read()
        slug = os.environ.get("MOONLIGHT_TASK", "")
        if not slug or "/" in slug or slug.startswith("."):
            return
        root = Path(os.environ.get("MOONLIGHT_DIR") or Path.home() / "notes" / "moonlight")
        task = root / "tasks" / f"{slug}.md"
        stop = root / "tasks" / f"{slug}.stop"
        state_path = root / "tasks" / f"{slug}.hookstate.json"
        if not task.is_file():
            return
        stop_requested = stop.exists()
        if stop_requested:
            stop.unlink()
        try:
            prior = json.loads(state_path.read_text())
            if not isinstance(prior, dict):
                prior = {}
        except (OSError, ValueError):
            prior = {}
        reason, new = decide(task.read_text(), stop_requested, prior)
        if new.pop("stalled", False):
            append_log(task, STALLED)
        state_path.write_text(json.dumps(new))
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        return


if __name__ == "__main__":
    main()

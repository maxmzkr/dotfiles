#!/usr/bin/env python3
"""Stop hook that keeps a moonlight task session working its leads.

A moonlight session is a background Claude working one markdown task file,
unattended. Left alone it ends its turn the first time it has something to say,
usually with leads still open or a finding nobody measured, and the usage budget
that was meant to buy the investigation goes unspent. This hook refuses the stop
while the task file's `## Leads` has an open lead (not tagged `needs-max`) or
`## Findings` has an `unmeasured` line, and tells the session which to take next.

It is registered globally, so it must be inert everywhere else. A session is
held to a task only if MOONLIGHT_TASK names the task AND the session's own
`session_id` (from the hook input) is listed under the task file's `## Sessions`,
which the launcher writes. The env var alone is not enough: `claude --bg`
starts sessions from a pre-spawned host that carries the previous launch's
environment, so an unrelated background session can inherit MOONLIGHT_TASK. An
unlisted session is allowed silently and touches nothing: not the hook state,
not the `.stop` file, not the Log. The same rule covers the few seconds after
launch before the launcher records the id, and means a nested `claude -p` run
from a moonlight session's Bash is no longer held to the task. Any unexpected
exception allows the stop; a bug here must never trap or break a session.

Escapes, so a session can never be trapped: a missing task file allows; a
`tasks/<slug>.stop` file allows every stop while it exists (the launcher clears
it at the next launch, so a session that ends a turn more than once while being
stopped is never re-held); and three consecutive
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

UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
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


def listed_sessions(task_md: str) -> set:
    body = _section(task_md, "Sessions") or []
    return {u.lower() for u in UUID.findall("\n".join(body))}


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
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            payload = {}
        session_id = payload.get("session_id") if isinstance(payload, dict) else None
        if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
            return
        session_id = session_id.lower()
        slug = os.environ.get("MOONLIGHT_TASK", "")
        if not slug or "/" in slug or slug.startswith("."):
            return
        root = Path(os.environ.get("MOONLIGHT_DIR") or Path.home() / "notes" / "moonlight")
        task = root / "tasks" / f"{slug}.md"
        stop = root / "tasks" / f"{slug}.stop"
        state_path = root / "tasks" / f"{slug}.hookstate.json"
        if not task.is_file():
            return
        task_md = task.read_text()
        if session_id not in listed_sessions(task_md):
            return
        stop_requested = stop.exists()
        try:
            prior = json.loads(state_path.read_text())
            if not isinstance(prior, dict) or prior.get("session") != session_id:
                prior = {}
        except (OSError, ValueError):
            prior = {}
        reason, new = decide(task_md, stop_requested, prior)
        if new.pop("stalled", False):
            append_log(task, STALLED)
        state_path.write_text(json.dumps({**new, "session": session_id}))
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        return


if __name__ == "__main__":
    main()

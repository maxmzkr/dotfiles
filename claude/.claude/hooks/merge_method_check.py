#!/usr/bin/env python3
"""PreToolUse guard that makes a non-rebase PR merge a deliberate choice.

Max merges with rebase. A squash merge is not wrong in itself, so unlike
`commit_trailer_check.py` this hook only asks once: the first `gh pr merge` (or
GitHub MCP merge) that would not rebase is denied with the reason, and running
the identical command again goes through. Changing the command to `--rebase` is
the expected response; repeating it unchanged is the escape hatch for a merge
Max actually asked to squash.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
from pathlib import Path

REBASE_FLAGS = frozenset({"--rebase", "-r"})
OTHER_METHOD_FLAGS = frozenset({"--squash", "-s", "--merge", "-m"})
# Turning auto-merge off names no method and merges nothing.
NON_MERGE_FLAGS = frozenset({"--disable-auto"})

MCP_MERGE_TOOL_RE = re.compile(r"^mcp__.*__merge_pull_request$")

SEGMENT_RE = re.compile(r"[\n;&|()`]+")
MAX_COMMAND_CHARS = 100_000

STATE_DIR = Path.home() / ".cache" / "claude" / "merge-method-check"


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _merge_args(segment: str) -> list[str] | None:
    """The arguments after `gh pr merge`, or None if the segment isn't one."""
    tokens = _tokens(segment)
    for i, tok in enumerate(tokens):
        if (tok == "gh" or tok.endswith("/gh")) and tokens[i + 1:i + 3] == ["pr", "merge"]:
            return tokens[i + 3:]
    return None


def bash_violation(command: str) -> str | None:
    if len(command) > MAX_COMMAND_CHARS:
        return None
    for segment in SEGMENT_RE.split(command):
        args = _merge_args(segment)
        if args is None or NON_MERGE_FLAGS.intersection(args):
            continue
        if REBASE_FLAGS.intersection(args):
            continue
        used = sorted(OTHER_METHOD_FLAGS.intersection(args))
        return f"`{' '.join(used)}`" if used else "no merge method"
    return None


def mcp_violation(tool_input: dict) -> str | None:
    method = tool_input.get("merge_method")
    if method == "rebase":
        return None
    # GitHub's API merges with a merge commit when no method is given.
    return f"merge_method={method!r}" if method else "no merge_method (GitHub defaults to a merge commit)"


def violation(tool_name, tool_input) -> str | None:
    # The payload crosses a process boundary, so the types are advisory.
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return None
    if MCP_MERGE_TOOL_RE.match(tool_name):
        return mcp_violation(tool_input)
    if tool_name != "Bash":
        return None
    command = tool_input.get("command")
    if not isinstance(command, str):
        return None
    return bash_violation(command)


def attempt_key(tool_name: str, tool_input: dict) -> str:
    # Only what decides the merge: a Bash call's description can change between
    # the denied attempt and its retry.
    what = tool_input.get("command") if tool_name == "Bash" else tool_input
    raw = json.dumps([tool_name, what], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _state_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "unknown")
    return STATE_DIR / f"{safe}.json"


def _load(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text())
        return [k for k in data if isinstance(k, str)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(path: Path, keys: list[str]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(keys[-50:]))
    except OSError:
        pass


def denial(what: str) -> str:
    return (
        f"This PR merge would not rebase ({what}). Max merges with rebase: use "
        "`gh pr merge <n> --rebase` (or merge_method=\"rebase\" for the MCP tool).\n\n"
        "If Max explicitly asked for this method, run the identical command again "
        "and it will go through. This check asks once; it does not block."
    )


def decide(tool_name, tool_input, session_id: str) -> str | None:
    """The denial message, or None to let the call through."""
    what = violation(tool_name, tool_input)
    if what is None:
        return None
    path = _state_path(session_id)
    seen = _load(path)
    key = attempt_key(tool_name, tool_input)
    if key in seen:
        seen.remove(key)
        _save(path, seen)
        return None
    _save(path, seen + [key])
    return denial(what)


def main() -> int:
    if os.environ.get("MERGE_METHOD_CHECK") == "off":
        return 0
    try:
        payload = json.loads(sys.stdin.read())
        message = decide(payload.get("tool_name"), payload.get("tool_input") or {},
                         payload.get("session_id") or "")
        if message is None:
            return 0
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())

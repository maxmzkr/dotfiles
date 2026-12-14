#!/usr/bin/env bash
# Launch one moonlight background session for a task, record its id, print it.
#
#   moonlight_launch.sh <slug> [--resume <session-id>] [--reviewer] [--cwd <dir>]
#
# Task session: `claude --bg --name moonlight-<slug>` with MOONLIGHT_TASK=<slug>,
# which the session's Bash and its Stop hook inherit; the hook reads the slug from it.
# Reviewer (--reviewer): `moonlight-<slug>-review`, with MOONLIGHT_TASK empty, so
# the stop hook doesn't hold it to the leads it is adding.
# Resume (--resume): continues a stopped session under the same id, with its saved
# options. Claude forks a copy instead if the session is still running or if any
# flag is passed, so the launcher passes none and removes a copy if one appears.
#
# cwd: `claude --bg` refuses a workspace that isn't trusted, so the session starts
# in --cwd, else config.json's "cwd", else the current directory. Use the repo the
# task is about.
#
# Every session is launched with TMUX_PANE and CLAUDE_TMUX_PANE set empty. A
# background session would otherwise inherit the coordinator's pane, and its
# sidebar state hooks would drive the coordinator's row; empty makes them inert.
#
# Env: MOONLIGHT_DIR (default ~/notes/moonlight). MOONLIGHT_CLAUDE_ARGS is
# word-split and passed to claude before the prompt, e.g. "--settings /tmp/s.json";
# ignored on --resume.
set -euo pipefail

usage() { sed -n '4p' "$0" | sed 's/^# *//' >&2; exit 2; }

here=$(cd "$(dirname "$0")" && pwd)
skill=$(dirname "$here")
mdir=${MOONLIGHT_DIR:-$HOME/notes/moonlight}

slug=${1:-}; [ -n "$slug" ] || usage; shift
case $slug in */*|.*|-*) echo "bad slug: $slug" >&2; exit 2 ;; esac
resume="" reviewer="" cwd=""
while [ $# -gt 0 ]; do
  case $1 in
    --resume) resume=${2:?}; shift 2 ;;
    --reviewer) reviewer=1; shift ;;
    --cwd) cwd=${2:?}; shift 2 ;;
    *) usage ;;
  esac
done

# The stop hook matches the full id under ## Sessions, and a resumed session is
# recorded under the id given here, so a short id would leave it unchecked.
if [ -n "$resume" ] && ! [[ $resume =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]; then
  echo "--resume needs the full session id from ## Sessions, got: $resume" >&2; exit 2
fi
task=$mdir/tasks/$slug.md
[ -f "$task" ] || { echo "no task file: $task" >&2; exit 1; }
if [ -z "$cwd" ]; then
  cwd=$(python3 -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("cwd") or "")
except (OSError, ValueError): print("")' "$mdir/config.json")
fi
cwd=${cwd:-$PWD}
cwd=${cwd/#\~/$HOME}

# The stop hook leaves the .stop file in place, so a request from the previous
# session would let this one stop at once; clear it here. Old hook state would
# count toward this session's no-progress limit.
rm -f "$mdir/tasks/$slug.stop" "$mdir/tasks/$slug.hookstate.json"

read -r -a extra <<<"${MOONLIGHT_CLAUDE_ARGS:-}"

if [ -n "$reviewer" ]; then
  name=moonlight-$slug-review kind=review template=$skill/reviewer.md
else
  name=moonlight-$slug kind=task template=$skill/brief.md
fi

if [ -n "$resume" ]; then
  kind=resume
  prompt="Continue the moonlight task in $task under the same rules: re-read its Summary and Leads, then keep working the open leads."
else
  prompt=$(MOONLIGHT_DIR=$mdir python3 - "$template" "$task" "$here" <<'PY'
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
template, task, scripts = sys.argv[1:4]
sys.path.insert(0, scripts)
from moonlight_gate import load_config, moonlight_dir
from moonlight_spend import _ledger_path
cfg = load_config(moonlight_dir() / "config.json")
values = {
    "TASK": task,
    "SCOPE": str(moonlight_dir() / "scope.md"),
    "LIMITS": str(moonlight_dir() / "limits.md"),
    "SPEND": str(_ledger_path(datetime.now(ZoneInfo(cfg.tz)), cfg)),
    "SCRIPTS": scripts,
    "BUDGET": f"{cfg.bq_nightly_usd:g}",
}
text = open(template).read()
for k, v in values.items():
    text = text.replace("{{" + k + "}}", v)
print(text)
PY
)
fi

cd "$cwd"
# Empty, not unset, for the same pre-spawned-host reason as MOONLIGHT_TASK below.
export TMUX_PANE= CLAUDE_TMUX_PANE=
if [ -n "$reviewer" ]; then
  # Empty, not unset: claude --bg starts sessions from a pre-spawned host that
  # carries the previous launch's environment, and only a set value overrides it.
  out=$(MOONLIGHT_TASK= MOONLIGHT_DIR="$mdir" claude --bg --name "$name" --permission-mode auto "${extra[@]}" "$prompt" 2>&1) || { echo "$out" >&2; exit 1; }
elif [ -n "$resume" ]; then
  # No extra flags: the session keeps its saved options, and any flag passed
  # here makes claude start a copy instead of continuing it.
  out=$(MOONLIGHT_TASK=$slug MOONLIGHT_DIR="$mdir" claude --resume "$resume" --bg "$prompt" 2>&1) || { echo "$out" >&2; exit 1; }
else
  out=$(MOONLIGHT_TASK=$slug MOONLIGHT_DIR="$mdir" claude --bg --name "$name" --permission-mode auto "${extra[@]}" "$prompt" 2>&1) || { echo "$out" >&2; exit 1; }
fi

short=$(printf '%s\n' "$out" | sed 's/\x1b\[[0-9;]*m//g' | grep -oE '(backgrounded · |woke session |copy as )[0-9a-f]{8}' | grep -oE '[0-9a-f]{8}$' | tail -1 || true)
[ -n "$short" ] || { echo "no session id in claude output:" >&2; echo "$out" >&2; exit 1; }
if printf '%s' "$out" | grep -q 'copy as'; then
  claude stop "$short" >/dev/null 2>&1 || true
  claude rm "$short" >/dev/null 2>&1 || true
  echo "claude started a copy of $resume instead of continuing it (removed copy $short):" >&2
  echo "$out" >&2
  exit 1
fi

if [ -n "$resume" ]; then
  # Resumed in place under the id we were given, which is already the full id.
  # Never look it up and remove it on a miss: that would delete the task's session.
  uuid=$resume
else
  uuid=""
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    uuid=$(claude agents --json 2>/dev/null | python3 -c 'import json,sys
for a in json.load(sys.stdin):
    if a.get("id") == sys.argv[1]: print(a.get("sessionId", "")); break' "$short" || true)
    [ -n "$uuid" ] && break
    sleep 1
  done
  if [ -z "$uuid" ]; then
    # The stop hook matches the full id under ## Sessions, so a session recorded
    # by its short id would run unchecked. Don't leave one running.
    claude stop "$short" >/dev/null 2>&1 || true
    claude rm "$short" >/dev/null 2>&1 || true
    echo "session $short not found in claude agents --json; stopped and removed it" >&2
    exit 1
  fi
fi

python3 - "$task" "$(date -Iseconds) $name $uuid ($kind)" <<'PY'
import re, sys
path, entry = sys.argv[1:3]
lines = open(path).read().splitlines()
for i, ln in enumerate(lines):
    if re.match(r"^##\s+Sessions\s*$", ln):
        end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("## ")), len(lines))
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, f"- {entry}")
        break
else:
    lines += ["", "## Sessions", f"- {entry}"]
open(path, "w").write("\n".join(lines) + "\n")
PY

echo "$uuid"

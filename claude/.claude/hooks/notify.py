#!/usr/bin/env python3
"""Stop / Notification hook: tell the user Claude is done or needs them.

  notify.py done        Stop hook: "done in <project>"
  notify.py attention   Notification hook: Claude's own message ("needs your permission…")

macOS: a Notification Center banner with a sound, via osascript (it posts as Script
Editor, so that app's notifications must be allowed). Elsewhere: the freedesktop bell
sounds through paplay, as before. Never fails the hook: every error is swallowed, since
a missing sound must not block Claude.
"""
import json
import os
import shutil
import subprocess
import sys

SOUNDS = {  # freedesktop sounds for paplay
    "done": "/usr/share/sounds/freedesktop/stereo/bell.oga",
    "attention": "/usr/share/sounds/freedesktop/stereo/window-attention.oga",
}
MAC_SOUNDS = {"done": "Glass", "attention": "Ping"}


def applescript_string(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def message(kind, event):
    project = os.path.basename((event.get("cwd") or "").rstrip("/")) or "Claude"
    if kind == "attention":
        return project, event.get("message") or "Claude needs your attention"
    return project, f"Done in {project}"


def main():
    kind = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in SOUNDS else "done"
    try:
        event = json.load(sys.stdin)
    except Exception:
        event = {}
    if sys.platform == "darwin" and shutil.which("osascript"):
        subtitle, body = message(kind, event)
        script = (
            f"display notification {applescript_string(body)} with title \"Claude Code\" "
            f"subtitle {applescript_string(subtitle)} sound name \"{MAC_SOUNDS[kind]}\""
        )
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)
    elif shutil.which("paplay"):
        subprocess.run(["paplay", "--volume=49152", SOUNDS[kind]], capture_output=True, timeout=10)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

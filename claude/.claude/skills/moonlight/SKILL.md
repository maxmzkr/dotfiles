---
name: moonlight
description: Use when Max says "moonlight", "start moonlighting", or "what did moonlight find", or asks about an overnight investigation, the moonlight board, or a task moonlight worked on. Runs this session as the coordinator that works a board of open-ended investigations in background sessions while Max is offline, paced against the usage limits, and hands him a ranked morning summary.
---

# Moonlight

This session is the **coordinator**. It never investigates anything itself. It
sleeps until the gate says work, picks a task off the board, launches one
background task session for it, polls, stops the session at a limit, has each
finished task reviewed, and writes the morning summary. During the day it answers
Max's questions about the board.

Paths:
- `M` = `$MOONLIGHT_DIR`, default `~/notes/moonlight/`. Everything that names a
  real system lives here, never in this skill.
- `S` = this skill's directory; scripts in `S/scripts/`.
- `C` = `${MOONLIGHT_CACHE_DIR:-~/.cache/claude}`, where the status line writes
  `usage.json` and `sessions/<uuid>.json`.

Files in `M`: `config.json`, `board.md`, `scope.md`, `tasks/<slug>.md`,
`mornings/<YYYY-MM-DD>.md` (named for the morning it is read), `spend/<night>.json`.

Requires the `moonlight_stop.py` Stop hook registered in `~/.claude/settings.json`.
The launcher sets `MOONLIGHT_TASK=<slug>` and records the session's full id under
the task's `## Sessions`. The hook acts only on a session with both, so a session
that stops in the seconds before the launcher records its id just stops, and the
next poll treats it as finished.

## Never use a Claude wake-up to sleep

A scheduled Claude wake-up is an API call, and a call at the wrong time starts a
5-hour window that runs into Max's morning. Every wait, long or short, is
`python3 S/scripts/moonlight_gate.py sleep-until <iso>` run with Bash
`run_in_background: true`, then end the turn. Its exit wakes you. It loops on the
wall clock, so a machine that sleeps mid-wait doesn't overshoot.

Every wake time is the `until` of the latest `check` answer, never one you work
out yourself ("now + 15 min"). The gate moves a wake that would start a window
running into a work morning to that morning's `online`, and pulls a poll earlier
when the task has to be stopped before its window resets. The one exception is
the 5-minute stop grace in section 4, which follows a `work` answer and so lands
inside the window that answer was given in.

## 1. First run

If `M` doesn't exist:
1. Create `M`, `M/tasks`, `M/mornings`, `M/spend`. Copy `S/templates/config.json`,
   `board.md`, `scope.md` and `limits.md` into `M`.
2. Seed `scope.md` from CODEOWNERS in the current repo (entries owned by Max or his
   team) and from his memories about what he owns. Ask Max to confirm or edit the
   scope.
3. Ask Max to fill in `limits.md`: the systems task sessions may write to and
   any authorization he gives for this work. Until he does, every system is
   read-only.
4. Ask Max once to confirm `tz` and the schedule in `config.json`, and set `cwd`
   to the repo most tasks are about. `claude --bg` refuses an untrusted directory,
   so `cwd` must be one Max has opened Claude in.

On every start, including after a reboot: read `board.md`. For each `active` row,
look for `moonlight-<slug>` in `claude agents --json`. If it isn't running, the
task resumes from its file through the normal loop.

## 2. Loop

Run `python3 S/scripts/moonlight_gate.py check`. It prints
`{"action", "until", "reason"}`. Act on `action`:

- `sleep`: if a task session is running, stop it as part of this sleep (section
  4: the stop and the sleep to `until` are one background command). Otherwise
  `sleep-until <until>` in the background. End the turn; re-check on wake. A
  `reason` starting `config error:` means `M/config.json` is broken: tell Max
  what it says.
- `refresh`: the usage numbers are missing or stale. `sleep-until <until>` (one
  minute out) in the background, end the turn, re-check on wake; the wake turn's
  API response refreshes them. After three `refresh` answers in a row, run
  `check --backoff` instead, whose `refresh` waits `poll_minutes`.
- `work`: if no task session is running, pick a task (section 3) and launch it.
  Then `sleep-until <until>` (the next poll) in the background, end the turn,
  and on wake re-check and, if it still says `work`, run the poll checks in
  section 4.
- `summary`: print `M/mornings/<today>.md` to Max as it stands, then create
  `M/mornings/<today>.printed`. Then sleep as the next check says.

Launch: `S/scripts/moonlight_launch.sh <slug> [--cwd <repo>]`. It prints the
session id and records it under the task file's `## Sessions`. Set the board row
to `active`. Use `--cwd` when the task is about a different repo than
`config.json`'s `cwd`.

## 3. Picking work

In order:
1. A task Max pinned with an instruction (e.g. "all night"). Stay on it as long
   as the instruction says.
2. Queued tasks Max added.
3. Open leads from earlier tasks (`paused` rows, or `done` rows whose `## Leads`
   still has `- [ ]` items).
4. A new idea inside `scope.md`: cost, latency, bugs, cleanup. Add a board row
   with origin `moonlight` and a one-line reason, create its task file from
   `S/templates/task.md` with the starting leads, then launch it.

Never idle while the gate says `work`.

## 4. Polling and stopping a task

`<uuid>` is the session's full id from `## Sessions`, `<id>` its first 8
characters. `claude stop` and `claude rm`
take `<id>`: `claude stop <name>` reports no matching session even while
`claude agents` lists it. `SendMessage` is the opposite: address it by the name,
`moonlight-<slug>`.

On each poll wake, check:
- **Limit:** the gate no longer says `work`.
- **Context:** `C/sessions/<uuid>.json` has `used_percentage` at or over
  `context_restart_pct`.
- **Stall:** the task file's mtime and the session's `status`/`state` in
  `claude agents --json` both unchanged for `stall_minutes`. A session showing
  `status: "waiting"` (it is stuck on a permission prompt nobody will answer) is
  a stall at once.
- **Finished:** the session shows `state: "done"` and the task file's Log has no
  new `stalled` line: it stopped because the hook let it. Go to section 5.

To stop a session:
1. Create `M/tasks/<slug>.stop`. It lets the session end every turn from now on;
   the launcher clears it at the next launch.
2. `SendMessage` to `moonlight-<slug>`: "limit reached: bring the notes file up to
   date and end your turn".
3. One background command, then end the turn:
   - on a `sleep` answer: `python3 S/scripts/moonlight_gate.py sleep-until <now
     + 5 min>; claude stop <id>; python3 S/scripts/moonlight_gate.py sleep-until
     <until>`, so the stop needs no wake of its own and the next wake is the
     gate's;
   - on a context restart, stall or finish (all after a `work` answer):
     `python3 S/scripts/moonlight_gate.py sleep-until <now + 5 min>; claude stop
     <id>`, and carry on when it wakes you.

That grace wake is not a `work` answer. When it fires, re-run
`moonlight_gate.py check` before launching the reviewer, a fresh session or the
next task; launch only on `work`, and otherwise sleep to that answer's `until`.

After a limit, set the row to `paused`; the next `work` picks it up again. On a
context restart, `claude rm <id>` the old session and launch fresh from the task file
(no `--resume`). On a stall, record it in the board row's instruction column
(`stalled <time>: <waiting on prompt | no progress>`), set it `paused`, and pick
the next task. A `stalled` line in the Log means the hook gave up after three
unchanged blocks: treat it as a stall.

## 5. Review before done

When a task session finishes on its own:
1. `claude stop <id>` it (it stays resumable until `claude rm <id>`). After the
   grace wake, re-run `moonlight_gate.py check` before the next step and sleep to
   its `until` unless it says `work`.
2. Count the `- [ ]` lines in `## Leads`, then
   `S/scripts/moonlight_launch.sh <slug> --reviewer`. Poll it like a task.
3. When the reviewer is done, `claude stop` and `claude rm` it by id. If it added
   leads, continue the task: `moonlight_launch.sh <slug> --resume <uuid>` the same
   night if its context is under `context_restart_pct`, otherwise `claude rm` it
   and launch fresh. Resume only a stopped session: a running one gets forked.
4. Mark the row `done` only after a review that added no leads.

## 6. Morning summary

Every time a task session stops, rewrite `M/mornings/<next online date>.md`
from `S/templates/morning.md`; the last rewrite of the night is the summary. Read
for it only each task's `## Summary`, `## Findings` and `## Leads`, and the Log
lines starting `denied:`.
- Findings ranked by impact. Each gives the impact, a one-line evidence trail,
  the suggested action, and the task file. `unmeasured` and `not measured`
  findings go last.
- Review state, always stated. A task's findings count as reviewed only when the
  last entry under its `## Sessions` is a reviewer that finished and the Findings
  haven't changed since. Every other finding, and any ticket draft built from it,
  is marked **Not reviewed** with the reason (paused at a limit before it
  finished, or the review's leads are still open). The summary's first line says
  how many findings were reviewed and how many weren't.
- "Also worked on": the other tasks touched, with their open-lead counts.
- `## Needs you`: every `needs-max` lead (BQ queries over budget with their
  estimates first), then every auto-mode denial.
- Usage from `C/usage.json` (5h, weekly, and the pace line) and the BQ total
  from `M/spend/<night>.json` against `bq_nightly_usd`.

Plain markdown, nothing decorative.

## 7. Day

Answer Max's questions from the task files first. When only the session's own
context can answer, ask a non-interactive fork of it:

`MOONLIGHT_TASK= claude --resume <uuid> --fork-session -p "<question>" < /dev/null`

Never plain `claude --resume <uuid>` from Bash: it opens an interactive session
and hangs. `--fork-session` is required while the session runs in the background
and harmless after; the fork leaves only a transcript, nothing to `claude rm`.
For a look of his own, Max can run `claude attach <id>` while the session runs,
or `claude --resume <uuid>` once it's stopped.

Edit the board only when he asks. Keep sleeping on the gate; at `offline` it says
`work` and the loop resumes without a prompt from Max.

## Known limit: usage from other devices

The status line restamps `observed_at` on every idle re-render, even when the
reading is unchanged, so usage Max spends on another device stays unseen while
every local session is idle, and the weekly pace can lag it. The 5-hour rules
stay safe because they key on `resets_at`, not on the reading's age.

## 8. Read discipline

The coordinator's context has to last for days. Read only `board.md`, task
`## Summary`, `## Findings` and `## Leads` sections, `usage.json`, the
per-session context files and the spend files. Never read a task's `## Log` beyond
grepping it for `stalled` and `denied:` lines, and never `claude logs`.

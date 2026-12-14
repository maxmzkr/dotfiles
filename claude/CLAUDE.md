# claude

Stow package for Claude Code's user-level config. Symlinks into `~/.claude/`.

Everything here is generic — it carries no information about any particular
employer or codebase. Work-specific skills and fixtures live in the companion
`claudework` package, which stows into the same `~/.claude/` directories, so on a
machine with both the two halves interleave and neither knows the other exists.
Skills that would need a work-only reference file to make sense are wholly in that
package rather than split across the two.

## Contents

- `.claude/skills/` — user skills, available in every project.
  - `session-retro` is the meta one: run at the end of a session, it sweeps the
    conversation for friction (user corrections, environment gaps, wrong
    assumptions, procedures rebuilt from scratch) and files what survives its
    durability test onto a ladder of enforcement — memory → user instruction →
    skill → hook, each rung earned by the one below it visibly failing. It writes
    memories and `CLAUDE.md` edits on its own but only *proposes* skills and hooks,
    handing them to `superpowers:writing-skills` and `update-config`. Its test —
    "would knowing this at the **start** have helped, and is it still true next
    month on a different task?" — is what keeps it from recording the current
    task's diff back at itself.
  - `regrouping-commits` rewrites a branch's log from authoring order into review
    order, one idea per commit, and is mostly about not lying afterwards: its
    verification section covers the three ways a `git rebase --exec` harness
    reports success without proving anything.
  - `gh-stack` drives the `gh-stack` CLI extension for stacked branches and PRs.
  - `renaming-a-session` names the current Claude in the kitty sidebar by setting
    the pane option `@claude_label`, not by renaming the tmux session, which would
    relabel every other Claude sharing it.
  - `review-comments` judges every comment a diff adds against
    `references/rules.md` and deletes or tightens the ones that restate the code.
    It never touches a comment on an unchanged line, so a review can't grow the
    diff, and the rulebook gains a rule only when Max endorses one.
  - `driving-a-pr-to-review` ("hand hold") takes a PR from pushed to reviewers
    pinged, strictly in order: CI green, out of draft, reviewers verified, then the
    Slack ask. `pr-ready.sh` is the gate for the first three, because the failure it
    prevents is being handed only the last two steps. Its `references/` — the
    name-to-handle directory and the repo's non-Actions checks — are work-private and
    absent here; the skill creates the directory on its first miss.
  - `moonlight` turns the session Max says "moonlight" in into a coordinator that
    works a board of open-ended investigations while he's offline, one
    `claude --bg` session per task, and hands him a ranked summary in the morning.
    The pacing is a script, not judgment: `moonlight_gate.py` answers work, sleep,
    refresh or summary from the schedule and the usage limits, and every wait is
    its wall-clock `sleep-until` in a background shell, because a Claude wake-up
    at the wrong hour starts a 5-hour window that runs into the work morning.
    `moonlight_spend.py` holds BigQuery to a nightly budget. A finished task is
    `done` only after a fresh reviewer session adds no leads to it. Everything
    that names a real system — board, scope, config, task notes — lives in
    `~/notes/moonlight/`, so the skill itself is generic.
- `.claude/hooks/` — hook scripts, registered in `settings.json` by **absolute
  path**, so this package must be stowed before Claude Code runs — a missing hook
  file makes every `Bash` call fail, not just the writes it guards.
  - `pr_body_check.py` (PreToolUse) holds a PR body to the conventions it encodes:
    a description written for a reviewer rather than a summary of the diff. Its
    tests and fixtures are real PR bodies, so they are not in this package; the
    hook itself is generic.
  - `git_events.py` (UserPromptSubmit + SessionStart) reports git operations run
    outside the session — commits, pulls, pushes, rebases, cherry-picks,
    checkouts. It reads the **reflog**, not git hooks: git already names the
    operation that moved each ref, so nothing needs installing per-repo and
    `core.hooksPath` stays free for other uses. Pushes are visible because
    remote-tracking refs get reflogs too. Per-session position markers live in
    `~/.cache/claude/git-events/<session>/`, so a fresh session baselines silently
    instead of replaying old history.
  - `commit_trailer_check.py` (PreToolUse) denies any commit whose message carries
    a Claude attribution trailer, covering `git commit`/`merge`/`revert`/
    `cherry-pick` and the GitHub MCP tools that write commits. It denies
    **indefinitely**, unlike `pr_body_check.py`'s soft tier, because the trailer
    comes from a system-prompt instruction that re-fires on every attempt — a tier
    that yields would just let it through on retry. `git commit --amend` with no
    new message is exempt: it reuses a message that already exists, and the
    trailer-bearing commits already on this repo's main are kept deliberately.
    Escape hatch: `COMMIT_TRAILER_CHECK=off`.
  - `moonlight_stop.py` (Stop) keeps a moonlight task session working: it refuses
    the stop while the task file's `## Leads` has an open item not tagged
    `needs-max`, or `## Findings` has an `unmeasured` line, and says which to take
    next. It exists because an unattended session ends at the first plausible
    story, whatever its brief says. It acts only when `MOONLIGHT_TASK` names a
    task **and** the hook input's `session_id` is listed under that task file's
    `## Sessions`. The env var alone isn't enough: `claude --bg` starts sessions
    from a pre-spawned host that carries the previous launch's environment, so an
    unrelated background session can inherit it. That check is what makes
    registering it globally safe. It can't trap a session either: a
    `tasks/<slug>.stop` file or three blocks with the file unchanged let it stop.

  Tests: `python3 -m unittest discover` in the hooks directory (stdlib
  `unittest`, no pytest — they drive real repos in temp dirs). Run it against the
  stowed `~/.claude/hooks/`, not this package, or the `pr_body_check` tests are
  missing.
- `.claude/statusline.sh` — the status line, registered under `statusLine` in
  `settings.json` by absolute path like the hooks. It exists for the **context
  gauge**: `context_window.used_percentage` from the status JSON, colored green /
  yellow / red at 50% and 80% so a filling window is visible without running
  `/context`, plus the token counts it came from and the cwd and model for
  orientation. Everything is one `jq` program over stdin — no `git` or other
  subprocess, because this runs on every render. The percentage is `null` until the
  first API response of a session, which is why the no-messages case prints `ctx
  --` rather than `0%`; `context_window_size` is read from the payload rather than
  assumed, so a `[1m]` session shows `/1M` and not `/200k`. Unlike a missing hook, a
  broken status line only blanks the line. One side effect, a second `jq` behind a
  guard that can't blank the line: it writes the account's usage limits to
  `~/.cache/claude/usage.json` and each session's context percentage to
  `~/.cache/claude/sessions/<id>.json`, which is how `moonlight` paces itself.
- `.claude/CLAUDE.md` — user-level instructions loaded in every project (Go test
  conventions and the no-attribution-trailer rule live here). Distinct from this
  file, which stows to `~/CLAUDE.md` and documents the package.
- `.claude/settings.json` — shared settings. `settings.local.json` stays untracked.
  Beyond the script hooks above it carries the **session-state hooks** behind the
  kitty sidebar (`kitty/.config/kitty/claude_sidebar/`, toggled with
  `ctrl+shift+b`). Each sets two tmux **pane** options on the pane Claude runs in:
  `@claude_state` and `@claude_since`, the epoch seconds it entered that state.
  `SessionStart` → `idle`, `UserPromptSubmit` → `working`, `Notification` matched
  on `permission_prompt` → `permission`, `Stop`/`StopFailure` → `done`,
  `SessionEnd` unsets both. `PostToolUse`/`PostToolUseFailure` set `working` only
  when the state differs, which is what moves a pane out of `permission` once a
  tool is approved without resetting the clock on every tool call. The matcher on
  `Notification` keeps the 60s idle reminder from overwriting `done`. Pane rather
  than session options so two Claudes in one session are two rows, and a closed
  pane takes its state with it. No hook fires on Esc or on a denied permission, so
  an interrupted pane keeps its old state until its next prompt; the sidebar's
  right-click (mark read → `idle`) is the way out.

  `Stop` and `Notification` also play a sound — `bell.oga` vs
  `window-attention.oga`, so "done" and "blocked" are distinguishable without
  looking. The state hooks are inline shell one-liners rather than files in
  `hooks/` on purpose: each is `[ -n "$p" ] && tmux ... 2>/dev/null; true`, which
  cannot fail, whereas a missing script on `UserPromptSubmit` would reject the
  prompt — the same fragility the absolute paths above have. They run
  synchronously, so a `Stop` can't land before the `PostToolUse` that preceded it.

  The pane is `${CLAUDE_TMUX_PANE:-$TMUX_PANE}`, not `$TMUX_PANE` alone, for
  sessions launched from inside nvim: `neovim/`'s sidekick config clears `TMUX` and
  `TMUX_PANE` so claude doesn't wrap OSC 52 in tmux's DCS passthrough, and passes
  the pane id under `CLAUDE_TMUX_PANE` instead. Without the fallback those sessions
  never show up in the sidebar.

Everything else in `~/.claude/` — session transcripts, `file-history/`,
`shell-snapshots/` — is machine-local churn (~280MB) and deliberately not tracked.
Stow folds at the deepest unique level, so a tracked subdirectory becomes a symlink
while the transcripts beside it stay local. Once both packages are stowed, `hooks/`
and `skills/` are unfolded into real directories with per-file symlinks — that's
expected, not damage.

**Don't restow this package while Claude Code is running.** `stow -R` unlinks every
file and relinks it, so there is a window with no `hooks/pr_body_check.py` on disk —
and a hook registered by absolute path that isn't there makes every tool call fail,
including the ones needed to fix it. Restow from a shell outside Claude Code. Older
stow versions also refuse to restow once two packages share `hooks/` and `skills/`,
erroring with `unstow_contents() called with invalid target`; unfolding those two
directories by hand (a real directory of per-file symlinks) is what stow would have
produced anyway, and it resolves the error.


---
name: driving-a-pr-to-review
description: Use when an open PR needs to get from "just pushed" to "reviewers pinged" — watching CI to green, rerunning failures the PR didn't cause, requesting reviewers Max names, and posting the review ask in Slack. Triggers on "hand hold", "handhold", "watch CI", "babysit this PR", "get this reviewed", "ping X for review", "is CI green yet", "watch the PR", "did Copilot comment", or right after `gh pr create`. Also triggers on any request to request a reviewer, take a PR out of draft, or post a review ask — including one that dictates the exact reviewer, channel and message text. Spelled-out final steps are still this skill's last two stages, not a standalone errand.
---

# Driving a PR to review

Four stages, strictly in order: **watch → green → reviewers → Slack** — and the
watching doesn't stop at Slack. It runs until the PR is merged or closed, and a merge
hands off to following it to production rather than ending the job.

**Green means the current head's checks passed and the PR merges cleanly.** A PR that
conflicts with its base is red whatever its checks say. Those checks ran on an older head,
and nobody can approve a conflicting PR into main. If Max has already asked for the
conflict to be fixed, that request is stage 2, and it comes before anything else he asks
for in the same breath.

The ordering is the whole point. A reviewer pinged on a red PR reviews code that is
about to change, and a Slack ping sent before the review request lands leaves people
looking at a PR that isn't asking them for anything. **Never request review before CI
is green and the AI review is answered. Never post to Slack before `reviewRequests`
actually lists the people.**

## Watch-only mode

**When this skill starts because a PR was just created** — handed off from
`writing-pr-descriptions` or straight after `gh pr create` — and Max hasn't asked for
review, run in watch-only mode. Stages 1, 2 and 2b run in full: watch, classify and
rerun failures, answer Copilot, capture description edits. Stages 3 and 4 wait until
Max asks for them.

| Outward step | Goes out when |
|---|---|
| Out of draft | Max asks for review, or says to take it out of draft |
| Reviewers requested | Max names them |
| Slack ask | Max gives the words (stage 4 rules unchanged) |

If `references/comment-reviewers` exists, post each line's comment on the PR before
starting the first watch, without waiting to be asked. These are AI reviewers that
only run when a comment asks them to, and stage 2b waits for their reply.

On green, quote the `ci DONE` line, state the draft flag as `gh pr view <PR> --json isDraft` reports it right then (never from memory: Max flips it in the browser), and keep watching.
Don't ask "who should review?" — that's prompting for the step he's holding back.
Each step waits for its own ask: requesting reviewers doesn't bring Slack with it, so
don't ask for the Slack words until he raises Slack.

When he asks, continue from stage 3 with `pr-ready.sh` as usual. "Take it out of
draft" with no reviewers: run `pr-ready.sh <PR>` with no logins. Once it gets to the
draft check (`BLOCKED -- CI is green but #N is still a draft`), CI and the AI review
have passed, so `gh pr ready <PR>` is safe.

## Stage 1 — Watch everything on the PR

Not just CI. Run `watch-pr.sh <PR>` as a **background Bash job**
(`run_in_background`); it exits on the first change and prints one line per event.
Handle the events, then start it again — its state file carries the last snapshot,
so nothing that happened in between is lost. Exit with no output is impossible; exit
2 means it wasn't run inside the repo.

| Event | Do |
|---|---|
| `check fail/cancel` | Stage 2. |
| `ci DONE …` | Quote the line; it carries the counts. Green → stage 3, or in watch-only mode, report and keep watching. |
| `thread bot …` | An AI review comment. Stage 2b. |
| `comment bot …`, `review bot …` | An AI review's summary. Stage 2b. |
| `thread user …`, `review user …`, `comment user …` | A person said something. Relay it to Max with the link; change nothing unasked. The comment-reviewer asks you posted show up here too; skip those. |
| `body edited …` | The description changed. If Max edited it, run the PR-description capture in `learning-comment-voice` on this PR. |
| `head <sha>` | New commits. CI restarts; keep watching. Don't amend over a push you didn't make. |
| `merge CONFLICTING` | Base moved and the PR no longer merges. Stage 2's conflict section. |
| `state MERGED` | Stop watching, report the merge sha, and in the same turn start following it to production: invoke the merge-follow skill if one is installed (`following-a-merge-to-prod`), otherwise say what deploys it and that nothing has been checked yet. Don't end on "want me to follow it?" — the merge is not the finish line. |
| `state CLOSED` | Stop watching. |
| `draft no` / `draft yes` | The draft flag flipped. Max takes PRs out of draft himself, often in the browser. From then on, report the PR as ready, not as a draft. |
| `request <login>` | Someone was asked to review. Watch-only mode is over for stage 3, and pushes now need Max's OK first. |

## Stage 2b — Answer the AI review

If an AI reviewer (Copilot) was requested, wait for it — `pr-ready.sh` refuses while
the request is pending. A comment reviewer has to reply after the latest ask, and
`pr-ready.sh` refuses until it does. Any reply counts, even one that says the review
is unavailable; report that reply to Max instead of asking again. Read its summary
comment the way you read Copilot's overview: a finding that has no thread goes to
Max. Then every thread it opens gets one of:

- **Fixed**: fold the fix into the commit it belongs to, then reply saying what changed.
  Push it yourself unless people are already requested for review, in which case ask Max
  first. Reply once the new head is on the PR, since the reply points at it.
- **Declined**: Max decides, not you. Put the finding and your recommendation to him;
  reply on the thread with his decision in his words.

Then resolve the thread. `pr-ready.sh` refuses while any AI thread is unresolved, so
a finding can't be walked past on the way to requesting people.

## Stage 2 — Classify a failure before rerunning

Read the log first. `gh run rerun` on a real breakage wastes ten minutes and tells you
nothing you didn't know.

```bash
gh run view <run-id> --log-failed | tail -60
```

| Signature | Verdict |
|---|---|
| Runner lost, `The operation was canceled`, image pull, network/DNS, 5xx from a registry | **Unrelated** — rerun |
| A test in a package your diff doesn't touch, failing the same way on `main` | **Unrelated** — rerun, and say so in the report |
| A test or lint on a path in `git diff --name-only origin/main...HEAD` | **Yours** — stop |
| A check that fails identically on two consecutive runs | **Yours**, whatever the message says — stop |

Rerun the failed jobs only:

```bash
gh run rerun <run-id> --failed
```

**Rerun budget: two per job.** After that, report rather than rerun again.

**Not every check is an Actions run.** A check posted by a GitHub App can't be rerun
with `gh run rerun` — its `link` isn't a `github.com/.../runs/` URL, which is how you
tell. Retry it the way its app says (often a PR comment), or say it's red and hand over
the link rather than inventing a retry. If `references/checks.md` exists, read it here:
it names the app checks this repo runs and how each one is retried.

**A merge conflict is a failure too.** `pr-ready.sh` and `watch-pr.sh` both report it.
Work in the PR's own worktree: find it with `git worktree list` in the PR's repo, which is
not necessarily the repo you're in. Rebase onto the base and resolve the conflicts. For
`go.mod`/`go.sum`, keep both sides and run `go mod tidy`; it should change nothing more.
Push with `--force-with-lease=<branch>:<old sha>`, then wait for GitHub to report the new
`headRefOid` before reading any status. Ask Max before pushing if reviewers are already
requested on the PR.

**Statuses go stale right after a push.** Until the new runs register, `gh pr checks` and
`gh pr view` keep answering for the old head. They can show all green with nothing
pending, on a commit that isn't the PR anymore. Trust only a verdict tied to the current
head: `ci DONE <sha>` from the watcher, or `head: <sha> SUCCESS` from the gate. Never
quote a count you read before the head changed.

**When you stop, follow the failed-CI rule**: the `actions/runs/...` URL plus the quoted
error line, and check whether the failure is even yours before reporting it as a break.

## Stage 3 — Request reviewers

CI green, then ask: **"who should review?"** Max answers with names, not logins. In
watch-only mode, skip the question and wait for him to name people.

**Run `./pr-ready.sh <PR> <login,login>` rather than the commands below by hand.** It
re-checks CI and the AI review, flips the draft, adds the reviewers and reads `reviewRequests` back,
refusing at the first unmet condition with a nonzero exit. It prints `gate: READY` only
when stage 4 may go out. Use it even when Max dictates the reviewer and the Slack text —
**especially** then, because a request that names only the last steps is the one that
skips the first two. The steps it automates, for when you need to know what it checks:

1. Resolve each name through `references/directory.json` (see below).
2. **Take the PR out of draft**: `gh pr ready <PR>`. Every PR here is opened `--draft`,
   and a draft PR cannot be reviewed — requesting review on one asks for something
   GitHub won't let people give. This is the moment it flips, not `gh pr create` time.
   (A PR showing "Not ready for review" in the merge box is *not* the same thing as a
   draft; `gh pr view --json isDraft` is the only answer that counts.)
3. Add them: `gh pr edit <PR> --add-reviewer <login1>,<login2>`
4. **Verify it took.** `gh` exits 0 while silently dropping a login it doesn't
   recognize — which is how a PR sits for a day with nobody assigned:

```bash
gh pr view <PR> --json reviewRequests --jq '.reviewRequests[].login'
```

Every login you asked for must appear. One missing means the handle is wrong — go back
to the directory step, fix the entry, don't just retry the same string.

A PR that already has the right reviewers and is already out of draft needs no second
request; skip to Slack.

## Stage 4 — Post the Slack ask

Only once `pr-ready.sh` has printed `gate: READY`. A Slack message cannot be unsent, so
it is the one step with no recovery — it goes last, after the gate, never on a promise
that CI will be green shortly. Resolve the channel through the directory, then
`slack_send_message`.

**The message is only ever Max's own text, posted verbatim.** Never compose one. If he
has not given the words, ask him for them — do not draft a suggestion, do not fill a
template. When he has, the only edits allowed are turning `@name` into the Slack mention
(`<@ID>` from the directory) and a link placeholder into the PR URL: no prefix, no
reordering, no added clause, no punctuation changes.

**The posted message always carries the PR URL.** If his text has no link to the PR,
append the URL on its own line after his text — he leaves it out by accident, never on
purpose. That is the one addition allowed.

If the channel isn't in the directory, ask which one and record the answer.

## The directory — `references/directory.json`

Max says names; GitHub and Slack want handles, and the two rarely match ("Sam" might be
`example-sam-gh` on GitHub and `@sam` on Slack). The file is the accumulated mapping, and
it is meant to grow every time it misses. It may not exist yet — create it on the first
miss.

```json
{
  "people":   { "sam": {"github": "example-sam-gh", "slack": "@sam"} },
  "channels": { "infra": "#team-infra" }
}
```

Keys are lowercased first names or aliases; add an alias rather than a second entry.

**On a miss — a name or a channel that isn't in the file — do all three:**

1. Ask Max for the handle. Never guess a login from a name, and never "try the obvious
   one and see".
2. Verify it exists before writing it down: `gh api users/<login> --jq .login` (404 =
   wrong handle, ask again), and for a channel, that `slack_search_channels` returns it.
3. Append it to the file, and tell Max it changed — it is a tracked dotfiles file, so
   it needs a commit like any other change.

A verified handle written down once is a question never asked twice. Skipping step 3
because "it's just this once" is what keeps the file empty and the question recurring.

## Red flags

- Doing "request X" or posting the review ask without having run `pr-ready.sh` — a
  message that names only the last stages is not a smaller task, it is this one with
  the prerequisites left implicit.
- Rerunning without reading the log — you don't know what you're retrying.
- Requesting review or posting on a PR whose `mergeable` is `CONFLICTING` — or carrying
  out the later half of Max's request while the conflict fix he asked for is undone.
- Quoting CI counts without the head sha they belong to.
- Gating anything on `gh pr checks`' exit status, or treating empty output as green.
- Requesting review while any check is `pending` or `fail`.
- Requesting review on a PR still in draft, or flipping it ready before CI is green.
- In watch-only mode: flipping the draft, requesting anyone, or asking "who should
  review?" because CI went green. Green is something to report, not permission.
- Posting to Slack without reading back `reviewRequests`.
- Any Slack text that is not Max's message word for word — a prefix, a reordered
  mention, a clause you thought helped, or a message he never gave you.
- A Slack ask with no PR URL in it.
- Typing a login you inferred from a name instead of one the directory or `gh api`
  confirmed.
- Reporting "CI passed" from a monitor that only ever prints failures — quote the `DONE`
  line, which carries the counts.
- Watching only CI. Copilot threads and description edits land on the PR, not in the
  checks, and a CI-only monitor walks straight past them.
- Declining an AI finding yourself, or resolving a thread without a reply.
- Stopping the watch after the Slack ask — reviews arrive after it.
- Ending at `state MERGED` with a report or a question instead of starting the
  follow to production.

---
name: learning-comment-voice
description: >-
  Capture the comments Max writes by hand, and serve them back as exemplars
  before Claude writes a comment. Use when Max has just finished hand-editing a
  commit during an interactive commit walk and handed the diff back ("done",
  "I'm finished with this one"), and also whenever Claude is about to write or
  rewrite code comments and wants to match Max's voice rather than a generic
  register. Triggers on "capture my comments", "learn from these edits", "what
  would I have written here", or immediately after a rebase stop's edits land.
  Also use when Max has edited a PR description on GitHub ("I rewrote the
  description", "capture my PR edits"), and before drafting any PR body. Also
  use right after Max finishes a rebase where he reworded commit messages ("I
  reworded the commits", "capture my commit messages"), and before writing or
  rewriting any commit message. Also use before writing or rewriting any Jira
  ticket description, right after Claude writes one, and when Max says he edited
  a ticket ("I fixed up the ticket", "capture my Jira edits").
---

# Learning comment voice

Two jobs sharing one corpus. **Capture** records the comments Max writes by hand.
**Query** serves them back before Claude writes one. Neither calls the other; they
meet at `corpus/` on disk.

The corpus decides **how a comment reads**. `review-comments/references/rules.md`
decides **whether it exists at all**. Keep the two apart — phrasing written down as
rules becomes another style guide, which is the thing this replaces. `review-comments`
ships in the work-private `claudework` package, not in this skill's own `claude`
package — if it is not present on this machine, skip step 5's rulebook hand-off below
and just report the deleted comments instead.

## Capture

Run this when Max has hand-edited a commit and said he is done, inside an
interactive commit walk. That diff is by construction his own work, which is the
entire provenance argument — do not capture from a diff Claude produced.

1. **Get the diff of his edits.** At an edit stop that is `git diff`; at a conflict
   stop it is `git diff` against the resolution he approved. If Claude has edited
   the tree since he handed it back, stop — the provenance is gone, and a corpus
   entry that is really Claude's text poisons every retrieval that returns it.

2. **Extract candidates.**

   This skill runs while Claude is working in whatever project the commit walk is
   in, not in `~/dotfiles`, so nothing here may depend on the working directory.
   `PYTHONPATH` puts the scripts directory on the import path without `cd`-ing
   into it — the only thing a plain `cd` there bought was making `voice_extract`
   importable, and `PYTHONPATH` gets that without also making every other path in
   this file relative to somewhere the process usually isn't:

   ```bash
   git -C <repo> diff > /tmp/edits.diff
   PYTHONPATH=~/.claude/skills/learning-comment-voice/scripts python3 -c "
import dataclasses, json, voice_extract
voice, deleted = voice_extract.extract(open('/tmp/edits.diff').read())
json.dump(
    {'voice': [dataclasses.asdict(c) for c in voice],
     'deleted': [dataclasses.asdict(c) for c in deleted]},
    open('/tmp/candidates.json', 'w'), indent=2,
)
for label, group in (('voice', voice), ('deleted', deleted)):
    print(f'-- {label} ({len(group)}) --')
    for c in group:
        print(f'{c.path} [{c.placement}/{c.language}] {c.comment!r}')
"
   ```

   Two lists come back: comments he **added or rewrote**, and comments he
   **deleted**. The printed summary is what makes this step reviewable; the
   candidates themselves land in `/tmp/candidates.json`, because the Python
   process exits here and every step below needs fields the summary does not
   show — above all `code`.

   **Steps 3-6 read `/tmp/candidates.json`, never `/tmp/edits.diff`.** The diff
   still has the comments in it. Reconstructing `code` from it is how a comment
   reaches the subagent that must not see one, and `id` stops being reproducible
   the moment `comment` or `code` is retyped rather than copied.

3. **Describe each voice candidate comment-blind.** For each entry in the file's
   `voice` list, dispatch a subagent with that entry's `code` field — which
   already has the comment stripped — and this instruction:

   > Describe in one line what this code presents: what it does, and what about it
   > is non-obvious, constrained, or risky. Do not describe what a comment should
   > say. Return the line, then a single word from: why, warning, contract, domain,
   > pointer — whichever best names the kind of remark this code invites.

   **The subagent must never see the comment.** At query time there is no comment,
   so a description written with knowledge of one is better-aimed than anything the
   query side can produce — retrieval that tests well and degrades in use. Passing
   the stripped `code` field is what makes both ends the same function of the same
   input.

4. **Write the records.** One per voice candidate, via `voice_corpus.write_record`.
   Leave `corpus_dir` unset — it defaults to the machine-local corpus and refuses
   any path inside a git repo, so there is no directory to choose or get wrong.
   `Record` has twelve fields and no defaults; here is where each one comes from:

   - `comment`, `placement`, `language`, `code`, `path` — copied verbatim from the
     candidate's entry in `/tmp/candidates.json`.
   - `description`, `kind` — the subagent's one-line description and its single
     classifying word from step 3.
   - `id` — `voice_corpus.record_id(comment, code)`, passed the same two strings
     the file holds. Never invent one; it is a deterministic hash of exactly those
     two fields, which is what lets a rerun of capture over the same edit land on
     the same file instead of duplicating it — and a `code` retyped by hand from
     the diff is a different string, so it lands on a second file.
   - `enclosing` — the name of the function, method, or type the candidate's `code`
     sits inside, if you can tell from that snippet; `None` when you cannot. The
     field is typed `str | None` for exactly this case — do not guess to avoid
     leaving it empty.
   - `repo`, `commit`, `captured` — from the current repository state (remote or
     directory name, the commit the edit landed on, and the capture timestamp).

5. **Take the deleted comments to the rulebook.** They are the file's `deleted`
   list, and they are not corpus entries. If `review-comments` is present on this
   machine and a deletion establishes a principle `references/rules.md` does not
   already carry, propose it there per that skill's step 8 — propose, do not add
   unilaterally. If `review-comments` is
   not present (it is work-private and may not be stowed here), skip the proposal
   and just report the deleted comments in step 7 below — they still are the
   signal, they just have nowhere to be filed on this machine.

6. **Record the run.** `voice_corpus.append_stats` with the added, rewritten, and
   deleted counts. Comment edits per commit-walk trending down is the only evidence
   this system does anything.

7. **Report what was captured**, comment by comment. A misattribution cannot be
   prevented at capture time — the only defence is Max seeing it immediately and
   deleting the file.

## Capture: PR descriptions

Run this when Max says he edited a PR's description, or when a PR you drafted
shows `lastEditedAt` later than your last `gh pr edit`. A backfill over his past
PRs is the same command once per PR number.

GitHub credits every edit to Max, including yours through `gh`, so the editor
proves nothing. The line endings do: a body saved from the browser comes back
CRLF, and one posted through `gh` comes back LF. `voice_pr.py` keeps the CRLF
versions and diffs each run of them, paragraph by paragraph, against the LF draft
before it.

```bash
python3 ~/.claude/skills/learning-comment-voice/scripts/voice_pr.py \
    --repo <owner/name> --out /tmp/pr-candidates.json <number>
```

Then run steps 3-7 above on `/tmp/pr-candidates.json`, with these differences:

- The describing subagent gets the candidate's `code` — the PR title and changed
  files — never the body, and describes what the change presents to a reviewer.
- `commit` is the file's top-level `commit`; `enclosing` is `None`.
- Deleted paragraphs are the draft he cut. Report them in step 7 and stop there:
  don't propose a rule or a skill change from them. His voice is learned through
  the corpus, not written down as rules.

## Capture: commit messages

Run this when Max says he has finished a rebase in which he reworded commits. Run
it before any other rebase in that repository: only the latest rebase session is
read.

Claude rewrites a message with `git commit --amend -F`, which the reflog logs as
`commit (amend)`. A `reword` stop opens his editor and logs `rebase (reword)`, so
those entries are his. `voice_commit.py` pairs each with the commit it rewrote, by
patch id in the branch as it was before the rebase, and diffs the two messages
paragraph by paragraph; the subject line counts as a paragraph.

```bash
python3 ~/.claude/skills/learning-comment-voice/scripts/voice_commit.py \
    --repo-dir <repo> --out /tmp/commit-candidates.json
```

Then run steps 3-7 above on `/tmp/commit-candidates.json`, with these differences:

- The describing subagent gets the candidate's `code` — the commit's changed
  files — never the message, and describes what the change does.
- `commit` is the candidate's own `commit` field; `enclosing` is `None`.
- Deleted paragraphs are the draft he cut. Report them in step 7 and stop there:
  don't propose a convention from them. The corpus is how his voice is learned.

A message he amends outside a rebase (`git commit --amend` in his editor) logs the
same `commit (amend)` as Claude's and cannot be told apart, so it is not captured.
Ask him to reword through `git rebase -i` when the wording should be learned.

## Capture: Jira tickets

Jira credits every edit to Max, Claude's through the Atlassian connector included,
and its changelog cannot tell them apart. So provenance is kept locally: every
time Claude creates a ticket or writes its description, it records the
description as Jira now returns it.

```bash
# right after Claude's create or edit: getJiraIssue with
# responseContentFormat=markdown, description saved to /tmp/desc.md
python3 ~/.claude/skills/learning-comment-voice/scripts/voice_jira.py \
    draft <KEY> --description-file /tmp/desc.md
```

Record what Jira *returns*, not what you sent: Jira re-renders markdown (escaping,
heading style), and the capture compares like with like.

When Max says he edited a ticket, fetch the description the same way, write the
ticket's summary, issue type and parent summary to `/tmp/code.txt`, and run:

```bash
python3 ~/.claude/skills/learning-comment-voice/scripts/voice_jira.py \
    extract <KEY> --description-file /tmp/desc.md \
    --code-file /tmp/code.txt --out /tmp/jira-candidates.json
```

Then run `draft` again with the same description, so the next capture only sees
newer edits, and run steps 3-7 above on `/tmp/jira-candidates.json`, with these
differences:

- The describing subagent gets the candidate's `code`, never the description, and
  describes what work the ticket asks for.
- `commit` and `path` are the ticket key; `repo` is the Jira site and project, e.g.
  `example.atlassian.net/PROJ`; `enclosing` is `None`.
- Deleted paragraphs are the draft he cut. Report them in step 7 and stop there.

A ticket with no recorded draft is captured whole, as his. Run `draft` on every
ticket Claude writes, or its next capture claims Claude's text.

## Capture: approved text

Max doesn't hand-write most text; text Claude wrote counts as his once he says it is
good enough to be his own words. Capture it **only on his explicit say-so, for the
items he names** — never because a draft went unedited.

Run the matching capture with no draft to diff against, so the whole text is the
candidate (for Jira: `voice_jira.py --drafts <empty dir> extract ...`), then steps 3-7
as usual with `commit` set to `approved-draft`. That flag separates approved Claude
text from text he typed, so it can be filtered or dropped later. `path` keeps the
ticket key or file path.

## Query

Before drafting a Jira ticket description, run step 2 below with `--placement
jira-ticket --language markdown` and a one-line situation describing the work.

Before drafting a PR body, run step 2 below with `--placement pr-body
--language markdown` and a one-line situation describing the change.

Before writing or rewriting a commit message, run step 2 below with
`--placement commit-message --language text` and a one-line situation describing
what the commit changes.

Before writing or rewriting a comment:

1. Describe the situation the code presents, in one line, **without reference to
   what you are about to say**. Same instruction as step 3 above — that symmetry is
   what makes retrieval work.

2. Ask for exemplars:

   ```bash
   python3 ~/.claude/skills/learning-comment-voice/scripts/voice_query.py \
       --language go --placement doc \
       --situation "a retry loop whose backoff cap tracks an upstream timeout"
   ```

3. **Read them as register, not as content.** They show sentence length, how much
   context is assumed, whether the reason leads or trails. They are not templates
   to fill, and none of them is about your code.

4. Empty output is the normal early state and means nothing is wrong. Write the
   comment as you otherwise would.

## After a capture run

Rebuild the index if the dependencies are installed:

```bash
python3 ~/.claude/skills/learning-comment-voice/scripts/voice_index.py
```

It prints `indexed 0 records` when `numpy`/`sentence-transformers` are absent,
which is the expected state today and costs nothing — the query path falls back to
returning the whole filtered corpus.

## Red flags — STOP

- Capturing from a diff Claude wrote, or from a tree Claude has touched since Max
  handed it back — unless Max approved that text as his own ("Capture: approved
  text"), and then only with `commit: approved-draft`.
- Letting the describing subagent see the comment.
- Storing Claude's original comment text anywhere in a record.
- Writing a vector into a record — vectors are derived and live in the index.
- Adding a rule to `rules.md` that Max has not endorsed.
- Committing a corpus file, a `corpus/` directory, or a sample record into the
  dotfiles repo. The corpus is machine-local and untracked; passing a
  `corpus_dir` inside a repo now raises rather than writing there.

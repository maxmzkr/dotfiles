#!/usr/bin/env python3
"""Turn Max's edits to a Jira ticket description into voice candidates.

Jira credits every edit to Max, including the ones Claude makes through the
Atlassian connector, and nothing in the changelog tells the two apart. So the
provenance signal is kept here instead: each time Claude writes a description it
records the text Jira returns, and whatever the ticket says beyond that later is
his. A ticket with no recorded draft was written by him in full.

The script never talks to Jira. Claude fetches the description (markdown) through
the connector and hands it over as a file, so the draft and the current text are
both Jira's rendering and differ only where someone edited.

Examples:
  voice_jira.py draft PROJ-123 --description-file /tmp/desc.md
  voice_jira.py extract PROJ-123 --description-file /tmp/desc.md \\
      --code-file /tmp/code.txt --out /tmp/jira-candidates.json
"""

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import voice_corpus as vc
from voice_pr import Candidate, paragraphs

PLACEMENT = "jira-ticket"
LANGUAGE = "markdown"

# Beside the corpus, and machine-local for the same reason: it holds ticket text.
DEFAULT_DRAFTS = vc.DEFAULT_CORPUS.parent / "jira-drafts"


def extract(
    draft: str | None, current: str, *, code: str, path: str
) -> tuple[list[Candidate], list[Candidate]]:
    """(voice, deleted): what Max wrote into the description, and what he cut.

    `code` is what the describing subagent sees in place of the description --
    the summary, issue type and parent -- so it must not contain the description.
    """
    before = paragraphs(draft) if draft is not None else []
    after = paragraphs(current)
    written = [p for p in after if p not in before]
    voice = [Candidate("\n\n".join(written), PLACEMENT, LANGUAGE, code, path)] if written else []
    deleted = [Candidate(p, PLACEMENT, LANGUAGE, code, path) for p in before if p not in after]
    return voice, deleted


def _draft_path(drafts: Path, key: str) -> Path:
    return drafts / f"{key}.md"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--drafts", type=Path, default=DEFAULT_DRAFTS)
    sub = ap.add_subparsers(dest="cmd", required=True)

    draft = sub.add_parser("draft", help="record the description Claude just wrote")
    draft.add_argument("key")
    draft.add_argument("--description-file", required=True, type=Path)

    ext = sub.add_parser("extract", help="what Max wrote since Claude's last draft")
    ext.add_argument("key")
    ext.add_argument("--description-file", required=True, type=Path)
    ext.add_argument("--code-file", required=True, type=Path)
    ext.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    path = _draft_path(args.drafts, args.key)
    current = args.description_file.read_text()

    if args.cmd == "draft":
        args.drafts.mkdir(parents=True, exist_ok=True)
        path.write_text(current)
        return 0

    previous = path.read_text() if path.exists() else None
    voice, deleted = extract(previous, current, code=args.code_file.read_text(), path=args.key)
    with open(args.out, "w") as fh:
        json.dump(
            {"commit": args.key,
             "voice": [dataclasses.asdict(c) for c in voice],
             "deleted": [dataclasses.asdict(c) for c in deleted]},
            fh, indent=2,
        )
    for label, group in (("voice", voice), ("deleted", deleted)):
        print(f"-- {label} ({len(group)}) --")
        for c in group:
            print(f"{c.path} {c.comment!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

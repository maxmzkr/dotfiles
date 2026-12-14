#!/usr/bin/env python3
"""Tests for voice_jira.

Each test builds the draft and current description its assertions depend on. The
draft is what Claude wrote, `None` when Claude never wrote one, and everything the
current text has beyond it is the provenance claim under test.
"""

import json
import tempfile
import unittest
from pathlib import Path

import voice_jira as vj


def run(draft, current):
    return vj.extract(draft, current, code="Story: summary", path="PROJ-1")


class TestExtract(unittest.TestCase):
    def test_a_rewritten_paragraph_is_voice_and_the_draft_paragraph_is_deleted(self):
        voice, deleted = run(
            "## Background\n\nA long draft paragraph.\n",
            "## Background\n\nShort and his.\n",
        )

        self.assertEqual(["Short and his."], [c.comment for c in voice])
        self.assertEqual(["A long draft paragraph."], [c.comment for c in deleted])

    def test_an_untouched_draft_yields_nothing(self):
        voice, deleted = run("Draft.\n\nMore draft.", "Draft.\n\nMore draft.")

        self.assertEqual([], voice)
        self.assertEqual([], deleted)

    def test_a_ticket_with_no_draft_is_voice_in_full(self):
        voice, deleted = run(None, "## Background\n\nAll his.")

        self.assertEqual(["## Background\n\nAll his."], [c.comment for c in voice])
        self.assertEqual([], deleted)

    def test_candidates_carry_the_jira_placement(self):
        voice, _ = run(None, "His.")

        self.assertEqual([("jira-ticket", "markdown", "PROJ-1")],
                         [(c.placement, c.language, c.path) for c in voice])


class TestDraftLedger(unittest.TestCase):
    def test_extract_compares_against_the_last_recorded_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "draft.md").write_text("Draft.")
            (tmp / "current.md").write_text("Draft.\n\nHis addition.")
            (tmp / "code.txt").write_text("Story: summary")
            drafts = tmp / "drafts"

            vj.main(["--drafts", str(drafts), "draft", "PROJ-1",
                     "--description-file", str(tmp / "draft.md")])
            vj.main(["--drafts", str(drafts), "extract", "PROJ-1",
                     "--description-file", str(tmp / "current.md"),
                     "--code-file", str(tmp / "code.txt"),
                     "--out", str(tmp / "out.json")])

            out = json.loads((tmp / "out.json").read_text())
            self.assertEqual(["His addition."], [c["comment"] for c in out["voice"]])
            self.assertEqual("PROJ-1", out["commit"])


if __name__ == "__main__":
    unittest.main()

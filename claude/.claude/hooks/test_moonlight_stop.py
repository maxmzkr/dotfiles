#!/usr/bin/env python3
"""Tests for the moonlight Stop hook.

Each test writes its own task file into a temp MOONLIGHT_DIR and drives main()
or the real script, so the stop file, the hook state and the Log append are
exercised against real files.
"""
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import moonlight_stop as ms

HOOK = Path(__file__).parent / "moonlight_stop.py"

OPEN = "# t\n\n## Leads\n- [ ] check the foo\n- [x] done one\n\n## Log\n"
SID = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"


def with_session(task: str, sid: str = SID) -> str:
    return task + f"\n## Sessions\n- 2026-12-14T15:04:32-05:00 moonlight-t {sid} (task)\n"


class Fixture:
    def __init__(self, test, task=OPEN, slug="t"):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "tasks").mkdir()
        self.slug = slug
        self.task = self.dir / "tasks" / f"{slug}.md"
        self.stop = self.dir / "tasks" / f"{slug}.stop"
        self.state = self.dir / "tasks" / f"{slug}.hookstate.json"
        if task is not None:
            self.write(task)

    def write(self, task):
        """Write a task file that lists SID under ## Sessions."""
        self.task.write_text(with_session(task))

    def run(self, slug="__default__", session=SID):
        slug = self.slug if slug == "__default__" else slug
        env = {"MOONLIGHT_DIR": str(self.dir)}
        if slug is not None:
            env["MOONLIGHT_TASK"] = slug
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": session}))):
                ms.main()
        return out.getvalue()

    def reason(self):
        out = self.run()
        return json.loads(out)["reason"] if out else None


class TestRules(unittest.TestCase):
    def test_non_moonlight_session_allowed_silently(self):
        fx = Fixture(self)
        self.assertEqual(fx.run(slug=None), "")

    def test_missing_task_file_allows(self):
        fx = Fixture(self, task=None)
        self.assertEqual(fx.run(), "")

    def test_open_lead_blocks_with_its_text(self):
        fx = Fixture(self)
        self.assertEqual(fx.reason(), "continue with: check the foo")

    def test_only_needs_max_leads_allows(self):
        fx = Fixture(self, "## Leads\n- [ ] ask about the budget needs-max\n")
        self.assertEqual(fx.run(), "")

    def test_unmeasured_finding_blocks(self):
        fx = Fixture(self, "## Leads\n- [x] a\n\n## Findings\n- saves $5k/mo (unmeasured)\n")
        self.assertEqual(fx.reason(), "continue with: saves $5k/mo (unmeasured)")

    def test_dead_and_done_leads_allow(self):
        fx = Fixture(self, "## Leads\n- [x] a\n- [-] b\n")
        self.assertEqual(fx.run(), "")

    def test_stop_file_allows_every_stop_and_stays(self):
        fx = Fixture(self)
        fx.stop.write_text("")
        self.assertEqual(fx.run(), "")
        self.assertEqual(fx.run(), "")
        self.assertTrue(fx.stop.exists())

    def test_no_leads_section_blocks_once_with_instruction(self):
        fx = Fixture(self, "# t\n\nnotes only\n")
        self.assertEqual(fx.reason(), "add a ## Leads checklist to the task file")
        fx.write("# t\n\n## Leads\n- [x] a\n")
        self.assertEqual(fx.run(), "")

    def test_three_blocks_without_change_allows_and_logs_stalled(self):
        fx = Fixture(self)
        for _ in range(3):
            self.assertIsNotNone(fx.reason())
        self.assertEqual(fx.run(), "")
        self.assertIn("stalled: no progress after 3 continues", fx.task.read_text().split("## Log")[1])

    def test_change_between_blocks_resets_counter(self):
        fx = Fixture(self)
        for i in range(5):
            self.assertIsNotNone(fx.reason())
            fx.write(OPEN + f"progress {i}\n")
        self.assertNotIn("stalled", fx.task.read_text())

    def test_malformed_state_file_does_not_crash(self):
        fx = Fixture(self)
        fx.state.write_text("{not json")
        self.assertEqual(fx.reason(), "continue with: check the foo")

    def test_unreadable_task_file_allows_silently(self):
        fx = Fixture(self)
        fx.task.write_bytes(b"\xff\xfe## Leads\n- [ ] x\n")
        self.assertEqual(fx.run(), "")

    def test_needs_max_is_a_whole_word(self):
        fx = Fixture(self, "## Leads\n- [ ] explain needs-maximal cases\n")
        self.assertEqual(fx.reason(), "continue with: explain needs-maximal cases")


class TestSessionIdentity(unittest.TestCase):
    """MOONLIGHT_TASK can leak into unrelated `claude --bg` sessions, so only a
    session listed under ## Sessions is held to the task."""

    def test_listed_session_blocks(self):
        fx = Fixture(self)
        self.assertEqual(json.loads(fx.run(session=SID))["reason"], "continue with: check the foo")

    def test_listed_session_matches_case_insensitively(self):
        fx = Fixture(self)
        self.assertNotEqual(fx.run(session=SID.upper()), "")

    def test_unlisted_session_allows_and_touches_nothing(self):
        fx = Fixture(self)
        fx.stop.write_text("")
        before = fx.task.read_text()
        for _ in range(4):
            self.assertEqual(fx.run(session=OTHER), "")
        self.assertFalse(fx.state.exists())
        self.assertTrue(fx.stop.exists())
        self.assertEqual(fx.task.read_text(), before)

    def test_short_id_is_not_a_match(self):
        fx = Fixture(self)
        self.assertEqual(fx.run(session=SID[:8]), "")
        self.assertFalse(fx.state.exists())

    def test_missing_or_malformed_session_id_allows(self):
        fx = Fixture(self)
        for raw in ("{}", "not json", json.dumps({"session_id": 5})):
            out = io.StringIO()
            env = {"MOONLIGHT_DIR": str(fx.dir), "MOONLIGHT_TASK": "t"}
            with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
                with mock.patch("sys.stdin", io.StringIO(raw)):
                    ms.main()
            self.assertEqual(out.getvalue(), "")
        self.assertFalse(fx.state.exists())

    def test_state_from_another_session_does_not_count(self):
        fx = Fixture(self)
        fx.state.write_text(json.dumps({"hash": ms.content_hash(fx.task.read_text()),
                                        "blocks": 3, "session": OTHER}))
        self.assertEqual(fx.reason(), "continue with: check the foo")
        self.assertNotIn("stalled", fx.task.read_text())


class TestParse(unittest.TestCase):
    def test_parse_leads_states_and_tag(self):
        leads = ms.parse_leads("## Leads\n- [ ] a\n- [x] b\n- [-] c\n- [ ] d needs-max\n## Log\n- [ ] no\n")
        self.assertEqual(
            leads,
            [ms.Lead("open", "a", False), ms.Lead("done", "b", False),
             ms.Lead("dead", "c", False), ms.Lead("open", "d needs-max", True)],
        )

    def test_parse_leads_none_without_section(self):
        self.assertIsNone(ms.parse_leads("# t\n"))


class TestEndToEnd(unittest.TestCase):
    def test_end_to_end_via_subprocess(self):
        fx = Fixture(self)
        env = {**os.environ, "MOONLIGHT_DIR": str(fx.dir), "MOONLIGHT_TASK": "t"}
        p = subprocess.run([str(HOOK)], input=json.dumps({"session_id": SID, "stop_hook_active": True}),
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout), {"decision": "block", "reason": "continue with: check the foo"})
        env.pop("MOONLIGHT_TASK")
        p = subprocess.run([str(HOOK)], input="{}", capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, p.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Tests for the merge method hook.

The hook's whole contract is "ask once": a non-rebase merge is denied the first
time and the identical retry passes, so the tests drive it through `decide` with
a real state directory rather than checking detection alone.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import merge_method_check as chk

HOOK = Path(__file__).parent / "merge_method_check.py"


class TestDetection(unittest.TestCase):
    def test_rebase_merge_passes(self):
        self.assertIsNone(chk.bash_violation("gh pr merge 1 --rebase"))

    def test_short_rebase_flag_passes(self):
        self.assertIsNone(chk.bash_violation("gh pr merge -r 1"))

    def test_auto_rebase_passes(self):
        self.assertIsNone(chk.bash_violation("gh pr merge 2 --auto --rebase"))

    def test_squash_is_caught(self):
        self.assertEqual(chk.bash_violation("gh pr merge 1 --squash"), "`--squash`")

    def test_merge_commit_is_caught(self):
        self.assertEqual(chk.bash_violation("gh pr merge 1 -m"), "`-m`")

    def test_no_method_is_caught(self):
        self.assertEqual(chk.bash_violation("gh pr merge 1 --auto"), "no merge method")

    def test_disabling_auto_merge_is_not_a_merge(self):
        self.assertIsNone(chk.bash_violation("gh pr merge 1 --disable-auto"))

    def test_squash_after_cd_is_caught(self):
        self.assertEqual(chk.bash_violation("cd /repo && gh pr merge 1 --squash"), "`--squash`")

    def test_other_gh_commands_are_ignored(self):
        self.assertIsNone(chk.bash_violation("gh pr view 1 --json mergeMethod"))

    def test_prose_mentioning_squash_is_ignored(self):
        self.assertIsNone(chk.bash_violation("echo 'gh pr merge --squash is not how we merge'"))

    def test_mcp_rebase_passes(self):
        self.assertIsNone(chk.violation("mcp__gh__merge_pull_request", {"merge_method": "rebase"}))

    def test_mcp_without_method_is_caught(self):
        self.assertIsNotNone(chk.violation("mcp__gh__merge_pull_request", {"pullNumber": 1}))


class TestAsksOnce(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(chk, "STATE_DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_identical_retry_passes(self):
        cmd = {"command": "gh pr merge 1 --squash"}
        self.assertIsNotNone(chk.decide("Bash", cmd, "s1"))
        self.assertIsNone(chk.decide("Bash", cmd, "s1"))

    def test_retry_with_a_new_description_passes(self):
        chk.decide("Bash", {"command": "gh pr merge 1 --squash", "description": "Merge"}, "s1")
        self.assertIsNone(
            chk.decide("Bash", {"command": "gh pr merge 1 --squash", "description": "Retry"}, "s1"))

    def test_the_ask_resets_after_the_retry(self):
        cmd = {"command": "gh pr merge 1 --squash"}
        chk.decide("Bash", cmd, "s1")
        chk.decide("Bash", cmd, "s1")
        self.assertIsNotNone(chk.decide("Bash", cmd, "s1"))

    def test_a_different_pr_is_asked_about_separately(self):
        chk.decide("Bash", {"command": "gh pr merge 1 --squash"}, "s1")
        self.assertIsNotNone(chk.decide("Bash", {"command": "gh pr merge 2 --squash"}, "s1"))

    def test_another_session_is_asked_separately(self):
        cmd = {"command": "gh pr merge 1 --squash"}
        chk.decide("Bash", cmd, "s1")
        self.assertIsNotNone(chk.decide("Bash", cmd, "s2"))

    def test_rebase_never_touches_state(self):
        self.assertIsNone(chk.decide("Bash", {"command": "gh pr merge 1 --rebase"}, "s1"))
        self.assertEqual(list(chk.STATE_DIR.iterdir()), [])


class TestHookProcess(unittest.TestCase):
    def run_hook(self, payload, home):
        out = subprocess.run([sys.executable, "-S", str(HOOK)], input=json.dumps(payload),
                             capture_output=True, text=True, env={"HOME": home}, timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else None

    def test_denies_then_allows_through_the_real_entry_point(self):
        with tempfile.TemporaryDirectory() as home:
            payload = {"tool_name": "Bash", "session_id": "s1",
                       "tool_input": {"command": "gh pr merge 1 --squash"}}
            first = self.run_hook(payload, home)
            self.assertEqual(first["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertIn("--rebase", first["hookSpecificOutput"]["permissionDecisionReason"])
            self.assertIsNone(self.run_hook(payload, home))

    def test_garbage_input_fails_open(self):
        with tempfile.TemporaryDirectory() as home:
            out = subprocess.run([sys.executable, "-S", str(HOOK)], input="not json",
                                 capture_output=True, text=True, env={"HOME": home}, timeout=10)
            self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()

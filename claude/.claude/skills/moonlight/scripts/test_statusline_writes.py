import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

STATUSLINE = Path(__file__).resolve().parents[3] / "statusline.sh"


def run_statusline(payload, home, cache_dir=None):
    env = dict(os.environ, HOME=str(home))
    env.pop("MOONLIGHT_CACHE_DIR", None)
    if cache_dir is not None:
        env["MOONLIGHT_CACHE_DIR"] = str(cache_dir)
    return subprocess.run(
        ["sh", str(STATUSLINE)], input=json.dumps(payload), text=True,
        capture_output=True, env=env, timeout=30,
    )


def payload(**extra):
    base = {
        "session_id": "sess-1",
        "workspace": {"current_dir": "/tmp/x"},
        "model": {"display_name": "M"},
        "context_window": {"used_percentage": 42.5, "total_input_tokens": 1000,
                           "context_window_size": 200000},
    }
    base.update(extra)
    return base


class StatuslineWritesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.cache = self.home / ".cache" / "claude"

    def test_writes_usage_when_rate_limits_present(self):
        rl = {"five_hour": {"used_percentage": 12.5, "resets_at": 1800000000},
              "seven_day": {"used_percentage": 30, "resets_at": 1800500000}}
        r = run_statusline(payload(rate_limits=rl), self.home)
        self.assertEqual(r.returncode, 0)
        got = json.loads((self.cache / "usage.json").read_text())
        observed = got.pop("observed_at")
        self.assertIsInstance(observed, int)
        self.assertEqual(got, rl)

    def test_does_not_touch_usage_without_rate_limits(self):
        self.cache.mkdir(parents=True)
        (self.cache / "usage.json").write_text('{"keep": true}')
        r = run_statusline(payload(), self.home)
        self.assertEqual(r.returncode, 0)
        self.assertEqual((self.cache / "usage.json").read_text(), '{"keep": true}')

    def test_writes_session_context_by_session_id(self):
        r = run_statusline(payload(), self.home)
        self.assertEqual(r.returncode, 0)
        got = json.loads((self.cache / "sessions" / "sess-1.json").read_text())
        self.assertEqual(got["used_percentage"], 42.5)
        self.assertIsInstance(got["observed_at"], int)

    def test_honors_moonlight_cache_dir(self):
        other = self.home / "elsewhere"
        run_statusline(payload(), self.home, cache_dir=other)
        self.assertTrue((other / "sessions" / "sess-1.json").exists())
        self.assertFalse(self.cache.exists())

    def test_line_still_prints_when_cache_dir_unwritable(self):
        blocker = self.home / "file"
        blocker.write_text("x")
        r = run_statusline(payload(), self.home, cache_dir=blocker / "sub")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.strip())

    def seed_usage(self, usage):
        self.cache.mkdir(parents=True, exist_ok=True)
        (self.cache / "usage.json").write_text(json.dumps(usage))

    def read_usage(self):
        return json.loads((self.cache / "usage.json").read_text())

    def test_null_window_is_omitted(self):
        rl = {"five_hour": {"used_percentage": 5, "resets_at": 1800000000}}
        run_statusline(payload(rate_limits=rl), self.home)
        self.assertNotIn("seven_day", self.read_usage())

    def test_empty_rate_limits_writes_nothing(self):
        run_statusline(payload(rate_limits={}), self.home)
        self.assertFalse((self.cache / "usage.json").exists())

    def test_rejected_session_id_writes_nothing(self):
        run_statusline(payload(session_id="../x"), self.home)
        self.assertFalse((self.cache / "sessions").exists())
        self.assertFalse((self.cache / "x.json").exists())

    def test_idle_payload_does_not_overwrite_higher_value(self):
        old = {"five_hour": {"used_percentage": 50, "resets_at": 1800000000},
               "observed_at": 111}
        self.seed_usage(old)
        rl = {"five_hour": {"used_percentage": 10, "resets_at": 1800000000}}
        run_statusline(payload(rate_limits=rl), self.home)
        self.assertEqual(self.read_usage(), old)

    def test_later_resets_at_replaces_higher_old_value(self):
        self.seed_usage({"five_hour": {"used_percentage": 90, "resets_at": 1800000000},
                         "observed_at": 111})
        rl = {"five_hour": {"used_percentage": 3, "resets_at": 1800018000}}
        run_statusline(payload(rate_limits=rl), self.home)
        got = self.read_usage()
        self.assertEqual(got["five_hour"], rl["five_hour"])
        self.assertGreater(got["observed_at"], 111)

    def test_windows_merge_independently(self):
        self.seed_usage({"five_hour": {"used_percentage": 50, "resets_at": 1800000000},
                         "seven_day": {"used_percentage": 10, "resets_at": 1800500000},
                         "observed_at": 111})
        rl = {"five_hour": {"used_percentage": 10, "resets_at": 1800000000},
              "seven_day": {"used_percentage": 20, "resets_at": 1800500000}}
        run_statusline(payload(rate_limits=rl), self.home)
        got = self.read_usage()
        self.assertEqual(got["five_hour"]["used_percentage"], 50)
        self.assertEqual(got["seven_day"]["used_percentage"], 20)

    def test_corrupt_existing_file_is_replaced(self):
        self.cache.mkdir(parents=True)
        (self.cache / "usage.json").write_text("not json")
        rl = {"five_hour": {"used_percentage": 5, "resets_at": 1800000000}}
        run_statusline(payload(rate_limits=rl), self.home)
        self.assertEqual(self.read_usage()["five_hour"], rl["five_hour"])

    def test_equal_payload_refreshes_observed_at(self):
        w = {"used_percentage": 50, "resets_at": 1800000000}
        self.seed_usage({"five_hour": w, "observed_at": 111})
        run_statusline(payload(rate_limits={"five_hour": w}), self.home)
        got = self.read_usage()
        self.assertEqual(got["five_hour"], w)
        self.assertGreater(got["observed_at"], 111)


if __name__ == "__main__":
    unittest.main()

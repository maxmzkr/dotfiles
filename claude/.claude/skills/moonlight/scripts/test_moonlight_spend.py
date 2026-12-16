#!/usr/bin/env python3
"""Tests for the moonlight BigQuery spend ledger. Each test builds the job
payload and config it asserts on; the ledger lives in a temp MOONLIGHT_DIR."""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import moonlight_spend as spend
from moonlight_gate import Config

TZ = ZoneInfo("America/Chicago")


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


class SpendCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"MOONLIGHT_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_total(self, night, total):
        d = Path(self.tmp.name) / "spend"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{night}.json").write_text(json.dumps({"total_usd": total, "jobs": []}))


class TestLedgerPath(unittest.TestCase):
    def test_empty_moonlight_dir_uses_the_default_not_cwd(self):
        with mock.patch.dict(os.environ, {"MOONLIGHT_DIR": "", "HOME": "/h"}):
            self.assertEqual(spend._ledger_path(at(2026, 12, 15, 3), Config()),
                             Path("/h/notes/moonlight/spend/2026-12-14.json"))


class TestJobCost(unittest.TestCase):
    def test_reservation_cost_from_slot_ms(self):
        self.assertAlmostEqual(spend.job_cost_usd(3_600_000, 0, True, Config()), 0.06)

    def test_ondemand_cost_from_bytes(self):
        self.assertAlmostEqual(spend.job_cost_usd(0, 2**40, False, Config()), 6.25)


class TestNightDate(unittest.TestCase):
    def test_night_date_before_midnight_and_after(self):
        cfg = Config()
        tue = spend.night_date(at(2026, 12, 15, 23, 0), cfg)
        wed = spend.night_date(at(2026, 12, 16, 3, 0), cfg)
        self.assertEqual(str(tue), "2026-12-15")
        self.assertEqual(str(wed), "2026-12-15")


class TestRecord(SpendCase):
    def test_record_accumulates_total(self):
        now = at(2026, 12, 15, 23, 0)
        job = {"statistics": {"totalSlotMs": "3600000",
                              "query": {"totalBytesBilled": "0"},
                              "reservation_id": "p:US.res"}}
        fetch = lambda ref: job
        c1 = spend.record("p:US.j1", fetch, Config(), now)
        total = spend.record("p:US.j2", fetch, Config(), now)[1]
        self.assertAlmostEqual(c1[0], 0.06)
        self.assertAlmostEqual(total, 0.12)
        ledger = json.loads((Path(self.tmp.name) / "spend" / "2026-12-15.json").read_text())
        self.assertEqual([j["job_id"] for j in ledger["jobs"]], ["j1", "j2"])
        self.assertEqual(ledger["jobs"][0]["project"], "p")


    def test_record_bills_job_without_reservation_at_ondemand_rate(self):
        now = at(2026, 12, 15, 23, 0)
        job = {"statistics": {"totalSlotMs": "9999",
                              "query": {"totalBytesBilled": str(2**40)}}}
        usd, total = spend.record("p:US.j1", lambda ref: job, Config(), now)
        self.assertAlmostEqual(usd, 6.25)
        self.assertAlmostEqual(total, 6.25)

    def test_record_detects_reservation_from_configuration(self):
        now = at(2026, 12, 15, 23, 0)
        job = {"configuration": {"reservation": "p:US.res"},
               "statistics": {"totalSlotMs": "3600000",
                              "query": {"totalBytesBilled": str(2**40)}}}
        usd, _ = spend.record("p:US.j1", lambda ref: job, Config(), now)
        self.assertAlmostEqual(usd, 0.06)

    def test_record_bills_free_pipeline_pool_job_at_zero(self):
        now = at(2026, 12, 15, 23, 0)
        job = {"configuration": {"jobType": "LOAD"},
               "statistics": {"reservation_id": "default-pipeline",
                              "totalSlotMs": "38646663"}}
        usd, total = spend.record("p:US.j1", lambda ref: job, Config(), now)
        self.assertEqual(usd, 0.0)
        self.assertEqual(total, 0.0)


class TestCli(unittest.TestCase):
    def test_malformed_estimate_exits_2(self):
        self.assertEqual(spend.main(["x", "allow", "abc"]), 2)

    def test_malformed_ref_exits_2(self):
        self.assertEqual(spend.main(["x", "record", "nonsense"]), 2)


class TestAllow(SpendCase):
    def test_allow_refuses_over_nightly_budget(self):
        now = at(2026, 12, 15, 23, 0)
        self.write_total("2026-12-15", 9.5)
        self.assertEqual(spend.allow(1.0, Config(), now)[0], 3)
        self.assertEqual(spend.allow(0.5, Config(), now)[0], 0)


if __name__ == "__main__":
    unittest.main()

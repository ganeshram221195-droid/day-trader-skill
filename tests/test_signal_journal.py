import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "signal_journal", ROOT / "trader-india" / "signal_journal.py"
)
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)


class SignalJournalTests(unittest.TestCase):
    def report(self):
        return {
            "strategy": "orb", "interval_minutes": 5, "paper": True,
            "live_trading_enabled": False,
            "results": [
                {"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "status": "TRIGGERED",
                 "latest_bar": {"timestamp": "2026-12-28T09:35:00+05:30"},
                 "signal_check": {"status": "TRIGGERED", "opening_range_high": 102,
                                  "opening_range_low": 98,
                                  "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103}},
                 "trade_plan": {"status": "PLAN_READY", "execution": "MANUAL_ONLY",
                                 "exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016"}},
                {"exchange": "NSE", "symbol": "BBB", "isin": "INE456B01018", "status": "NO_BREAKOUT",
                 "latest_bar": {"timestamp": "2026-12-28T09:35:00+05:30"},
                 "signal_check": {"status": "NO_BREAKOUT", "opening_range_high": 202,
                                  "opening_range_low": 198, "trigger": None}},
            ],
        }

    def test_records_triggered_and_no_breakout_observations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            result = journal.record_report(self.report(), path)
            self.assertEqual(result["new_records"], 2)
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            records = [json.loads(line) for line in lines]
            self.assertEqual({r["signal_status"] for r in records}, {"TRIGGERED", "NO_BREAKOUT"})
            self.assertEqual(records[0]["strategy"], "ORB")

    def test_repeated_scan_is_deduplicated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            first = journal.record_report(self.report(), path)
            second = journal.record_report(self.report(), path)
            self.assertEqual(first["new_records"], 2)
            self.assertEqual(second["new_records"], 0)
            self.assertEqual(second["duplicates_skipped"], 2)
            self.assertEqual(second["observations_skipped"], 0)
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)

    def test_rejects_missing_or_malformed_stable_isin(self):
        for invalid in (None, 123, "INE123", "US1234567890", "INE123A0101 "):
            report = self.report()
            report["results"][0]["isin"] = invalid
            with self.subTest(isin=invalid), tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(journal.SignalJournalError, "valid ISIN"):
                    journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_dedupe_identity_includes_isin(self):
        report = self.report()
        report["results"][1]["symbol"] = "AAA"
        report["results"][1]["isin"] = "INE456B01018"
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            result = journal.record_report(report, path)
            self.assertEqual(result["new_records"], 2)
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual({record["isin"] for record in records},
                             {"INE123A01016", "INE456B01018"})

    def test_rejects_ready_plan_with_mismatched_listing_identity(self):
        cases = (
            {"exchange": "BSE", "symbol": "AAA", "isin": "INE123A01016"},
            {"exchange": "NSE", "symbol": "BBB", "isin": "INE123A01016"},
            {"exchange": "NSE", "symbol": "AAA", "isin": "INE456B01018"},
            {"exchange": "NSE", "symbol": "AAA"},
        )
        for identity in cases:
            report = self.report()
            report["results"][0]["trade_plan"] = dict(
                status="PLAN_READY", execution="MANUAL_ONLY", **identity
            )
            with self.subTest(identity=identity), tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(journal.SignalJournalError, "identity"):
                    journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_live_enabled_or_non_paper_report_rejected(self):
        report = self.report()
        report["live_trading_enabled"] = True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(journal.SignalJournalError, "paper-only"):
                journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_non_orb_report_rejected(self):
        report = self.report()
        report["strategy"] = "data"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(journal.SignalJournalError, "Only ORB"):
                journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_missing_candle_timestamp_is_skipped(self):
        report = self.report()
        report["results"][0]["latest_bar"] = None
        report["results"][0]["signal_check"]["trigger"] = None
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            result = journal.record_report(report, path)
            self.assertEqual(result["new_records"], 1)
            self.assertEqual(result["duplicates_skipped"], 0)
            self.assertEqual(result["observations_skipped"], 1)

    def test_malformed_existing_journal_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            path.write_text("not-json\n", encoding="utf-8")
            with self.assertRaisesRegex(journal.SignalJournalError, "Invalid JSON"):
                journal.record_report(self.report(), path)


if __name__ == "__main__":
    unittest.main()

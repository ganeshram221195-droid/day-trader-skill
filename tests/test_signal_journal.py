import concurrent.futures
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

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

    def test_rejects_invalid_scan_interval_metadata(self):
        for invalid in (0, -5, True, False, "5", 5.0, None):
            report = self.report()
            report["interval_minutes"] = invalid
            with self.subTest(interval_minutes=invalid), tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(journal.SignalJournalError, "positive integer"):
                    journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_defaults_missing_scan_interval_to_five_minutes(self):
        report = self.report()
        del report["interval_minutes"]
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            journal.record_report(report, path)
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual({record["interval_minutes"] for record in records}, {5})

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

    def test_rejects_malformed_latest_bar_and_trigger_objects(self):
        cases = (("latest_bar", "not-an-object"), ("trigger", ["bad"]))
        for field, value in cases:
            report = self.report()
            if field == "latest_bar":
                report["results"][0][field] = value
            else:
                report["results"][0]["signal_check"][field] = value
            with self.subTest(field=field), tempfile.TemporaryDirectory() as folder:
                with self.assertRaisesRegex(journal.SignalJournalError, "must be an object or null"):
                    journal.record_report(report, pathlib.Path(folder) / "signals.jsonl")

    def test_malformed_existing_journal_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            path.write_text("not-json\n", encoding="utf-8")
            with self.assertRaisesRegex(journal.SignalJournalError, "Invalid JSON"):
                journal.record_report(self.report(), path)


    def test_concurrent_duplicate_scans_append_each_observation_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            report = self.report()
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(
                    lambda _: journal.record_report(report, path), range(8)
                ))
            self.assertEqual(sum(item["new_records"] for item in results), 2)
            self.assertEqual(sum(item["duplicates_skipped"] for item in results), 14)
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertTrue(all(isinstance(json.loads(line), dict) for line in lines))


    def test_non_finite_signal_values_are_rejected_without_creating_journal(self):
        report = self.report()
        report["results"][0]["signal_check"]["opening_range_high"] = float("nan")
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            with self.assertRaisesRegex(journal.SignalJournalError, "Cannot serialize"):
                journal.record_report(report, path)
            self.assertFalse(path.exists())

    def test_partial_append_failure_rolls_back_to_previous_valid_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            journal.record_report(self.report(), path)
            original = path.read_bytes()
            changed = self.report()
            changed["results"][0]["signal_check"]["trigger"]["time"] = (
                "2026-12-28T09:40:00+05:30"
            )
            real_write = journal.os.write
            calls = {"count": 0}

            def fail_after_partial_write(fd, data):
                calls["count"] += 1
                if calls["count"] == 1:
                    return real_write(fd, data[:7])
                raise OSError("simulated disk write failure")

            with mock.patch.object(journal.os, "write", side_effect=fail_after_partial_write):
                with self.assertRaisesRegex(journal.SignalJournalError, "Cannot append"):
                    journal.record_report(changed, path)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)


    def test_refuses_symlink_journal_without_modifying_target(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "real.jsonl"
            alias = pathlib.Path(folder) / "alias.jsonl"
            target.write_text("", encoding="utf-8")
            try:
                alias.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation is unavailable on this platform")
            with self.assertRaisesRegex(journal.SignalJournalError, "symlink"):
                journal.record_report(self.report(), alias)
            self.assertEqual(target.read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()

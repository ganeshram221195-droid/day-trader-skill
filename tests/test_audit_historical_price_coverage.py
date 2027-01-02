import contextlib
import hashlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "audit_historical_price_coverage",
    ROOT / "trader-india" / "audit_historical_price_coverage.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def universe():
    return {
        "schema_version": 1, "universe_name": "TEST INDEX", "exchange": "NSE",
        "coverage_from": "2026-01-01", "coverage_to": "2026-01-31",
        "coverage_verified": True, "coverage_source": "https://example.com/universe",
        "memberships": [
            {"exchange": "NSE", "symbol": "AAA", "isin": "INE000A01011",
             "instrument_key": "NSE_EQ|INE000A01011", "instrument_key_verified": True,
             "effective_from": "2026-01-01", "effective_to": "2026-01-31",
             "verified": True, "source": "https://example.com/a"},
            {"exchange": "NSE", "symbol": "BBB", "isin": "INE000B01011",
             "instrument_key": None, "instrument_key_verified": False,
             "effective_from": "2026-01-10", "effective_to": "2026-01-31",
             "verified": True, "source": "https://example.com/b"},
        ],
    }


def candle(symbol="AAA", day="2026-01-05", isin="INE000A01011", key="NSE_EQ|INE000A01011"):
    row = {"timestamp": day + "T09:15:00+05:30", "exchange": "NSE", "symbol": symbol,
           "open": 100, "high": 101, "low": 99, "close": 100, "volume": 100}
    if isin is not None:
        row["isin"] = isin
    if key is not None:
        row["instrument_key"] = key
    return row


class HistoricalPriceCoverageTests(unittest.TestCase):
    def test_rejects_non_string_universe_exchange(self):
        doc = universe()
        doc["exchange"] = 123
        with self.assertRaisesRegex(audit.PriceCoverageError, "Universe exchange"):
            audit.audit_price_coverage(doc, {"candles": []})

    def test_rejects_invalid_dataset_provider(self):
        for provider in (123, "", "   "):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(audit.PriceCoverageError, "provider"):
                    audit.audit_price_coverage(universe(), {"provider": provider, "candles": []})

    def test_rejects_record_count_mismatch_or_invalid_type(self):
        for value in (0, 2, True, "1"):
            with self.subTest(record_count=value):
                with self.assertRaisesRegex(audit.PriceCoverageError, "record_count"):
                    audit.audit_price_coverage(
                        universe(), {"record_count": value, "candles": [candle()]}
                    )

    def test_accepts_matching_record_count(self):
        result = audit.audit_price_coverage(
            universe(), {"record_count": 1, "candles": [candle()]}
        )
        self.assertEqual(result["members_with_any_observed_candles"], 1)

    def test_reports_member_without_any_price_observations(self):
        result = audit.audit_price_coverage(universe(), {"candles": [candle()]})
        self.assertEqual(result["members_with_any_observed_candles"], 1)
        self.assertFalse(result["membership_source_evidence_content_verified"])
        self.assertEqual(result["members_with_no_observed_candles"], 1)
        self.assertEqual(result["no_candle_members"][0]["symbol"], "BBB")
        self.assertFalse(result["price_history_completeness_verified"])
        self.assertFalse(result["safe_to_use_for_point_in_time_backtest"])

    def test_reports_verified_key_gap_for_historical_member(self):
        result = audit.audit_price_coverage(universe(), {"candles": [candle()]})
        self.assertEqual(result["members_missing_verified_current_instrument_key"], 1)
        self.assertEqual(result["missing_key_members"][0]["symbol"], "BBB")

    def test_rejects_isin_mismatch_and_does_not_count_candle(self):
        result = audit.audit_price_coverage(universe(), {"candles": [
            candle(isin="INE999Z01011")
        ]})
        self.assertEqual(result["identity_mismatch_candle_count"], 1)
        self.assertEqual(result["members"][0]["candle_count"], 0)
        self.assertIn("ISIN_MISMATCH", result["identity_mismatch_examples"][0]["reasons"])

    def test_rejects_non_string_exchange_and_symbol(self):
        for field in ("exchange", "symbol"):
            with self.subTest(field=field):
                row = candle()
                row[field] = 123
                with self.assertRaisesRegex(audit.PriceCoverageError, "string exchange and symbol"):
                    audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_non_string_optional_identity_fields(self):
        for field in ("isin", "instrument_key"):
            with self.subTest(field=field):
                row = candle()
                row[field] = 123
                with self.assertRaisesRegex(audit.PriceCoverageError, field + " must be a string"):
                    audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_malformed_instrument_key_when_archive_key_is_unverified(self):
        doc = universe()
        for member in doc["memberships"]:
            if member["symbol"] == "AAA":
                member["instrument_key"] = None
                member["instrument_key_verified"] = False
        for key in ("BSE_EQ|INE000A01011", "NSE_EQ|EXTRA|INE000A01011",
                    "NSE_EQ|INE000A01011 extra"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(audit.PriceCoverageError, "instrument_key"):
                    audit.audit_price_coverage(doc, {"candles": [candle(key=key)]})

    def test_rejects_instrument_key_mismatch(self):
        result = audit.audit_price_coverage(universe(), {"candles": [
            candle(key="NSE_EQ|INE999Z01011")
        ]})
        self.assertEqual(result["identity_mismatch_candle_count"], 1)
        self.assertIn("INSTRUMENT_KEY_MISMATCH", result["identity_mismatch_examples"][0]["reasons"])

    def test_counts_unidentified_candles_as_unverified(self):
        result = audit.audit_price_coverage(universe(), {"candles": [
            candle(isin=None, key=None)
        ]})
        self.assertEqual(result["candles_without_isin_or_instrument_key"], 1)
        self.assertFalse(result["safe_to_use_for_point_in_time_backtest"])

    def test_separates_out_of_membership_and_unknown_symbols(self):
        result = audit.audit_price_coverage(universe(), {"candles": [
            candle(symbol="BBB", day="2026-01-05", isin="INE000B01011", key=None), candle(symbol="ZZZ")
        ]})
        self.assertEqual(result["candles_outside_membership_intervals"], 1)
        self.assertEqual(result["candles_for_symbols_outside_archive"], 1)

    def test_unknown_and_out_of_membership_candles_fail_identity_presence_gate(self):
        doc = universe()
        doc["memberships"] = [doc["memberships"][0]]
        result = audit.audit_price_coverage(doc, {"candles": [
            candle(), candle(symbol="ZZZ", isin=None, key=None)
        ]})
        self.assertEqual(result["candles_for_symbols_outside_archive"], 1)
        self.assertFalse(result["identity_and_presence_checks_passed"])
        self.assertFalse(result["safe_to_use_for_point_in_time_backtest"])

    def test_out_of_membership_interval_fails_identity_presence_gate(self):
        doc = universe()
        result = audit.audit_price_coverage(doc, {"candles": [
            candle(), candle(symbol="BBB", day="2026-01-05",
                             isin="INE000B01011", key=None)
        ]})
        self.assertEqual(result["candles_outside_membership_intervals"], 1)
        self.assertFalse(result["identity_and_presence_checks_passed"])

    def test_rejects_naive_timestamp(self):
        row = candle()
        row["timestamp"] = "2026-01-05T09:15:00"
        with self.assertRaisesRegex(audit.PriceCoverageError, "timezone"):
            audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_out_of_session_timestamp_without_interval_metadata(self):
        row = candle()
        row["timestamp"] = "2026-01-05T15:30:00+05:30"
        with self.assertRaisesRegex(audit.PriceCoverageError, "outside the regular IST session"):
            audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_sub_minute_timestamp_without_interval_metadata(self):
        row = candle()
        row["timestamp"] = "2026-01-05T09:15:30+05:30"
        with self.assertRaisesRegex(audit.PriceCoverageError, "sub-minute precision"):
            audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_non_string_timestamp_and_oversized_ohlc(self):
        row = candle()
        row["timestamp"] = 20260105091500
        with self.assertRaisesRegex(audit.PriceCoverageError, "ISO timestamp"):
            audit.audit_price_coverage(universe(), {"candles": [row]})
        row = candle()
        row["open"] = 10 ** 10000
        with self.assertRaisesRegex(audit.PriceCoverageError, "invalid OHLC"):
            audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_rejects_non_string_coverage_date(self):
        doc = universe()
        doc["coverage_from"] = 20260101
        with self.assertRaisesRegex(audit.PriceCoverageError, "coverage_from"):
            audit.audit_price_coverage(doc, {"candles": []})

    def test_rejects_duplicate_candle(self):
        row = candle()
        with self.assertRaisesRegex(audit.PriceCoverageError, "Duplicate"):
            audit.audit_price_coverage(universe(), {"candles": [row, row.copy()]})

    def test_rejects_audit_range_outside_archive(self):
        with self.assertRaisesRegex(audit.PriceCoverageError, "does not cover"):
            audit.audit_price_coverage(universe(), {"candles": []}, "2025-12-31", "2026-01-31")

    def test_preserves_paper_only_flags(self):
        result = audit.audit_price_coverage(universe(), {"candles": [candle()]})
        self.assertIs(result["paper"], True)
        self.assertIs(result["live_trading_enabled"], False)

    def test_rejects_duplicate_candles_even_when_symbol_is_unmatched_or_out_of_range(self):
        unmatched = candle(symbol="ZZZ", isin=None, key=None)
        outside = candle(day="2026-02-05")
        for pair in ((unmatched, unmatched.copy()), (outside, outside.copy())):
            with self.subTest(symbol=pair[0]["symbol"], timestamp=pair[0]["timestamp"]):
                with self.assertRaisesRegex(audit.PriceCoverageError, "Duplicate"):
                    audit.audit_price_coverage(universe(), {"candles": list(pair)})

    def test_rejects_duplicate_candle_instants_across_timezone_offsets(self):
        first = candle()
        second = candle()
        second["timestamp"] = "2026-01-05T03:45:00+00:00"
        with self.assertRaisesRegex(audit.PriceCoverageError, "Duplicate"):
            audit.audit_price_coverage(universe(), {"candles": [first, second]})

    def test_cli_refuses_to_overwrite_input_or_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            shared = root / "shared.json"
            shared.write_text("preserve", encoding="utf-8")
            self.assertEqual(audit.main([
                "--universe", str(shared), "--input", str(shared), "--out", str(shared)
            ]), 1)
            self.assertEqual(shared.read_text(encoding="utf-8"), "preserve")

            universe_path = root / "universe.json"
            input_path = root / "input.json"
            output_path = root / "report.json"
            universe_path.write_text("{}", encoding="utf-8")
            input_path.write_text("{}", encoding="utf-8")
            output_path.write_text("preserve report", encoding="utf-8")
            self.assertEqual(audit.main([
                "--universe", str(universe_path), "--input", str(input_path),
                "--out", str(output_path)
            ]), 1)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "preserve report")

    def test_rejects_timestamp_with_invalid_timezone_offset(self):
        row = candle()
        row["timestamp"] = "2026-01-05T09:15:00+99:99"
        with self.assertRaisesRegex(audit.PriceCoverageError, "ISO timestamp"):
            audit.audit_price_coverage(universe(), {"candles": [row]})

    def test_evidence_byte_integrity_does_not_unlock_backtest_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            files = {
                "snapshot.json": b"snapshot bytes",
                "source.html": b"source evidence",
                "changes.json": b"no changes",
            }
            for name, data in files.items():
                (root / name).write_bytes(data)
            digest = lambda name: hashlib.sha256(files[name]).hexdigest()
            doc = universe()
            doc["coverage_from"] = "2026-01-31"
            doc["coverage_to"] = "2026-01-31"
            for member in doc["memberships"]:
                member["effective_from"] = "2026-01-31"
                member["effective_to"] = "2026-01-31"
            doc["source_manifest"] = {
                "snapshots": [{
                    "snapshot_date": "2026-01-31", "file": "snapshot.json",
                    "sha256": digest("snapshot.json"),
                    "source_urls": ["https://example.com/a", "https://example.com/b"],
                    "member_sources": {
                        "AAA|INE000A01011": "https://example.com/a",
                        "BBB|INE000B01011": "https://example.com/b",
                    },
                    "member_evidence": {
                        "AAA|INE000A01011": {"source_url": "https://example.com/a",
                            "evidence_file": "source.html", "sha256": digest("source.html")},
                        "BBB|INE000B01011": {"source_url": "https://example.com/b",
                            "evidence_file": "source.html", "sha256": digest("source.html")},
                    },
                    "evidence_files": {"source.html": digest("source.html")},
                    "member_count": 2,
                }],
                "changes_file": {
                    "file": "changes.json", "sha256": digest("changes.json"),
                    "event_count": 0, "evidence_files": {},
                },
            }
            doc["coverage_method"] = (
                "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS"
            )
            result = audit.audit_price_coverage(doc, {"candles": [candle(day="2026-01-31")]}, evidence_root=root)
            self.assertEqual(result["source_evidence_byte_integrity_status"], "VERIFIED")
            self.assertTrue(result["source_evidence_byte_integrity_verified"])
            self.assertEqual(result["source_evidence_files_checked"], 3)
            self.assertTrue(result["membership_source_evidence_content_verified"])
            self.assertTrue(result["membership_source_evidence_complete"])
            self.assertFalse(result["source_authority_verified"])
            self.assertFalse(result["membership_truth_independently_verified"])
            self.assertFalse(result["price_history_completeness_verified"])
            self.assertFalse(result["safe_to_use_for_point_in_time_backtest"])

    def test_evidence_status_is_not_checked_or_failed_without_unlocking_readiness(self):
        unchecked = audit.audit_price_coverage(universe(), {"candles": [candle()]})
        self.assertEqual(unchecked["source_evidence_byte_integrity_status"], "NOT_CHECKED")
        self.assertFalse(unchecked["membership_source_evidence_complete"])
        self.assertFalse(unchecked["safe_to_use_for_point_in_time_backtest"])
        with tempfile.TemporaryDirectory() as directory:
            failed = audit.audit_price_coverage(
                universe(), {"candles": [candle()]}, evidence_root=directory
            )
        self.assertEqual(failed["source_evidence_byte_integrity_status"], "FAILED")
        self.assertFalse(failed["membership_source_evidence_content_verified"])
        self.assertFalse(failed["source_authority_verified"])
        self.assertFalse(failed["safe_to_use_for_point_in_time_backtest"])

    def test_cli_reports_evidence_status_and_keeps_readiness_false(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            universe_path = root / "universe.json"
            input_path = root / "input.json"
            output_path = root / "report.json"
            evidence_root = root / "evidence"
            evidence_root.mkdir()
            doc = universe()
            universe_path.write_text(json.dumps(doc), encoding="utf-8")
            input_path.write_text(json.dumps({"candles": [candle()]}), encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                status = audit.main([
                    "--universe", str(universe_path), "--input", str(input_path),
                    "--evidence-root", str(evidence_root), "--out", str(output_path),
                ])
            self.assertEqual(status, 0)
            report = json.loads(output_path.read_text(encoding="utf-8"))
            summary = json.loads(stdout.getvalue())
            self.assertEqual(report["source_evidence_byte_integrity_status"], "FAILED")
            self.assertEqual(summary["source_evidence_byte_integrity_status"], "FAILED")
            self.assertFalse(report["source_authority_verified"])
            self.assertFalse(report["safe_to_use_for_point_in_time_backtest"])
            self.assertFalse(summary["safe_to_use_for_point_in_time_backtest"])


if __name__ == "__main__":
    unittest.main()

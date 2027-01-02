import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "audit_intraday_data", ROOT / "trader-india" / "audit_intraday_data.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def candle(time, volume=100):
    return {
        "timestamp": "2026-01-05T%s+05:30" % time,
        "exchange": "NSE", "symbol": "AAA",
        "open": 100, "high": 101, "low": 99, "close": 100,
        "volume": volume,
    }


class IntradayAuditTests(unittest.TestCase):
    def test_rejects_interval_that_does_not_divide_regular_session(self):
        for interval in (0, 7, 376, True, 5.0):
            with self.subTest(interval=interval):
                with self.assertRaisesRegex(audit.DataAuditError, "divisor of the 375-minute"):
                    audit.audit_report({"candles": []}, interval)

    def test_rejects_dataset_interval_mismatch(self):
        for declared in (15, True, 5.0, "5"):
            with self.subTest(declared_interval=declared):
                dataset = {"interval_minutes": declared, "candles": []}
                expected = "does not match" if declared == 15 else "positive JSON integer"
                with self.assertRaisesRegex(audit.DataAuditError, expected):
                    audit.audit_report(dataset, 5)

    def test_rejects_explicit_audit_interval_different_from_dataset(self):
        with self.assertRaisesRegex(audit.DataAuditError, "does not match"):
            audit.audit_report({"interval_minutes": 15, "candles": []}, 5)

    def test_rejects_non_string_timestamp(self):
        row = candle("09:15:00")
        row["timestamp"] = 20260105091500
        with self.assertRaisesRegex(audit.DataAuditError, "ISO timestamp"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_non_string_identity_fields(self):
        for field in ("exchange", "symbol", "isin"):
            with self.subTest(field=field):
                row = candle("09:15:00")
                row[field] = 123
                with self.assertRaisesRegex(audit.DataAuditError, "string"):
                    audit.audit_report({"candles": [row]}, 5)

    def test_rejects_invalid_dataset_provider(self):
        for provider in (123, "", "   "):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(audit.DataAuditError, "provider"):
                    audit.audit_report({"provider": provider, "candles": []}, 5)

    def test_reports_missing_interval_without_filling_it(self):
        dataset = {"provider": "Upstox", "candles": [
            candle("09:15:00"), candle("09:25:00")
        ]}
        result = audit.audit_report(dataset, 5)
        self.assertEqual(result["session_count_audited"], 1)
        session = result["sessions"][0]
        self.assertEqual(session["expected_intervals"], 75)
        self.assertEqual(session["observed_intervals"], 2)
        self.assertEqual(session["missing_interval_count"], 73)
        self.assertIn("2026-01-05T09:20:00+05:30", session["missing_timestamps"])
        self.assertEqual(result["calendar_policy"], "WEEKENDS_ONLY_NO_HOLIDAY_VERIFICATION")

    def test_reports_a_whole_missing_session_from_collector_metadata(self):
        dataset = {
            "date_range": {"from": "2026-01-05", "to": "2026-01-05"},
            "requested_instruments": [{"exchange": "NSE", "symbol": "AAA", "isin": "INE000A01001"}],
            "candles": [],
        }
        result = audit.audit_report(dataset, 5)
        self.assertEqual(result["session_count_audited"], 1)
        self.assertEqual(result["sessions_with_no_candles_observed"], 1)
        session = result["sessions"][0]
        self.assertEqual(session["observed_intervals"], 0)
        self.assertEqual(session["missing_interval_count"], 75)
        self.assertEqual(session["session_status"],
                         "NO_CANDLES_OBSERVED_POSSIBLE_CLOSED_DAY_OR_DATA_GAP")
        self.assertIn("may also be holidays", result["interpretation"])

    def test_unverified_calendar_cannot_suppress_possible_missing_sessions(self):
        calendar_document = {
            "schema_version": 1, "year": 2026,
            "exchanges": {
                "NSE": {"closed_dates": ["2026-01-05"], "special_sessions": []},
                "BSE": {"closed_dates": [], "special_sessions": []},
            },
        }
        dataset = {
            "date_range": {"from": "2026-01-05", "to": "2026-01-06"},
            "requested_instruments": [{"exchange": "NSE", "symbol": "AAA"}],
            "candles": [],
        }
        result = audit.audit_report(dataset, 5, calendar_document)
        self.assertEqual(
            [item["date"] for item in result["sessions"]],
            ["2026-01-05", "2026-01-06"],
        )
        self.assertFalse(result["calendar_exclusions_applied"])
        self.assertFalse(result["calendar_source_authority_verified"])
        self.assertFalse(result["calendar_completeness_verified"])
        self.assertFalse(result["session_completeness_verified"])
        self.assertFalse(result["backtest_ready"])

    def test_rejects_candles_outside_requested_date_range_metadata(self):
        dataset = {
            "date_range": {"from": "2026-01-05", "to": "2026-01-05"},
            "requested_instruments": [{"exchange": "NSE", "symbol": "AAA", "isin": "INE000A01001"}],
            "candles": [candle("09:15:00")],
        }
        dataset["candles"][0]["timestamp"] = "2026-01-06T09:15:00+05:30"
        dataset["candles"][0]["isin"] = "INE000A01001"
        with self.assertRaisesRegex(audit.DataAuditError, "outside dataset date_range"):
            audit.audit_report(dataset, 5)

    def test_rejects_candles_for_unrequested_instrument(self):
        dataset = {
            "date_range": {"from": "2026-01-05", "to": "2026-01-05"},
            "requested_instruments": [{"exchange": "NSE", "symbol": "AAA", "isin": "INE000A01001"}],
            "candles": [candle("09:15:00")],
        }
        dataset["candles"][0]["symbol"] = "ZZZ"
        dataset["candles"][0]["isin"] = "INE000Z01001"
        with self.assertRaisesRegex(audit.DataAuditError, "absent from requested_instruments"):
            audit.audit_report(dataset, 5)

    def test_rejects_malformed_requested_instrument_metadata(self):
        dataset = {
            "date_range": {"from": "2026-01-05", "to": "2026-01-05"},
            "requested_instruments": [{"exchange": "NSE", "symbol": "AAA"},
                                      {"exchange": "NSE", "symbol": "AAA"}],
            "candles": [],
        }
        with self.assertRaisesRegex(audit.DataAuditError, "duplicate requested"):
            audit.audit_report(dataset, 5)

    def test_counts_zero_volume_separately_from_missing_timestamps(self):
        dataset = {"candles": [candle("09:15:00", 0), candle("09:20:00", 100)]}
        result = audit.audit_report(dataset, 5)
        session = result["sessions"][0]
        self.assertEqual(session["zero_volume_count"], 1)
        self.assertEqual(session["missing_interval_count"], 73)
        self.assertEqual(session["zero_volume_timestamps"], ["2026-01-05T09:15:00+05:30"])

    def test_weekends_are_not_audited_as_regular_sessions(self):
        dataset = {"candles": [candle("09:15:00").copy()]}
        dataset["candles"][0]["timestamp"] = "2026-01-03T09:15:00+05:30"
        result = audit.audit_report(dataset, 5)
        self.assertEqual(result["session_count_audited"], 0)

    def test_provided_calendar_is_not_mislabeled_as_source_verified(self):
        calendar_document = {
            "schema_version": 1, "year": 2026,
            "exchanges": {
                "NSE": {"closed_dates": [], "special_sessions": []},
                "BSE": {"closed_dates": [], "special_sessions": []},
            },
        }
        result = audit.audit_report(
            {"candles": [candle("09:15:00")]}, 5, calendar_document
        )
        self.assertEqual(
            result["calendar_policy"],
            "PROVIDED_CALENDAR_VALIDATED_BUT_NOT_USED_SOURCE_UNVERIFIED",
        )
        self.assertFalse(result["calendar_exclusions_applied"])
        self.assertFalse(result["calendar_source_authority_verified"])
        self.assertFalse(result["calendar_completeness_verified"])
        self.assertFalse(result["backtest_ready"])

    def test_rejects_naive_timestamp(self):
        row = candle("09:15:00")
        row["timestamp"] = "2026-01-05T09:15:00"
        with self.assertRaisesRegex(audit.DataAuditError, "timezone"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_boolean_volume_instead_of_treating_it_as_one(self):
        row = candle("09:15:00")
        row["volume"] = True
        with self.assertRaisesRegex(audit.DataAuditError, "non-negative integer"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_fractional_volume_instead_of_truncating_it(self):
        row = candle("09:15:00")
        row["volume"] = 12.5
        with self.assertRaisesRegex(audit.DataAuditError, "non-negative integer"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_string_volume_instead_of_coercing_it(self):
        row = candle("09:15:00")
        row["volume"] = "100"
        with self.assertRaisesRegex(audit.DataAuditError, "non-negative integer"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_pre_session_timestamp_instead_of_silently_dropping_it(self):
        with self.assertRaisesRegex(audit.DataAuditError, "outside the regular"):
            audit.audit_report({"candles": [candle("09:10:00")]}, 5)

    def test_rejects_post_session_timestamp_instead_of_silently_dropping_it(self):
        with self.assertRaisesRegex(audit.DataAuditError, "outside the regular"):
            audit.audit_report({"candles": [candle("15:30:00")]}, 5)

    def test_rejects_misaligned_timestamp(self):
        with self.assertRaisesRegex(audit.DataAuditError, "Misaligned"):
            audit.audit_report({"candles": [candle("09:16:00")]}, 5)

    def test_rejects_duplicate_timestamp(self):
        with self.assertRaisesRegex(audit.DataAuditError, "Duplicate"):
            audit.audit_report({"candles": [candle("09:15:00"), candle("09:15:00")]}, 5)

    def test_report_keeps_execution_safety_flags(self):
        result = audit.audit_report({"candles": [candle("09:15:00")]}, 5)
        self.assertIs(result["paper"], True)
        self.assertIs(result["live_trading_enabled"], False)
        self.assertIn("not proof of no trading", result["interpretation"])

    def test_rejects_boolean_ohlc_value(self):
        row = candle("09:15:00")
        row["open"] = True
        with self.assertRaisesRegex(audit.DataAuditError, "OHLC values"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_oversized_integer_ohlc_without_overflowing(self):
        row = candle("09:15:00")
        row["open"] = 10 ** 10000
        with self.assertRaisesRegex(audit.DataAuditError, "OHLC values"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_non_finite_ohlc_value(self):
        row = candle("09:15:00")
        row["close"] = float("nan")
        with self.assertRaisesRegex(audit.DataAuditError, "OHLC values"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_non_positive_ohlc_value(self):
        row = candle("09:15:00")
        row["low"] = 0
        with self.assertRaisesRegex(audit.DataAuditError, "OHLC values"):
            audit.audit_report({"candles": [row]}, 5)

    def test_rejects_invalid_ohlc_relationship(self):
        row = candle("09:15:00")
        row["high"] = 99
        with self.assertRaisesRegex(audit.DataAuditError, "OHLC relationship"):
            audit.audit_report({"candles": [row]}, 5)

    def test_separates_reused_symbol_sessions_by_isin(self):
        first = candle("09:15:00")
        first["isin"] = "INE000A01001"
        second = candle("09:15:00")
        second["isin"] = "INE000B01001"
        result = audit.audit_report({"candles": [first, second]}, 5)
        self.assertEqual(result["session_count_audited"], 2)
        self.assertEqual(
            {item["isin"] for item in result["sessions"]},
            {"INE000A01001", "INE000B01001"},
        )
        self.assertTrue(all(item["observed_intervals"] == 1 for item in result["sessions"]))


    def test_cli_refuses_to_overwrite_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            source = root / "input.json"
            output = root / "report.json"
            source.write_text(json.dumps({"candles": []}), encoding="utf-8")
            output.write_text("preserve-me", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                status = audit.main(["--input", str(source), "--out", str(output)])
            self.assertEqual(status, 1)
            self.assertEqual(output.read_text(encoding="utf-8"), "preserve-me")

    def test_cli_rejects_output_that_aliases_input(self):
        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / "input.json"
            original = json.dumps({"candles": []})
            source.write_text(original, encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                status = audit.main(["--input", str(source), "--out", str(source)])
            self.assertEqual(status, 1)
            self.assertEqual(source.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()

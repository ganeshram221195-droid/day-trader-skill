import copy
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "validate_historical_price_identity",
    ROOT / "trader-india" / "validate_historical_price_identity.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class HistoricalPriceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.universe = {
            "schema_version": 1, "universe_name": "TEST INDEX", "exchange": "NSE",
            "coverage_from": "2025-01-01", "coverage_to": "2025-12-31",
            "coverage_verified": True,
            "coverage_source": "https://www.niftyindices.com/reports/historical-data",
            "memberships": [
                {"exchange": "NSE", "symbol": "OLD", "isin": "INE000A01011",
                 "instrument_key": "NSE_EQ|INE000A01011", "instrument_key_verified": True,
                 "effective_from": "2025-01-01", "effective_to": "2025-06-30",
                 "verified": True, "source": "https://www.niftyindices.com/reports/historical-data"},
                {"exchange": "NSE", "symbol": "NEW", "isin": "INE000A01011",
                 "instrument_key": "NSE_EQ|INE000A01011", "instrument_key_verified": True,
                 "effective_from": "2025-07-01", "effective_to": "2025-12-31",
                 "verified": True, "source": "https://www.niftyindices.com/reports/historical-data"},
            ]
        }
        self.dataset = {
            "schema_version": 1, "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
            "provider": "test", "interval_minutes": 5,
            "candles": [{"timestamp": "2025-07-01T09:15:00+05:30",
                         "exchange": "NSE", "symbol": "NEW", "isin": "INE000A01011",
                         "instrument_key": "NSE_EQ|INE000A01011",
                         "open": 100.0, "high": 101.0, "low": 99.0,
                         "close": 100.5, "volume": 1000}]
        }

    def test_rejects_invalid_dataset_provider(self):
        for provider in (123, "", "   "):
            with self.subTest(provider=provider):
                data = copy.deepcopy(self.dataset)
                data["provider"] = provider
                with self.assertRaisesRegex(module.PriceIdentityError, "provider"):
                    module.validate_price_dataset(self.universe, data)

    def test_rejects_record_count_mismatch_or_invalid_type(self):
        for value in (0, 2, True, "1"):
            with self.subTest(record_count=value):
                data = copy.deepcopy(self.dataset)
                data["record_count"] = value
                with self.assertRaisesRegex(module.PriceIdentityError, "record_count"):
                    module.validate_price_dataset(self.universe, data)

    def test_accepts_matching_record_count(self):
        data = copy.deepcopy(self.dataset)
        data["record_count"] = len(data["candles"])
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertTrue(report["identity_validation_passed"])
        self.assertEqual(output["record_count"], 1)

    def test_accepts_verified_renamed_security_by_effective_date_and_isin(self):
        report, output = module.validate_price_dataset(self.universe, self.dataset)
        self.assertTrue(report["identity_validation_passed"])
        self.assertEqual(output["candles"][0]["symbol"], "NEW")
        self.assertFalse(report["backtest_ready"])

    def test_rejects_old_symbol_after_rename_effective_date(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["symbol"] = "OLD"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "OUTSIDE_MEMBERSHIP_INTERVAL")

    def test_rejects_isin_mismatch(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["isin"] = "INE999Z01011"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "ISIN_MISMATCH")

    def test_rejects_non_string_exchange_symbol_and_isin(self):
        for field in ("exchange", "symbol", "isin"):
            with self.subTest(field=field):
                data = copy.deepcopy(self.dataset)
                data["candles"][0][field] = 123
                report, output = module.validate_price_dataset(self.universe, data)
                self.assertIsNone(output)
                self.assertEqual(
                    report["issues"][0]["reason"],
                    "MISSING_OR_WRONG_EXCHANGE_SYMBOL_ISIN"
                )

    def test_rejects_non_string_instrument_key(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["instrument_key"] = 123
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(
            report["issues"][0]["reason"], "INVALID_INSTRUMENT_KEY_TYPE"
        )

    def test_rejects_empty_prefix_and_multiple_separator_in_unverified_instrument_key(self):
        universe = copy.deepcopy(self.universe)
        for member in universe["memberships"]:
            member["instrument_key"] = None
            member["instrument_key_verified"] = False
        for key in ("|INE000A01011", "NSE_EQ|EXTRA|INE000A01011"):
            with self.subTest(key=key):
                data = copy.deepcopy(self.dataset)
                data["candles"][0]["instrument_key"] = key
                report, _ = module.validate_price_dataset(universe, data)
                self.assertFalse(report["identity_validation_passed"])
                self.assertEqual(
                    report["issues"][0]["reason"],
                    "MALFORMED_OR_ISIN_MISMATCHED_INSTRUMENT_KEY",
                )

    def test_rejects_wrong_exchange_prefix_for_unverified_instrument_key(self):
        universe = copy.deepcopy(self.universe)
        for member in universe["memberships"]:
            member["instrument_key"] = None
            member["instrument_key_verified"] = False
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["instrument_key"] = "BSE_EQ|INE000A01011"
        report, output = module.validate_price_dataset(universe, data)
        self.assertIsNone(output)
        self.assertEqual(
            report["issues"][0]["reason"],
            "MALFORMED_OR_ISIN_MISMATCHED_INSTRUMENT_KEY",
        )

    def test_rejects_malformed_or_isin_mismatched_unverified_instrument_key(self):
        universe = copy.deepcopy(self.universe)
        for member in universe["memberships"]:
            member["instrument_key"] = None
            member["instrument_key_verified"] = False
        for key in ("", "   ", "NSE_EQ|INE999Z01011", "NSE_EQ|INE000A01011 extra", "NO_SEPARATOR"):
            with self.subTest(key=key):
                data = copy.deepcopy(self.dataset)
                data["candles"][0]["instrument_key"] = key
                report, output = module.validate_price_dataset(universe, data)
                self.assertIsNone(output)
                self.assertEqual(
                    report["issues"][0]["reason"],
                    "MALFORMED_OR_ISIN_MISMATCHED_INSTRUMENT_KEY"
                )

    def test_rejects_instrument_key_mismatch(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["instrument_key"] = "NSE_EQ|WRONG"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INSTRUMENT_KEY_MISMATCH")

    def test_accepts_missing_current_key_when_isin_matches(self):
        universe = copy.deepcopy(self.universe)
        for member in universe["memberships"]:
            member["instrument_key"] = None
            member["instrument_key_verified"] = False
        data = copy.deepcopy(self.dataset)
        data["candles"][0].pop("instrument_key")
        report, output = module.validate_price_dataset(universe, data)
        self.assertTrue(report["identity_validation_passed"])
        self.assertIsNotNone(output)

    def test_rejects_duplicate_timestamp_for_identity(self):
        data = copy.deepcopy(self.dataset)
        data["candles"].append(copy.deepcopy(data["candles"][0]))
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "DUPLICATE_IDENTITY_TIMESTAMP")

    def test_rejects_duplicate_identity_timestamp_across_timezone_offsets(self):
        data = copy.deepcopy(self.dataset)
        duplicate = copy.deepcopy(data["candles"][0])
        duplicate["timestamp"] = "2025-07-01T03:45:00+00:00"
        data["candles"].append(duplicate)
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["rejected_candle_count"], 1)
        self.assertEqual(report["issues"][0]["reason"], "DUPLICATE_IDENTITY_TIMESTAMP")

    def test_rejects_symbol_not_in_archive(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["symbol"] = "UNKNOWN"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "SYMBOL_NOT_IN_ARCHIVE")

    def test_rejects_boolean_schema_version(self):
        data = copy.deepcopy(self.dataset)
        data["schema_version"] = True
        with self.assertRaisesRegex(module.PriceIdentityError, "schema_version 1"):
            module.validate_price_dataset(self.universe, data)

    def test_rejects_empty_or_wrong_schema_dataset(self):
        data = copy.deepcopy(self.dataset)
        data["candles"] = []
        with self.assertRaisesRegex(module.PriceIdentityError, "non-empty"):
            module.validate_price_dataset(self.universe, data)

    def test_rejects_fractional_volume(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["volume"] = 1000.5
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_VOLUME")

    def test_rejects_boolean_volume(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["volume"] = True
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_VOLUME")

    def test_rejects_non_finite_ohlc(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["high"] = float("inf")
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_OHLC_VALUE")

    def test_rejects_oversized_ohlc_and_non_string_timestamp(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["high"] = 10 ** 10000
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_OHLC_VALUE")
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = 20250701091500
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_OR_NAIVE_TIMESTAMP")

    def test_rejects_invalid_ohlc_relationship(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["high"] = 99.5
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_OHLC_RELATIONSHIP")

    def test_rejects_off_grid_session_timestamp(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2025-07-01T09:17:00+05:30"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_SESSION_GRID")

    def test_rejects_timestamp_at_session_close(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2025-07-01T15:30:00+05:30"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_SESSION_GRID")

    def test_rejects_interval_not_dividing_regular_session(self):
        data = copy.deepcopy(self.dataset)
        data["interval_minutes"] = 7
        with self.assertRaisesRegex(module.PriceIdentityError, "divisor"):
            module.validate_price_dataset(self.universe, data)

    def test_accepts_utc_timestamp_aligned_to_ist_session_grid(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2025-07-01T03:45:00Z"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertTrue(report["identity_validation_passed"])
        self.assertIsNotNone(output)

    def test_cli_refuses_path_collisions_and_existing_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            shared = root / "shared.json"
            shared.write_text("preserve", encoding="utf-8")
            self.assertEqual(module.main([
                "--universe", str(shared), "--input", str(shared),
                "--out", str(shared), "--report", str(shared)
            ]), 1)
            self.assertEqual(shared.read_text(encoding="utf-8"), "preserve")

            universe_path = root / "universe.json"
            input_path = root / "input.json"
            output_path = root / "output.json"
            report_path = root / "report.json"
            universe_path.write_text("{}", encoding="utf-8")
            input_path.write_text("{}", encoding="utf-8")
            output_path.write_text("preserve output", encoding="utf-8")
            self.assertEqual(module.main([
                "--universe", str(universe_path), "--input", str(input_path),
                "--out", str(output_path), "--report", str(report_path)
            ]), 1)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "preserve output")

    def test_rejects_seconds_in_session_grid_timestamp(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2025-07-01T09:15:30+05:30"
        report, output = module.validate_price_dataset(self.universe, data)
        self.assertIsNone(output)
        self.assertEqual(report["issues"][0]["reason"], "INVALID_SESSION_GRID")


if __name__ == "__main__":
    unittest.main()

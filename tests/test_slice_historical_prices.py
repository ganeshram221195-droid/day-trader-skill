import copy
import datetime
import importlib.util
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "slice_historical_prices", ROOT / "trader-india" / "slice_historical_prices.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class HistoricalPriceSliceTests(unittest.TestCase):
    def setUp(self):
        self.dataset = {
            "schema_version": 1,
            "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
            "provider": "Test Vendor",
            "interval_minutes": 5,
            "price_adjustment_status": "ADJUSTED_VERIFIED",
            "source": {"file_name": "vendor.csv", "sha256": "a" * 64},
            "identity_validation": {"status": "PASSED"},
            "candles": [
                {"timestamp": "2025-12-31T18:40:00Z", "exchange": "NSE",
                 "symbol": "AAA", "isin": "INE000A01011", "open": 100,
                 "high": 101, "low": 99, "close": 100, "volume": 10},
                {"timestamp": "2026-01-01T03:45:00+05:30", "exchange": "NSE",
                 "symbol": "AAA", "isin": "INE000A01011", "open": 100,
                 "high": 101, "low": 99, "close": 100, "volume": 10},
                {"timestamp": "2026-01-02T09:15:00+05:30", "exchange": "NSE",
                 "symbol": "AAA", "isin": "INE000A01011", "open": 100,
                 "high": 101, "low": 99, "close": 100, "volume": 10},
            ]
        }
        self.source_bytes = json.dumps(self.dataset, sort_keys=True).encode("utf-8")

    def test_slices_inclusive_ist_local_dates_and_drops_identity_marker(self):
        result = module.slice_dataset(self.dataset, self.source_bytes, "2026-01-01", "2026-01-01")
        self.assertEqual(len(result["candles"]), 2)
        self.assertNotIn("identity_validation", result)
        self.assertEqual(result["slice_provenance"]["input_candle_count"], 3)
        self.assertEqual(result["slice_provenance"]["output_candle_count"], 2)
        self.assertEqual(
            result["slice_provenance"]["source_dataset_sha256"],
            __import__("hashlib").sha256(self.source_bytes).hexdigest()
        )
        self.assertTrue(result["slice_provenance"]["revalidate_identity_before_backtest"])
        self.assertIs(result["paper"], True)
        self.assertIs(result["live_trading_enabled"], False)

    def test_preserves_source_and_adjustment_metadata(self):
        result = module.slice_dataset(self.dataset, self.source_bytes, "2026-01-02", "2026-01-02")
        self.assertEqual(result["source"], self.dataset["source"])
        self.assertEqual(result["price_adjustment_status"], "ADJUSTED_VERIFIED")
        self.assertEqual(result["candles"][0]["timestamp"], "2026-01-02T09:15:00+05:30")

    def test_rejects_naive_timestamp_even_if_outside_range(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2020-01-01T09:15:00"
        with self.assertRaisesRegex(module.PriceSliceError, "timezone offset"):
            module.slice_dataset(data, self.source_bytes, "2026-01-01", "2026-01-02")

    def test_rejects_empty_range(self):
        with self.assertRaisesRegex(module.PriceSliceError, "No candles"):
            module.slice_dataset(self.dataset, self.source_bytes, "2026-02-01", "2026-02-02")

    def test_rejects_nested_slicing(self):
        first = module.slice_dataset(self.dataset, self.source_bytes, "2026-01-01", "2026-01-02")
        with self.assertRaisesRegex(module.PriceSliceError, "Nested slicing"):
            module.slice_dataset(first, self.source_bytes, "2026-01-01", "2026-01-01")

    def test_rejects_invalid_date_range(self):
        with self.assertRaisesRegex(module.PriceSliceError, "Date range"):
            module.slice_dataset(self.dataset, self.source_bytes, "2026-01-03", "2026-01-01")

    def test_cli_refuses_to_overwrite_existing_output(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as temp_dir:
            root = pathlib.Path(temp_dir)
            input_path = root / "input.json"
            output_path = root / "output.json"
            input_path.write_text(json.dumps(self.dataset), encoding="utf-8")
            output_path.write_text("preserve this prior report", encoding="utf-8")
            args = [
                "--input", str(input_path), "--from-date", "2026-01-01",
                "--to-date", "2026-01-02", "--out", str(output_path),
            ]
            with mock.patch("sys.stderr"):
                self.assertEqual(module.main(args), 2)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "preserve this prior report")

    def test_rejects_wrong_dataset_type(self):
        data = copy.deepcopy(self.dataset)
        data["dataset_type"] = "OTHER"
        with self.assertRaisesRegex(module.PriceSliceError, "not a historical"):
            module.slice_dataset(data, self.source_bytes, "2026-01-01", "2026-01-02")


if __name__ == "__main__":
    unittest.main()

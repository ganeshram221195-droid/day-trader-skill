import csv
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "import_historical_prices", ROOT / "trader-india" / "import_historical_prices.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

HEADER = ["Timestamp", "Exchange", "Symbol", "ISIN", "Instrument_Key", "Open", "High", "Low", "Close", "Volume"]
ROW = ["2026-01-05T09:15:00+05:30", "NSE", "AAA", "INE000A01011",
       "NSE_EQ|INE000A01011", "100", "102", "99", "101", "1000"]


class HistoricalPriceImportTests(unittest.TestCase):
    def write_csv(self, rows, header=HEADER):
        temp = tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8", suffix=".csv", delete=False)
        self.addCleanup(lambda: pathlib.Path(temp.name).unlink(missing_ok=True))
        writer = csv.writer(temp)
        writer.writerow(header)
        writer.writerows(rows)
        temp.close()
        return temp.name

    def run_import(self, path):
        return module.import_csv(path, "Test Vendor", 5, "UNKNOWN", "UNKNOWN")

    def test_imports_normalized_candle_and_provenance(self):
        result = self.run_import(self.write_csv([ROW]))
        self.assertEqual(result["record_count"], 1)
        candle = result["candles"][0]
        self.assertEqual(candle["isin"], "INE000A01011")
        self.assertEqual(candle["instrument_key"], "NSE_EQ|INE000A01011")
        self.assertEqual(candle["timestamp"], "2026-01-05T09:15:00+05:30")
        self.assertEqual(result["source"]["sha256"].__len__(), 64)
        self.assertFalse(result["live_trading_enabled"])
        self.assertEqual(
            result["identity_policy"],
            "EXCHANGE_SYMBOL_ISIN_REQUIRED; SYMBOL_REUSE_ALLOWED_WITH_EFFECTIVE_DATED_VALIDATION; INSTRUMENT_KEY_OPTIONAL",
        )

    def test_supports_common_header_aliases(self):
        header = ["Date Time", "Exch", "Ticker", "Security_ISIN", "O", "H", "L", "C", "Vol"]
        row = ["2026-01-05T09:15:00+05:30", "NSE", "AAA", "INE000A01011", "100", "102", "99", "101", "1000"]
        result = self.run_import(self.write_csv([row], header))
        self.assertEqual(result["record_count"], 1)

    def test_cli_refuses_to_overwrite_source_csv(self):
        path = self.write_csv([ROW])
        original = pathlib.Path(path).read_text(encoding="utf-8")
        result = module.main([
            "--input", path, "--provider", "Vendor", "--interval", "5",
            "--adjustment-status", "UNKNOWN", "--rights-status", "UNKNOWN",
            "--out", path,
        ])
        self.assertEqual(result, 1)
        self.assertEqual(pathlib.Path(path).read_text(encoding="utf-8"), original)

    def test_cli_refuses_to_overwrite_existing_output_file(self):
        source = self.write_csv([ROW])
        output = pathlib.Path(source + ".json")
        output.write_text("preserve existing content", encoding="utf-8")
        result = module.main([
            "--input", source, "--provider", "Vendor", "--interval", "5",
            "--adjustment-status", "UNKNOWN", "--rights-status", "UNKNOWN",
            "--out", str(output),
        ])
        self.assertEqual(result, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), "preserve existing content")
        output.unlink()

    def test_rejects_naive_timestamp(self):
        row = list(ROW)
        row[0] = "2026-01-05T09:15:00"
        with self.assertRaisesRegex(module.PriceImportError, "timezone"):
            self.run_import(self.write_csv([row]))

    def test_rejects_interval_not_dividing_regular_session(self):
        with self.assertRaisesRegex(module.PriceImportError, "divisor of the 375-minute"):
            module.import_csv(self.write_csv([ROW]), "Vendor", 7, "UNKNOWN", "UNKNOWN")

    def test_accepts_supported_regular_session_interval(self):
        result = module.import_csv(self.write_csv([ROW]), "Vendor", 5, "UNKNOWN", "UNKNOWN")
        self.assertEqual(result["interval_minutes"], 5)

    def test_rejects_bad_isin(self):
        row = list(ROW)
        row[3] = "RELIANCE"
        with self.assertRaisesRegex(module.PriceImportError, "ISIN"):
            self.run_import(self.write_csv([row]))

    def test_accepts_reused_symbol_with_distinct_isins_for_downstream_date_validation(self):
        second = list(ROW)
        second[0] = "2026-01-05T09:20:00+05:30"
        second[3] = "INE000B01011"
        second[4] = "NSE_EQ|INE000B01011"
        result = self.run_import(self.write_csv([ROW, second]))
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(
            [(row["symbol"], row["isin"]) for row in result["candles"]],
            [("AAA", "INE000A01011"), ("AAA", "INE000B01011")],
        )
        self.assertIn("effective-dated identity evidence", result["limitations"][-2])

    def test_rejects_duplicate_instant_with_different_timezone_offsets(self):
        second = list(ROW)
        second[0] = "2026-01-05T03:45:00Z"
        with self.assertRaisesRegex(module.PriceImportError, "Duplicate"):
            self.run_import(self.write_csv([ROW, second]))

    def test_rejects_duplicate_candle(self):
        with self.assertRaisesRegex(module.PriceImportError, "Duplicate"):
            self.run_import(self.write_csv([ROW, ROW]))

    def test_rejects_invalid_ohlc(self):
        row = list(ROW)
        row[5:9] = ["100", "98", "99", "101"]
        with self.assertRaisesRegex(module.PriceImportError, "OHLC"):
            self.run_import(self.write_csv([row]))

    def test_rejects_fractional_or_negative_volume(self):
        for volume in ("1.5", "-1"):
            row = list(ROW)
            row[9] = volume
            with self.subTest(volume=volume):
                with self.assertRaisesRegex(module.PriceImportError, "volume"):
                    self.run_import(self.write_csv([row]))

    def test_rejects_wrong_instrument_key_prefix(self):
        row = list(ROW)
        row[4] = "BSE_EQ|INE000A01011"
        with self.assertRaisesRegex(module.PriceImportError, "instrument_key"):
            self.run_import(self.write_csv([row]))

    def test_rejects_non_https_source_url(self):
        path = self.write_csv([ROW])
        with self.assertRaisesRegex(module.PriceImportError, "HTTPS"):
            module.import_csv(path, "Vendor", 5, "UNKNOWN", "UNKNOWN", "http://example.com")

    def test_accepts_private_use_only_rights_status(self):
        path = self.write_csv([ROW])
        result = module.import_csv(path, "Upstox", 5, "UNKNOWN", "PRIVATE_USE_ONLY")
        self.assertEqual(result["rights_status"], "PRIVATE_USE_ONLY")

    def test_rejects_unsupported_adjustment_or_rights_status(self):
        path = self.write_csv([ROW])
        with self.assertRaisesRegex(module.PriceImportError, "adjustment_status"):
            module.import_csv(path, "Vendor", 5, "ASSUMED_ADJUSTED", "UNKNOWN")
        with self.assertRaisesRegex(module.PriceImportError, "rights_status"):
            module.import_csv(path, "Vendor", 5, "UNKNOWN", "FREE_TO_USE")

    def test_rejects_empty_dataset(self):
        with self.assertRaisesRegex(module.PriceImportError, "no candle rows"):
            self.run_import(self.write_csv([]))



    def test_rejects_non_string_status_and_source_url_values(self):
        path = self.write_csv([ROW])
        for adjustment, rights, source in (
            ([], "UNKNOWN", None),
            ("UNKNOWN", [], None),
            ("UNKNOWN", "UNKNOWN", 123),
        ):
            with self.subTest(adjustment=adjustment, rights=rights, source=source):
                with self.assertRaises(module.PriceImportError):
                    module.import_csv(path, "Vendor", 5, adjustment, rights, source)

    def test_rejects_instrument_key_with_mismatched_isin_suffix(self):
        row = list(ROW)
        row[4] = "NSE_EQ|INE999Z01011"
        with self.assertRaisesRegex(module.PriceImportError, "instrument_key"):
            self.run_import(self.write_csv([row]))

    def test_rejects_duplicate_header_and_row_field_count_mismatch(self):
        duplicate_header = list(HEADER)
        duplicate_header[5] = "Timestamp"
        with self.assertRaisesRegex(module.PriceImportError, "multiple columns|duplicate header"):
            self.run_import(self.write_csv([ROW], duplicate_header))
        path = self.write_csv([ROW])
        with pathlib.Path(path).open("a", encoding="utf-8") as handle:
            handle.write("2026-01-05T09:20:00+05:30,NSE,AAA,INE000A01011,NSE_EQ|INE000A01011,100,102\\n")
        with self.assertRaisesRegex(module.PriceImportError, "different number of fields"):
            self.run_import(path)

    def test_rejects_malformed_https_source_urls(self):
        path = self.write_csv([ROW])
        for source in (
            "https://", "https:///missing-host", "https:// bad.example/path",
            "https://bad.example/has space", "https://?query=value",
            "https://user:password@example.com/notice",
            "https://example.com:invalid/notice",
            "https://example.com\notice",
        ):
            with self.subTest(source=source):
                with self.assertRaisesRegex(module.PriceImportError, "valid HTTPS URL"):
                    module.import_csv(path, "Vendor", 5, "UNKNOWN", "UNKNOWN", source)

    def test_accepts_valid_https_source_url(self):
        path = self.write_csv([ROW])
        result = module.import_csv(
            path, "Vendor", 5, "UNKNOWN", "UNKNOWN",
            "https://data.vendor.example/products/intraday",
        )
        self.assertEqual(
            result["source"]["source_url"],
            "https://data.vendor.example/products/intraday",
        )

    def test_rejects_ohlc_decimal_overflow_without_traceback(self):
        row = list(ROW)
        row[5:9] = ["1e999999999"] * 4
        with self.assertRaisesRegex(module.PriceImportError, "finite numeric range"):
            self.run_import(self.write_csv([row]))

    def test_rejects_non_string_timestamp(self):
        with self.assertRaisesRegex(module.PriceImportError, "timestamp must be a string"):
            module._timestamp(123, 2)


if __name__ == "__main__":
    unittest.main()

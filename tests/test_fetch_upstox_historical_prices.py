import datetime
import json
import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).parents[1]
upstox_spec = importlib.util.spec_from_file_location(
    "upstox_data", ROOT / "trader-india" / "upstox_data.py"
)
upstox_data = importlib.util.module_from_spec(upstox_spec)
sys.modules["upstox_data"] = upstox_data
upstox_spec.loader.exec_module(upstox_data)

spec = importlib.util.spec_from_file_location(
    "fetch_upstox_historical_prices",
    ROOT / "trader-india" / "fetch_upstox_historical_prices.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def manifest():
    return {
        "schema_version": 1,
        "exchange": "NSE",
        "instruments": [{
            "symbol": "AAA", "isin": "INE000A01011",
            "instrument_key": "NSE_EQ|INE000A01011",
            "source_url": "https://example.com/security-master",
            "effective_from": "2022-01-01", "effective_to": "2026-12-31",
            "verified": True,
        }]
    }


class UpstoxHistoricalFetcherTests(unittest.TestCase):
    def test_month_chunks_and_normalized_output(self):
        calls = []
        sleeps = []

        def fake_fetch(key, exchange, start, end, interval, token):
            calls.append((key, exchange, start, end, interval, token))
            stamp = start + "T09:15:00+05:30"
            return [{
                "timestamp": stamp, "open": 100, "high": 101, "low": 99,
                "close": 100, "volume": 500, "instrument_key": key,
                "exchange": exchange,
            }]

        result = module.fetch_dataset(
            manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-15", "2026-03-02",
            interval=5, token="secret-token", sleep_seconds=0.5,
            fetcher=fake_fetch, sleeper=sleeps.append,
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][2:4], ("2026-01-15", "2026-01-31"))
        self.assertEqual(calls[1][2:4], ("2026-02-01", "2026-02-28"))
        self.assertEqual(calls[2][2:4], ("2026-03-01", "2026-03-02"))
        self.assertEqual(sleeps, [0.5, 0.5])
        self.assertEqual(result["record_count"], 3)
        self.assertEqual(result["candles"][0]["symbol"], "AAA")
        self.assertEqual(result["candles"][0]["isin"], "INE000A01011")
        self.assertEqual(result["price_adjustment_status"], "UNKNOWN")
        self.assertEqual(result["rights_status"], "PRIVATE_USE_ONLY")
        self.assertIs(result["paper"], True)
        self.assertIs(result["live_trading_enabled"], False)
        self.assertEqual(result["source"]["retrieval"]["request_count"], 3)

    def test_fetches_verified_ticker_rename_as_same_isin_history(self):
        data = {
            "schema_version": 1,
            "exchange": "NSE",
            "instruments": [
                {
                    "symbol": "OLD", "isin": "INE000A01011",
                    "instrument_key": "NSE_EQ|INE000A01011",
                    "source_url": "https://example.com/old-security-identity",
                    "effective_from": "2025-01-01", "effective_to": "2025-06-30",
                    "verified": True,
                },
                {
                    "symbol": "NEW", "isin": "INE000A01011",
                    "instrument_key": "NSE_EQ|INE000A01011",
                    "source_url": "https://example.com/new-security-identity",
                    "effective_from": "2025-07-01", "effective_to": "2025-12-31",
                    "verified": True,
                },
            ],
        }

        def fake_fetch(key, exchange, start, end, interval, token):
            return [{
                "timestamp": start + "T09:15:00+05:30",
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500, "instrument_key": key, "exchange": exchange,
            }]

        result = module.fetch_dataset(
            data, json.dumps(data).encode("utf-8"), "NSE", "2025-06-30", "2025-07-01",
            interval=5, sleep_seconds=0, fetcher=fake_fetch,
        )
        self.assertEqual(
            [(row["symbol"], row["isin"]) for row in result["candles"]],
            [("OLD", "INE000A01011"), ("NEW", "INE000A01011")],
        )
        self.assertEqual(
            [row["timestamp"][:10] for row in result["candles"]],
            ["2025-06-30", "2025-07-01"],
        )

    def test_rejects_manifest_object_that_differs_from_hashed_source_bytes(self):
        source_manifest = manifest()
        source_bytes = json.dumps(source_manifest).encode("utf-8")
        supplied_manifest = manifest()
        supplied_manifest["instruments"][0]["symbol"] = "TAMPERED"
        with self.assertRaisesRegex(module.HistoricalFetchError, "must match the original manifest_bytes"):
            module.fetch_dataset(
                supplied_manifest, source_bytes, "NSE", "2026-01-01", "2026-01-31",
                fetcher=lambda *a, **k: [],
            )

    def test_rejects_invalid_or_non_object_manifest_source_bytes(self):
        for raw in (b"not-json", b"[]", bytes([255])):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(module.HistoricalFetchError, "manifest_bytes"):
                    module.fetch_dataset(
                        manifest(), raw, "NSE", "2026-01-01", "2026-01-31",
                        fetcher=lambda *a, **k: [],
                    )

    def test_rejects_duplicate_keys_in_manifest_source_bytes(self):
        raw = b'{"schema_version":1,"schema_version":1,"exchange":"NSE","instruments":[]}'
        with self.assertRaisesRegex(module.HistoricalFetchError, "duplicate keys"):
            module.fetch_dataset(
                manifest(), raw, "NSE", "2026-01-01", "2026-01-31",
                fetcher=lambda *a, **k: [],
            )

    def test_refuses_before_january_2022(self):
        with self.assertRaisesRegex(module.HistoricalFetchError, "January 2022"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2021-12-01", "2022-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_refuses_unverified_manifest_identity(self):
        data = manifest()
        data["instruments"][0]["verified"] = False
        with self.assertRaisesRegex(module.HistoricalFetchError, "not explicitly verified"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_rejects_malformed_manifest_source_urls(self):
        invalid_urls = (
            "http://example.com/security-master",
            "https:///missing-host",
            "https://",
            "https://exa mple.com/security-master",
            "https://example.com/white space",
            "https://example.com\\nsecurity-master",
            "https://user:password@example.com/security-master",
            "https://example.com:invalid/security-master",
        )
        for source_url in invalid_urls:
            data = manifest()
            data["instruments"][0]["source_url"] = source_url
            with self.subTest(source_url=source_url):
                with self.assertRaisesRegex(
                        module.HistoricalFetchError, "valid HTTPS identity evidence URL"):
                    module.fetch_dataset(
                        data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                        fetcher=lambda *a, **k: [],
                    )

    def test_refuses_manifest_exchange_mismatch(self):
        data = manifest()
        data["exchange"] = "BSE"
        with self.assertRaisesRegex(module.HistoricalFetchError, "must match"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_refuses_invalid_instrument_key(self):
        data = manifest()
        data["instruments"][0]["instrument_key"] = "BSE_EQ|INE000A01011"
        with self.assertRaisesRegex(module.HistoricalFetchError, "Instrument key"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_refuses_overlapping_symbol_identity_periods(self):
        data = manifest()
        second = dict(data["instruments"][0])
        second["isin"] = "INE999Z01011"
        second["instrument_key"] = "NSE_EQ|INE999Z01011"
        data["instruments"].append(second)
        with self.assertRaisesRegex(module.HistoricalFetchError, "Overlapping effective-dated"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_refuses_duplicate_candle_within_provider_response(self):
        row = {
            "timestamp": "2026-01-15T09:15:00+05:30",
            "open": 100, "high": 101, "low": 99, "close": 100,
            "volume": 500,
        }
        def duplicate_fetch(key, exchange, start, end, interval, token):
            return [dict(row), dict(row)]
        with self.assertRaisesRegex(module.HistoricalFetchError, "Duplicate candle"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=duplicate_fetch, sleep_seconds=0,
                                 sleeper=lambda _: None)

    def test_refuses_duplicate_candle_with_equivalent_timezone_offsets(self):
        rows = [
            {
                "timestamp": "2026-01-15T09:15:00+05:30",
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500,
            },
            {
                "timestamp": "2026-01-15T03:45:00+00:00",
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500,
            },
        ]
        with self.assertRaisesRegex(module.HistoricalFetchError, "Duplicate candle"):
            module.fetch_dataset(
                manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                fetcher=lambda *a, **k: rows, sleep_seconds=0,
            )

    def test_rejects_provider_candles_outside_regular_session(self):
        for timestamp in (
                "2026-01-15T09:14:00+05:30",
                "2026-01-15T15:30:00+05:30",
                "2026-01-15T15:35:00+05:30"):
            row = {
                "timestamp": timestamp,
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500,
            }
            with self.subTest(timestamp=timestamp):
                with self.assertRaisesRegex(
                        module.HistoricalFetchError, "regular-session interval grid"):
                    module.fetch_dataset(
                        manifest(), json.dumps(manifest()).encode("utf-8"),
                        "NSE", "2026-01-01", "2026-01-31",
                        fetcher=lambda *a, **k: [row], sleep_seconds=0,
                    )

    def test_rejects_provider_candles_off_requested_interval_grid(self):
        for timestamp in (
                "2026-01-15T09:16:00+05:30",
                "2026-01-15T09:15:30+05:30"):
            row = {
                "timestamp": timestamp,
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500,
            }
            with self.subTest(timestamp=timestamp):
                with self.assertRaisesRegex(
                        module.HistoricalFetchError, "regular-session interval grid"):
                    module.fetch_dataset(
                        manifest(), json.dumps(manifest()).encode("utf-8"),
                        "NSE", "2026-01-01", "2026-01-31",
                        interval=5, fetcher=lambda *a, **k: [row], sleep_seconds=0,
                    )

    def test_rejects_provider_rows_outside_requested_chunk(self):
        def bad_fetch(key, exchange, start, end, interval, token):
            return [{
                "timestamp": "2026-02-01T09:15:00+05:30",
                "open": 100, "high": 101, "low": 99, "close": 100,
                "volume": 500,
            }]
        with self.assertRaisesRegex(module.HistoricalFetchError, "outside requested chunk"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=bad_fetch)

    def test_refuses_empty_month_even_when_other_months_return_candles(self):
        calls = []
        def fetch(key, exchange, start, end, interval, token):
            calls.append((start, end))
            if start == "2026-01-01":
                return [{
                    "timestamp": "2026-01-15T09:15:00+05:30",
                    "open": 100, "high": 101, "low": 99, "close": 100,
                    "volume": 500,
                }]
            return []
        with self.assertRaisesRegex(
                module.HistoricalFetchError, "no candles for AAA in requested date chunk 2026-02-01"):
            module.fetch_dataset(
                manifest(), json.dumps(manifest()).encode("utf-8"),
                "NSE", "2026-01-01", "2026-02-28",
                fetcher=fetch, sleep_seconds=0,
            )
        self.assertEqual(calls, [
            ("2026-01-01", "2026-01-31"),
            ("2026-02-01", "2026-02-28"),
        ])

    def test_refuses_empty_provider_response(self):
        with self.assertRaisesRegex(module.HistoricalFetchError, "no candles"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_refuses_unsupported_interval(self):
        with self.assertRaisesRegex(module.HistoricalFetchError, "Supported Upstox"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 interval=30, fetcher=lambda *a, **k: [])



    def test_refuses_key_suffix_that_disagrees_with_isin(self):
        data = manifest()
        data["instruments"][0]["instrument_key"] = "NSE_EQ|INE999Z01011"
        with self.assertRaisesRegex(module.HistoricalFetchError, "suffix must match its ISIN"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])


    def test_rejects_boolean_manifest_schema_version(self):
        data = manifest()
        data["schema_version"] = True
        with self.assertRaisesRegex(module.HistoricalFetchError, "schema_version 1"):
            module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [])

    def test_rejects_non_string_manifest_identity_fields(self):
        for field, value in (("symbol", 123), ("isin", None),
                             ("instrument_key", 123), ("source_url", 42)):
            data = manifest()
            data["instruments"][0][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(module.HistoricalFetchError, "identity fields must be strings"):
                    module.fetch_dataset(data, json.dumps(data).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                         fetcher=lambda *a, **k: [])

    def test_rejects_boolean_interval_and_non_finite_delay(self):
        with self.assertRaisesRegex(module.HistoricalFetchError, "Supported Upstox"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 interval=True, fetcher=lambda *a, **k: [])
        for delay in (float("nan"), float("inf"), True):
            with self.subTest(delay=delay):
                with self.assertRaisesRegex(module.HistoricalFetchError, "sleep_seconds"):
                    module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                         sleep_seconds=delay, fetcher=lambda *a, **k: [])

    def test_rejects_malformed_provider_response_shape(self):
        for response in (None, {}, [None], "not-a-list"):
            with self.subTest(response=response):
                with self.assertRaisesRegex(module.HistoricalFetchError, "list of candle objects"):
                    module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                         fetcher=lambda *a, **k: response, sleep_seconds=0)

    def test_rejects_malformed_ohlcv_from_custom_fetcher(self):
        valid = {
            "timestamp": "2026-01-15T09:15:00+05:30",
            "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500,
        }
        malformed = [
            ("open", "100"), ("high", float("nan")), ("low", float("inf")),
            ("close", True), ("open", 0), ("high", 99), ("low", 102),
            ("volume", -1), ("volume", 1.5), ("volume", float("nan")),
            ("volume", True), ("volume", "500"),
        ]
        for field, value in malformed:
            row = dict(valid)
            row[field] = value
            with self.subTest(field=field, value=value):
                with self.assertRaises(module.HistoricalFetchError):
                    module.fetch_dataset(
                        manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                        fetcher=lambda *a, **k: [row], sleep_seconds=0,
                    )

    def test_sorts_provider_candles_by_utc_instant(self):
        rows = [
            {"timestamp": "2026-01-15T09:20:00+05:30",
             "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500},
            {"timestamp": "2026-01-15T03:45:00+00:00",
             "open": 100, "high": 101, "low": 99, "close": 100, "volume": 500},
        ]
        result = module.fetch_dataset(
            manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
            fetcher=lambda *a, **k: rows, sleep_seconds=0,
        )
        self.assertEqual(
            [row["timestamp"] for row in result["candles"]],
            ["2026-01-15T03:45:00+00:00", "2026-01-15T09:20:00+05:30"],
        )

    def test_rejects_non_string_provider_timestamp(self):
        with self.assertRaisesRegex(module.HistoricalFetchError, "timestamp must be a string"):
            module.fetch_dataset(manifest(), json.dumps(manifest()).encode("utf-8"), "NSE", "2026-01-01", "2026-01-31",
                                 fetcher=lambda *a, **k: [{"timestamp": 123}], sleep_seconds=0)

    def test_cli_refuses_existing_output_before_fetching(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest()), encoding="utf-8")
            output = root / "prices.json"
            output.write_text("preserve-me", encoding="utf-8")
            with mock.patch.object(module, "fetch_dataset", side_effect=AssertionError("fetch must not run")):
                status = module.main(["--manifest", str(manifest_path), "--exchange", "NSE",
                    "--from-date", "2026-01-01", "--to-date", "2026-01-31",
                    "--confirm-private-use", "--out", str(output)])
            self.assertEqual(status, 1)
            self.assertEqual(output.read_text(encoding="utf-8"), "preserve-me")

    def test_cli_rejects_output_path_equal_to_manifest(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            manifest_path = pathlib.Path(directory) / "manifest.json"
            manifest_path.write_text(json.dumps(manifest()), encoding="utf-8")
            status = module.main(["--manifest", str(manifest_path), "--exchange", "NSE",
                "--from-date", "2026-01-01", "--to-date", "2026-01-31",
                "--confirm-private-use", "--out", str(manifest_path)])
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), manifest())

if __name__ == "__main__":
    unittest.main()

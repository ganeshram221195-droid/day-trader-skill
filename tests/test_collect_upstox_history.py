import datetime
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "trader-india" / "collect_upstox_history.py"
spec = importlib.util.spec_from_file_location("collect_upstox_history", MODULE_PATH)
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.registry = self.root / "registry.json"
        self.config = self.root / "config.json"
        self.registry.write_text(json.dumps([
            {"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE000A01000", "instrument_key_verified": True},
            {"exchange": "NSE", "symbol": "BBB", "instrument_key": "NSE_EQ|INE000B01000", "instrument_key_verified": True},
        ]))
        self.config.write_text(json.dumps({"paper": True, "live_trading_enabled": False}))

    def tearDown(self):
        self.temp.cleanup()

    def test_month_chunks_are_inclusive_and_calendar_bounded(self):
        chunks = list(collector.month_chunks(datetime.date(2026, 1, 30), datetime.date(2026, 3, 2)))
        self.assertEqual([(a.isoformat(), b.isoformat()) for a, b in chunks],
                         [("2026-01-30", "2026-01-31"), ("2026-02-01", "2026-02-28"), ("2026-03-01", "2026-03-02")])

    def test_load_inputs_accepts_verified_keys_without_tick_sizes(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        self.assertEqual(rows, [{"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE000A01000", "isin": "INE000A01000"}])

    def test_rejects_non_string_registry_identity_fields(self):
        data = json.loads(self.registry.read_text())
        data[0]["symbol"] = 123
        self.registry.write_text(json.dumps(data))
        with self.assertRaisesRegex(collector.upstox.UpstoxDataError, "symbol must be a string"):
            collector.load_inputs(self.registry, self.config)
        data[0]["symbol"] = "AAA"
        data[0]["exchange"] = 123
        self.registry.write_text(json.dumps(data))
        with self.assertRaisesRegex(collector.upstox.UpstoxDataError, "exchange must be a string"):
            collector.load_inputs(self.registry, self.config)

    def test_rejects_non_paper_config(self):
        self.config.write_text(json.dumps({"paper": False, "live_trading_enabled": False}))
        with self.assertRaises(collector.upstox.UpstoxDataError):
            collector.load_inputs(self.registry, self.config)

    def test_rejects_unverified_or_wrong_exchange_key(self):
        data = json.loads(self.registry.read_text())
        data[0]["instrument_key_verified"] = False
        self.registry.write_text(json.dumps(data))
        with self.assertRaises(collector.upstox.UpstoxDataError):
            collector.load_inputs(self.registry, self.config)
        data[0]["instrument_key_verified"] = True
        data[0]["instrument_key"] = "BSE_EQ|INE000A01000"
        self.registry.write_text(json.dumps(data))
        with self.assertRaises(collector.upstox.UpstoxDataError):
            collector.load_inputs(self.registry, self.config)

    def test_rejects_duplicate_symbols(self):
        data = json.loads(self.registry.read_text())
        data[1]["symbol"] = "AAA"
        self.registry.write_text(json.dumps(data))
        with self.assertRaises(collector.upstox.UpstoxDataError):
            collector.load_inputs(self.registry, self.config)

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_attaches_verified_registry_identity_to_every_candle(self, fetch):
        data = json.loads(self.registry.read_text())
        data[0]["isin"] = "INE000A01000"
        self.registry.write_text(json.dumps(data))
        fetch.return_value = [{
            "timestamp": "2026-01-05T09:15:00+05:30", "open": 10,
            "high": 12, "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0]["exchange"], "NSE")
        self.assertEqual(candles[0]["symbol"], "AAA")
        self.assertEqual(candles[0]["instrument_key"], "NSE_EQ|INE000A01000")
        self.assertEqual(candles[0]["isin"], "INE000A01000")

    def test_load_inputs_rejects_malformed_registry_isin(self):
        data = json.loads(self.registry.read_text())
        data[0]["isin"] = "BAD"
        self.registry.write_text(json.dumps(data))
        with self.assertRaisesRegex(collector.upstox.UpstoxDataError, "12-character Indian ISIN"):
            collector.load_inputs(self.registry, self.config)

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_conflicting_provider_instrument_key(self, fetch):
        fetch.return_value = [{
            "timestamp": "2026-01-05T09:15:00+05:30",
            "instrument_key": "NSE_EQ|INE999Z01000",
            "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Provider instrument key mismatch", errors[0]["error"])

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_conflicting_provider_isin(self, fetch):
        data = json.loads(self.registry.read_text())
        data[0]["isin"] = "INE000A01000"
        self.registry.write_text(json.dumps(data))
        fetch.return_value = [{
            "timestamp": "2026-01-05T09:15:00+05:30", "isin": "INE999Z01000",
            "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Provider ISIN mismatch", errors[0]["error"])

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_boolean_or_fractional_volume(self, fetch):
        base = {
            "timestamp": "2026-01-05T09:15:00+05:30", "exchange": "NSE",
            "open": 10, "high": 12, "low": 9, "close": 11,
        }
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        for volume in (True, 5.5, "5"):
            with self.subTest(volume=volume):
                fetch.return_value = [dict(base, volume=volume)]
                candles, errors = collector.collect(
                    rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), pause_seconds=0
                )
                self.assertEqual(candles, [])
                self.assertEqual(len(errors), 1)
                self.assertIn("Volume must be a non-negative integer", errors[0]["error"])

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_boolean_ohlc(self, fetch):
        fetch.return_value = [{
            "timestamp": "2026-01-05T09:15:00+05:30", "exchange": "NSE",
            "open": True, "high": 12, "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), pause_seconds=0
        )
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("OHLC values must be numeric", errors[0]["error"])

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_duplicate_candle_timestamps(self, fetch):
        candle = {
            "timestamp": "2026-01-05T09:15:00+05:30", "exchange": "NSE",
            "instrument_key": "NSE_EQ|INE000A01000", "open": 10, "high": 12,
            "low": 9, "close": 11, "volume": 5,
        }
        fetch.return_value = [dict(candle), dict(candle)]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), pause_seconds=0)
        self.assertEqual(len(candles), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("Duplicate candle timestamp", errors[0]["error"])
        self.assertEqual(fetch.call_count, 1)

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_bad_timestamp_and_reports_error(self, fetch):
        fetch.return_value = [{
            "timestamp": "2026-01-05T09:15:00", "exchange": "NSE",
            "instrument_key": "NSE_EQ|INE000A01000", "open": 10, "high": 12,
            "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), pause_seconds=0)
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_returns_partial_data_and_error_for_caller_to_reject(self, fetch):
        fetch.side_effect = [collector.upstox.UpstoxDataError("rate limited")]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31), pause_seconds=0)
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)



    @mock.patch.object(collector.upstox, "fetch_historical_candles", return_value=[])
    def test_collect_rejects_empty_provider_result_for_requested_month(self, fetch):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Provider returned no candles", errors[0]["error"])
        self.assertEqual(fetch.call_count, 1)

    @mock.patch.object(collector.upstox, "fetch_historical_candles", return_value=[])
    def test_cli_refuses_to_write_empty_historical_dataset(self, fetch):
        destination = self.root / "empty-prices.json"
        args = [
            "--registry", str(self.registry), "--config", str(self.config),
            "--from-date", "2026-01-01", "--to-date", "2026-01-31",
            "--limit", "1", "--pause-seconds", "0", "--out", str(destination),
        ]
        with mock.patch("sys.stderr"):
            self.assertEqual(collector.main(args), 1)
        self.assertFalse(destination.exists())
        self.assertEqual(fetch.call_count, 1)


    def test_atomic_writer_creates_complete_json_without_existing_destination(self):
        destination = self.root / "prices.json"
        report = {"paper": True, "live_trading_enabled": False, "candles": [{"close": 10.5}]}
        collector.write_report_atomic(destination, report)
        self.assertEqual(json.loads(destination.read_text(encoding="utf-8")), report)
        self.assertEqual(list(self.root.glob(".prices.json.*.tmp")), [])

    def test_atomic_writer_closes_descriptor_when_file_handle_setup_fails(self):
        destination = self.root / "prices.json"
        real_close = collector.os.close
        with mock.patch.object(
            collector.os, "fdopen", side_effect=OSError("simulated fdopen failure")
        ), mock.patch.object(collector.os, "close", wraps=real_close) as close:
            with self.assertRaisesRegex(OSError, "simulated fdopen failure"):
                collector.write_report_atomic(destination, {"candles": []})
        close.assert_called_once()
        self.assertFalse(destination.exists())
        self.assertEqual(list(self.root.glob(".prices.json.*.tmp")), [])

    def test_atomic_writer_refuses_to_overwrite_existing_dataset(self):
        destination = self.root / "prices.json"
        destination.write_text("previous valid dataset", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            collector.write_report_atomic(destination, {"candles": []})
        self.assertEqual(destination.read_text(encoding="utf-8"), "previous valid dataset")
        self.assertEqual(list(self.root.glob(".prices.json.*.tmp")), [])

    def test_atomic_writer_preserves_existing_file_if_publish_fails(self):
        destination = self.root / "prices.json"
        destination.write_text("previous valid dataset", encoding="utf-8")
        with mock.patch.object(collector.os, "link", side_effect=OSError("simulated link failure")):
            with self.assertRaisesRegex(OSError, "simulated link failure"):
                collector.write_report_atomic(destination, {"candles": []})
        self.assertEqual(destination.read_text(encoding="utf-8"), "previous valid dataset")
        self.assertEqual(list(self.root.glob(".prices.json.*.tmp")), [])

    def test_report_shape_matches_signal_outcome_evaluator(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        report = collector.build_report(rows, [], datetime.date(2026, 1, 1), datetime.date(2026, 1, 2), 5)
        self.assertIn("candles", report)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["dataset_type"], "HISTORICAL_CASH_EQUITY_OHLCV")
        self.assertEqual(report["date_range"], {"from": "2026-01-01", "to": "2026-01-02"})
        self.assertEqual(len(report["requested_instruments"]), 1)
        self.assertEqual(report["requested_instruments"][0]["symbol"], rows[0]["symbol"])
        self.assertEqual(report["data_quality"]["price_adjustment_status"], "UNKNOWN")
        self.assertEqual(report["data_quality"]["duplicate_timestamps_policy"], "REJECT")
        self.assertFalse(report["data_quality"]["special_or_shortened_sessions_modeled"])
        self.assertFalse(report["data_quality"]["exchange_holiday_calendar_verified"])
        self.assertEqual(report["data_quality"]["zero_volume_candle_policy"], "PRESERVED_UNVERIFIED")
        self.assertEqual(report["data_quality"]["zero_volume_candle_count"], 0)
        self.assertTrue(report["data_quality"]["survivorship_bias_possible"])
        self.assertIs(report["paper"], True)
        self.assertIs(report["live_trading_enabled"], False)


    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_sorts_by_absolute_time_across_offsets(self, fetch):
        fetch.return_value = [
            {"timestamp": "2026-01-05T09:25:00+05:30", "open": 10, "high": 12,
             "low": 9, "close": 11, "volume": 5},
            {"timestamp": "2026-01-05T03:50:00+00:00", "open": 10, "high": 12,
             "low": 9, "close": 11, "volume": 6},
            {"timestamp": "2026-01-05T09:15:00+05:30", "open": 10, "high": 12,
             "low": 9, "close": 11, "volume": 7},
        ]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(errors, [])
        self.assertEqual([item["volume"] for item in candles], [7, 6, 5])

    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_collect_rejects_candles_outside_requested_local_date_chunk(self, fetch):
        fetch.return_value = [{
            "timestamp": "2026-02-01T09:15:00+05:30", "open": 10,
            "high": 12, "low": 9, "close": 11, "volume": 5,
        }]
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candles, errors = collector.collect(
            rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
            pause_seconds=0
        )
        self.assertEqual(candles, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("outside requested date chunk", errors[0]["error"])

    def test_collect_rejects_duplicate_and_noncanonical_instrument_rows(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        with self.assertRaisesRegex(collector.upstox.UpstoxDataError, "Duplicate collector"):
            collector.collect(
                rows + [dict(rows[0])], datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2), pause_seconds=0
            )
        bad = [dict(rows[0], instrument_key="BSE_EQ|INE000A01000")]
        with self.assertRaises(collector.upstox.UpstoxDataError):
            collector.collect(
                bad, datetime.date(2026, 1, 1), datetime.date(2026, 1, 2),
                pause_seconds=0
            )


    def test_collect_rejects_candles_outside_regular_session(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        for stamp in ("09:14:00", "15:30:00", "15:35:00"):
            with self.subTest(timestamp=stamp):
                fetch = mock.Mock(return_value=[{
                    "timestamp": "2026-01-05T%s+05:30" % stamp,
                    "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5,
                }])
                with mock.patch.object(collector.upstox, "fetch_historical_candles", fetch):
                    candles, errors = collector.collect(
                        rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
                        pause_seconds=0
                    )
                self.assertEqual(candles, [])
                self.assertEqual(len(errors), 1)
                self.assertIn("regular-session interval grid", errors[0]["error"])

    def test_collect_rejects_off_grid_and_seconds_timestamps(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        for stamp in ("09:16:00", "09:20:30"):
            with self.subTest(timestamp=stamp):
                fetch = mock.Mock(return_value=[{
                    "timestamp": "2026-01-05T%s+05:30" % stamp,
                    "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5,
                }])
                with mock.patch.object(collector.upstox, "fetch_historical_candles", fetch):
                    candles, errors = collector.collect(
                        rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
                        pause_seconds=0
                    )
                self.assertEqual(candles, [])
                self.assertEqual(len(errors), 1)
                self.assertIn("regular-session interval grid", errors[0]["error"])

    def test_collect_rejects_interval_not_dividing_regular_session(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        for interval in (2, 7, 10):
            with self.subTest(interval=interval):
                with self.assertRaisesRegex(
                        collector.upstox.UpstoxDataError, "divide the 375-minute"):
                    collector.collect(
                        rows, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31),
                        interval=interval, pause_seconds=0
                    )


    def test_load_inputs_rejects_duplicate_exchange_isin_under_different_symbols(self):
        data = json.loads(self.registry.read_text())
        data[1]["isin"] = "INE000A01000"
        data[1]["instrument_key"] = "NSE_EQ|INE000A01000"
        self.registry.write_text(json.dumps(data))
        with self.assertRaisesRegex(
                collector.upstox.UpstoxDataError, "Duplicate registry exchange and ISIN"):
            collector.load_inputs(self.registry, self.config)

    def test_collect_rejects_duplicate_stable_isin_even_with_different_symbols(self):
        rows, _ = collector.load_inputs(self.registry, self.config)
        duplicate = dict(rows[0], symbol="RENAMED")
        with self.assertRaisesRegex(
                collector.upstox.UpstoxDataError, "Duplicate collector exchange and ISIN"):
            collector.collect(
                rows + [duplicate], datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2), pause_seconds=0
            )

    def test_collect_requires_verified_stable_isin(self):
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        missing = dict(rows[0])
        missing.pop("isin")
        with self.assertRaisesRegex(
                collector.upstox.UpstoxDataError, "string exchange, symbol, instrument_key and ISIN"):
            collector.collect(
                [missing], datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 2), pause_seconds=0
            )



    def test_collector_report_is_accepted_by_historical_identity_validator(self):
        validator_path = MODULE_PATH.with_name("validate_historical_price_identity.py")
        validator_spec = importlib.util.spec_from_file_location(
            "collector_identity_validator", validator_path
        )
        validator = importlib.util.module_from_spec(validator_spec)
        validator_spec.loader.exec_module(validator)
        rows, _ = collector.load_inputs(self.registry, self.config, limit=1)
        candle = {
            "timestamp": "2026-01-05T09:15:00+05:30",
            "exchange": "NSE", "symbol": "AAA", "isin": "INE000A01000",
            "instrument_key": "NSE_EQ|INE000A01000",
            "open": 10.0, "high": 12.0, "low": 9.0, "close": 11.0,
            "volume": 100,
        }
        dataset = collector.build_report(
            rows, [candle], datetime.date(2026, 1, 1),
            datetime.date(2026, 1, 31), 5
        )
        universe = {
            "schema_version": 1, "universe_name": "Collector integration test",
            "exchange": "NSE", "coverage_from": "2026-01-01",
            "coverage_to": "2026-01-31", "coverage_verified": True,
            "coverage_source": "https://example.com/universe",
            "memberships": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE000A01000",
                "instrument_key": "NSE_EQ|INE000A01000",
                "instrument_key_verified": True, "effective_from": "2026-01-01",
                "effective_to": "2026-01-31", "verified": True,
                "source": "https://example.com/membership",
            }],
        }
        report, validated = validator.validate_price_dataset(universe, dataset)
        self.assertTrue(report["identity_validation_passed"])
        self.assertIsNotNone(validated)
        self.assertEqual(validated["record_count"], 1)


    @mock.patch.object(collector.upstox, "fetch_historical_candles")
    def test_cli_refuses_existing_output_before_fetching(self, fetch):
        destination = self.root / "existing-prices.json"
        destination.write_text("previous valid dataset", encoding="utf-8")
        args = [
            "--registry", str(self.registry), "--config", str(self.config),
            "--from-date", "2026-01-01", "--to-date", "2026-01-31",
            "--limit", "1", "--pause-seconds", "0", "--out", str(destination),
        ]
        with mock.patch("sys.stderr"):
            self.assertEqual(collector.main(args), 1)
        self.assertEqual(destination.read_text(encoding="utf-8"), "previous valid dataset")
        fetch.assert_not_called()

    def test_cli_refuses_to_overwrite_registry_or_config(self):
        registry_before = self.registry.read_text(encoding="utf-8")
        config_before = self.config.read_text(encoding="utf-8")
        args = [
            "--registry", str(self.registry), "--config", str(self.config),
            "--from-date", "2026-01-01", "--to-date", "2026-01-02",
            "--pause-seconds", "0",
        ]
        with mock.patch.object(collector, "collect", return_value=([], [])):
            with mock.patch("sys.stderr"):
                self.assertEqual(collector.main(args + ["--out", str(self.registry)]), 1)
                self.assertEqual(collector.main(args + ["--out", str(self.config)]), 1)
        self.assertEqual(self.registry.read_text(encoding="utf-8"), registry_before)
        self.assertEqual(self.config.read_text(encoding="utf-8"), config_before)



if __name__ == "__main__":
    unittest.main()

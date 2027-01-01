import importlib.util
import pathlib
import unittest
from unittest.mock import patch
import datetime

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("monitor_trades", ROOT / "trader-india" / "monitor_trades.py")
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class TradeMonitorTests(unittest.TestCase):
    def setUp(self):
        self.trade = {
            "trade_id": "paper-1", "exchange": "NSE", "symbol": "AAA",
            "isin": "INE123A01016",
            "status": "OPEN", "stop_loss": 95, "target": 110,
            "opened_at": "2026-12-28T10:00:00+05:30",
        }

    def candle(self, low=98, high=105):
        return {
            "timestamp": "2026-12-28T10:00:00+05:30",
            "low": low, "high": high,
        }

    def test_rejects_boolean_or_float_interval(self):
        for interval in (True, 1.0, "1"):
            with self.subTest(interval=interval):
                with self.assertRaises(monitor.MonitorError):
                    monitor.monitor_open_trades({"trades": []}, [], interval=interval)

    def test_rejects_malformed_ledger_in_monitor(self):
        for ledger in ([], {}, {"trades": ["bad"]}):
            with self.subTest(ledger=ledger):
                with self.assertRaises(monitor.MonitorError):
                    monitor.monitor_open_trades(ledger, [])

    def test_rejects_unsupported_schema_duplicate_ids_and_status(self):
        cases = (
            {"version": True, "trades": []},
            {"version": 2, "trades": []},
            {"trades": [self.trade, dict(self.trade)]},
            {"trades": [dict(self.trade, status="PENDING")]},
        )
        for ledger in cases:
            with self.subTest(ledger=ledger):
                with self.assertRaises(monitor.MonitorError):
                    monitor.monitor_open_trades(ledger, [])

    def test_rejects_naive_monitor_clock(self):
        with self.assertRaisesRegex(monitor.MonitorError, "current time must include a timezone"):
            monitor.monitor_open_trades({"trades": []}, [], now=datetime.datetime(2026, 12, 28, 10, 0))

    def test_rejects_non_datetime_monitor_clock(self):
        for value in ("2026-12-28T10:00:00+05:30", 0, []):
            with self.subTest(value=value):
                with self.assertRaisesRegex(
                        monitor.MonitorError, "timezone-aware datetime"):
                    monitor.monitor_open_trades(
                        {"trades": []}, [], now=value
                    )

    def test_reports_in_range(self):
        result = monitor.evaluate_trade(self.trade, self.candle())
        self.assertEqual(result["status"], "IN_RANGE")
        self.assertFalse(result["action_required"])

    def test_reports_stop_touch(self):
        result = monitor.evaluate_trade(self.trade, self.candle(low=94, high=100))
        self.assertEqual(result["status"], "STOP_TOUCHED")
        self.assertTrue(result["action_required"])

    def test_reports_target_touch(self):
        result = monitor.evaluate_trade(self.trade, self.candle(low=99, high=111))
        self.assertEqual(result["status"], "TARGET_TOUCHED")

    def test_both_levels_in_one_candle_are_ambiguous(self):
        result = monitor.evaluate_trade(self.trade, self.candle(low=94, high=111))
        self.assertEqual(result["status"], "BOTH_LEVELS_TOUCHED_AMBIGUOUS")

    def test_rejects_non_finite_or_boolean_price_levels(self):
        for trade, candle in (
            (dict(self.trade, stop_loss=float("nan")), self.candle()),
            (dict(self.trade, target=float("inf")), self.candle()),
            (self.trade, self.candle(low=True)),
        ):
            with self.subTest(trade=trade, candle=candle):
                with self.assertRaises(monitor.MonitorError):
                    monitor.evaluate_trade(trade, candle)

    def test_rejects_numeric_string_trade_and_candle_prices(self):
        cases = (
            (dict(self.trade, stop_loss="95"), self.candle()),
            (dict(self.trade, target="110"), self.candle()),
            (self.trade, self.candle(low="98")),
            (self.trade, self.candle(high="105")),
        )
        for trade, candle in cases:
            with self.subTest(trade=trade, candle=candle):
                with self.assertRaises(monitor.MonitorError):
                    monitor.evaluate_trade(trade, candle)

    def test_missing_candle_during_open_trade_monitoring_fails_closed(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            self.candle(low=98, high=105),
            {"timestamp": "2026-12-28T10:02:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades({"trades": [self.trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("Missing candle during open-trade monitoring", report["errors"][0]["error"])

    def test_missing_entry_overlap_candle_fails_closed(self):
        trade = dict(self.trade, opened_at="2026-12-28T10:00:30+05:30")
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:02:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades({"trades": [trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("Missing entry-overlap candle", report["errors"][0]["error"])

    def test_stale_latest_candle_fails_closed_during_market_hours(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:05:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[self.candle()]):
            report = monitor.monitor_open_trades(
                {"trades": [self.trade]}, registry, interval=1, now=now
            )
        self.assertEqual(report["alerts"], [])
        self.assertIn("Market data is stale", report["errors"][0]["error"])

    def test_future_dated_latest_candle_fails_closed(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:02:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:03:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:04:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(
                {"trades": [self.trade]}, registry, interval=1, now=now
            )
        self.assertEqual(report["alerts"], [])
        self.assertIn("timestamped in the future", report["errors"][0]["error"])

    def test_monitor_rejects_duplicate_candle_timestamps(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [self.candle(), self.candle(low=97, high=106)]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades({"trades": [self.trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("Duplicate current-session candle timestamp", report["errors"][0]["error"])

    def test_monitor_excludes_candle_timestamp_at_market_close(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bar = {"timestamp": "2026-12-28T15:30:00+05:30", "low": 98, "high": 105}
        now = datetime.datetime.fromisoformat("2026-12-28T15:32:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[bar]):
            report = monitor.monitor_open_trades({"trades": [self.trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("No current-session candles", report["errors"][0]["error"])

    def test_after_close_rejects_contiguous_but_truncated_session(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T15:32:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(
                {"trades": [self.trade]}, registry, interval=1, now=now
            )
        self.assertEqual(report["alerts"], [])
        self.assertIn("Completed-session market data is incomplete",
                      report["errors"][0]["error"])

    def test_after_close_accepts_complete_session_through_1530(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        start = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        bars = [
            {"timestamp": (start + datetime.timedelta(minutes=index)).isoformat(),
             "low": 98, "high": 105}
            for index in range(330)
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T15:32:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(
                {"trades": [self.trade]}, registry, interval=1, now=now
            )
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["alerts"][0]["status"], "IN_RANGE")
        self.assertEqual(report["alerts"][0]["candle_timestamp"],
                         "2026-12-28T15:29:00+05:30")

    def test_after_close_accepts_interval_candle_overlapping_market_close(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        start = datetime.datetime.fromisoformat("2026-12-28T09:59:00+05:30")
        bars = [
            {"timestamp": (start + datetime.timedelta(minutes=2 * index)).isoformat(),
             "low": 98, "high": 105}
            for index in range(166)
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T15:32:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(
                {"trades": [self.trade]}, registry, interval=2, now=now
            )
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["alerts"][0]["status"], "IN_RANGE")
        self.assertEqual(report["alerts"][0]["candle_timestamp"],
                         "2026-12-28T15:29:00+05:30")

    def test_rejects_naive_timestamp(self):
        candle = self.candle()
        candle["timestamp"] = "2026-12-28T10:00:00"
        with self.assertRaises(monitor.MonitorError):
            monitor.evaluate_trade(self.trade, candle)

    def test_monitor_uses_verified_registry_and_latest_session_candle(self):
        ledger = {"trades": [self.trade]}
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[self.candle(low=94, high=100)]):
            report = monitor.monitor_open_trades(ledger, registry, now=now)
        self.assertEqual(report["alerts"][0]["status"], "STOP_TOUCHED")
        self.assertEqual(report["errors"], [])

    def test_earlier_stop_touch_is_not_hidden_by_later_recovery(self):
        ledger = {"trades": [self.trade]}
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 94, "high": 100},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(ledger, registry, now=now)
        self.assertEqual(report["alerts"][0]["status"], "STOP_TOUCHED")
        self.assertEqual(report["alerts"][0]["candle_timestamp"], bars[0]["timestamp"])

    def test_first_touch_is_chosen_chronologically_even_if_api_order_is_reversed(self):
        ledger = {"trades": [self.trade]}
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:02:00+05:30", "low": 99, "high": 111},
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 98, "high": 105},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 94, "high": 100},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(ledger, registry, now=now)
        self.assertEqual(report["alerts"][0]["status"], "STOP_TOUCHED")
        self.assertEqual(report["alerts"][0]["candle_timestamp"], bars[2]["timestamp"])

    def test_ignores_price_touches_before_manual_entry(self):
        ledger = {"trades": [dict(self.trade, opened_at="2026-12-28T10:01:00+05:30")]}
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 94, "high": 100},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(ledger, registry, now=now)
        self.assertEqual(report["alerts"][0]["status"], "IN_RANGE")
        self.assertEqual(report["alerts"][0]["candle_timestamp"], bars[1]["timestamp"])

    def test_entry_overlapping_candle_touch_is_reported_as_ambiguous(self):
        trade = dict(self.trade, opened_at="2026-12-28T10:00:30+05:30")
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        bars = [
            {"timestamp": "2026-12-28T10:00:00+05:30", "low": 94, "high": 100},
            {"timestamp": "2026-12-28T10:01:00+05:30", "low": 98, "high": 105},
        ]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=bars):
            report = monitor.monitor_open_trades(ledger={"trades": [trade]},
                                                 registry=registry, now=now)
        self.assertEqual(report["alerts"][0]["status"], "ENTRY_CANDLE_TOUCH_AMBIGUOUS")
        self.assertEqual(report["alerts"][0]["possible_touch_status"], "STOP_TOUCHED")
        self.assertTrue(report["alerts"][0]["action_required"])

    def test_previous_day_trade_fails_closed(self):
        trade = dict(self.trade, opened_at="2026-12-25T14:00:00+05:30")
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[self.candle()]):
            report = monitor.monitor_open_trades({"trades": [trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("different trading day", report["errors"][0]["error"])

    def test_missing_entry_timestamp_fails_closed(self):
        trade = dict(self.trade)
        trade.pop("opened_at")
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[self.candle()]):
            report = monitor.monitor_open_trades({"trades": [trade]}, registry, now=now)
        self.assertEqual(report["alerts"], [])
        self.assertIn("no recorded opened_at", report["errors"][0]["error"])

    def test_unverified_registry_key_fails_closed(self):
        registry = [{
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016",
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with self.assertRaisesRegex(monitor.MonitorError, "not explicitly verified"):
            monitor.monitor_open_trades({"trades": [self.trade]}, registry, now=now)

    def test_registry_rejects_duplicate_identity(self):
        row = {
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with self.assertRaisesRegex(monitor.MonitorError, "Duplicate instrument registry identity"):
            monitor.monitor_open_trades({"trades": [self.trade]}, [row, row], now=now)

    def test_monitor_resolves_renamed_symbol_by_stable_isin(self):
        trade = dict(self.trade, symbol="OLD")
        registry = [{
            "exchange": "NSE", "symbol": "NEW",
            "isin": "INE123A01016",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
        }]
        now = datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30")
        with patch.object(monitor.upstox, "fetch_intraday_candles", return_value=[self.candle()]) as fetch:
            report = monitor.monitor_open_trades({"trades": [trade]}, registry, now=now)
        fetch.assert_called_once_with("NSE_EQ|INE123A01016", "NSE", 1)
        self.assertEqual(report["alerts"][0]["status"], "IN_RANGE")
        self.assertEqual(report["alerts"][0]["isin"], "INE123A01016")
        self.assertEqual(report["errors"], [])

    def test_missing_registry_mapping_is_reported(self):
        report = monitor.monitor_open_trades({"trades": [self.trade]}, [], now=datetime.datetime.fromisoformat("2026-12-28T10:03:00+05:30"))
        self.assertEqual(len(report["errors"]), 1)
        self.assertEqual(report["alerts"], [])

    def test_cli_refuses_existing_report_without_overwriting_it(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            registry = pathlib.Path(directory) / "registry.json"
            output = pathlib.Path(directory) / "report.json"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            registry.write_text("[]", encoding="utf-8")
            output.write_text("previous report\\n", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = monitor.main(["--ledger", str(ledger), "--registry", str(registry),
                                     "--out", str(output)])
            self.assertEqual(code, 1)
            self.assertIn("refusing to overwrite monitor report", stderr.getvalue())
            self.assertEqual(output.read_text(encoding="utf-8"), "previous report\\n")

    def test_cli_rejects_output_path_equal_to_ledger(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            registry = pathlib.Path(directory) / "registry.json"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            registry.write_text("[]", encoding="utf-8")
            original = ledger.read_text(encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = monitor.main(["--ledger", str(ledger), "--registry", str(registry),
                                     "--out", str(ledger)])
            self.assertEqual(code, 1)
            self.assertIn("must differ from ledger and registry inputs", stderr.getvalue())
            self.assertEqual(ledger.read_text(encoding="utf-8"), original)

if __name__ == "__main__":
    unittest.main()

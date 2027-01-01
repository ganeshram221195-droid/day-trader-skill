import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import datetime

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("watch_trades", ROOT / "trader-india" / "watch_trades.py")
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


class WatchTradesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.config = self.root / "config.json"
        self.ledger = self.root / "ledger.json"
        self.registry = self.root / "registry.json"
        self.state = self.root / "state.json"
        self.config.write_text(json.dumps({
            "exchange_selection": "NSE", "nse_holidays": [],
            "paper": True, "live_trading_enabled": False,
        }))
        self.ledger.write_text(json.dumps({"trades": []}))
        self.registry.write_text("[]")

    def tearDown(self):
        self.temp.cleanup()

    def test_market_closed_does_not_call_monitor_or_dispatcher(self):
        now = datetime.datetime.fromisoformat("2026-12-28T08:00:00+05:30")
        with patch.object(watch.monitor, "monitor_open_trades") as monitor, \
             patch.object(watch.alerts, "dispatch_telegram") as dispatch:
            result = watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)
        self.assertEqual(result["status"], "MARKET_CLOSED")
        monitor.assert_not_called()
        dispatch.assert_not_called()

    def test_holiday_does_not_call_monitor(self):
        self.config.write_text(json.dumps({"exchange_selection": "NSE", "nse_holidays": ["2026-12-28"],
            "paper": True, "live_trading_enabled": False}))
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        with patch.object(watch.monitor, "monitor_open_trades") as monitor:
            result = watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)
        self.assertEqual(result["status"], "NON_TRADING_DAY")
        monitor.assert_not_called()

    def test_market_hours_run_monitor_and_dispatch_alerts(self):
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        report = {"alerts": [{"status": "IN_RANGE"}], "errors": []}
        delivery = {"delivered": [], "skipped": []}
        with patch.object(watch.monitor, "monitor_open_trades", return_value=report) as monitor, \
             patch.object(watch.alerts, "dispatch_telegram", return_value=delivery) as dispatch:
            result = watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)
        self.assertEqual(result["status"], "MONITORED")
        monitor.assert_called_once()
        dispatch.assert_called_once_with(report, self.state)

    def test_telegram_failure_is_reported_without_stopping_monitor_cycle(self):
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        report = {"alerts": [{"status": "STOP_TOUCHED"}], "errors": []}
        with patch.object(watch.monitor, "monitor_open_trades", return_value=report), \
             patch.object(watch.alerts, "dispatch_telegram", side_effect=watch.alerts.AlertError("offline")):
            result = watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)
        self.assertEqual(result["status"], "MONITORED")
        self.assertEqual(result["notification_error"], "offline")

    def test_live_enabled_config_is_rejected(self):
        self.config.write_text(json.dumps({
            "exchange_selection": "NSE", "nse_holidays": [],
            "paper": True, "live_trading_enabled": True,
        }))
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        with self.assertRaises(watch.WatchError):
            watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)

    def test_missing_paper_flags_are_rejected(self):
        self.config.write_text(json.dumps({"exchange_selection": "NSE", "nse_holidays": []}))
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        with self.assertRaises(watch.WatchError):
            watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)

    def test_invalid_exchange_is_rejected(self):
        self.config.write_text(json.dumps({
            "exchange_selection": "BOTH", "paper": True, "live_trading_enabled": False,
        }))
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00+05:30")
        with self.assertRaises(watch.WatchError):
            watch.run_cycle(self.ledger, self.registry, self.config, self.state, now=now)


    def test_naive_current_time_is_rejected_before_monitoring_or_dispatch(self):
        now = datetime.datetime.fromisoformat("2026-12-28T10:00:00")
        with patch.object(watch.monitor, "monitor_open_trades") as monitor, \
             patch.object(watch.alerts, "dispatch_telegram") as dispatch:
            with self.assertRaisesRegex(watch.WatchError, "must include a timezone"):
                watch.run_cycle(
                    self.ledger, self.registry, self.config, self.state, now=now
                )
        monitor.assert_not_called()
        dispatch.assert_not_called()

    def test_non_datetime_current_time_is_rejected_cleanly(self):
        with self.assertRaisesRegex(watch.WatchError, "must include a timezone"):
            watch.run_cycle(
                self.ledger, self.registry, self.config, self.state, now="2026-12-28T10:00:00"
            )


if __name__ == "__main__":
    unittest.main()

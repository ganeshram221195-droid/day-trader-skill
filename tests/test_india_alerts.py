import concurrent.futures
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_alerts", ROOT / "trader-india" / "alerts.py")
alerts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alerts)


class AlertTests(unittest.TestCase):
    def alert(self, status="STOP_TOUCHED"):
        return {
            "trade_id": "trade-1", "exchange": "NSE", "symbol": "AAA",
            "status": status, "action_required": status != "IN_RANGE",
            "stop_loss": 95, "target": 110,
            "candle_timestamp": "2026-12-28T10:00:00+05:30",
            "candle_low": 94, "candle_high": 100,
        }

    def test_format_includes_manual_only_warning(self):
        message = alerts.format_alert(self.alert())
        self.assertIn("MANUAL ACTION ONLY", message)
        self.assertIn("NSE:AAA", message)

    def test_dispatch_sends_actionable_alert_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            sent = []
            sender = lambda message, token=None, chat_id=None: sent.append(message)
            report = {"alerts": [self.alert()]}
            first = alerts.dispatch_telegram(report, state, sender=sender)
            second = alerts.dispatch_telegram(report, state, sender=sender)
            self.assertEqual(len(sent), 1)
            self.assertEqual(len(first["delivered"]), 1)
            self.assertEqual(len(second["skipped"]), 1)

    def test_new_candle_can_send_repeat_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            sent = []
            sender = lambda message, token=None, chat_id=None: sent.append(message)
            first = self.alert()
            second = dict(first, candle_timestamp="2026-12-28T10:01:00+05:30")
            alerts.dispatch_telegram({"alerts": [first]}, state, sender=sender)
            alerts.dispatch_telegram({"alerts": [second]}, state, sender=sender)
            self.assertEqual(len(sent), 2)

    def test_in_range_is_not_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            sent = []
            sender = lambda message, token=None, chat_id=None: sent.append(message)
            result = alerts.dispatch_telegram({"alerts": [self.alert("IN_RANGE")]}, state, sender=sender)
            self.assertEqual(sent, [])
            self.assertEqual(result["delivered"], [])

    def test_failed_send_is_not_marked_as_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            def fail(message, token=None, chat_id=None):
                raise alerts.AlertError("offline")
            with self.assertRaises(alerts.AlertError):
                alerts.dispatch_telegram({"alerts": [self.alert()]}, state, sender=fail)
            self.assertFalse(pathlib.Path(state).exists())


    def signal_result(self, status="PLAN_READY"):
        return {
            "exchange": "NSE", "symbol": "AAA",
            "signal_check": {
                "status": "TRIGGERED",
                "trigger": {"time": "2026-12-30T09:35:00+05:30", "close": 103.5, "vwap": 102.75, "volume": 12000},
                "opening_range_high": 103.0, "opening_range_low": 99.0,
            },
            "trade_plan": {
                "status": status, "execution": "MANUAL_ONLY",
                "entry": 103.5, "stop_loss": 99.0, "target": 112.5,
                "quantity": 40, "capital_required_inr": 4140.0,
                "max_planned_loss_inr": 190.0, "risk_budget_inr": 250.0,
                "risk_reward_gross": 2.0,
                "signal_time": "2026-12-30T09:35:00+05:30",
            },
        }

    def test_format_signal_alert_includes_plan_and_manual_only(self):
        message = alerts.format_signal_alert(self.signal_result())
        self.assertIn("WHY FLAGGED\n- 15-minute opening range", message)
        for value in ("NSE:AAA", "Breakout candle closed above session VWAP: 102.75.", "ENTRY: 103.5", "STOP-LOSS: 99.0",
                      "TARGET: 112.5", "QUANTITY: 40 shares",
                      "CAPITAL REQUIRED: INR 4140.0",
                      "MAX PLANNED LOSS: INR 190.0", "MANUAL REVIEW ONLY",
                      "No order was sent"):
            self.assertIn(value, message)

    def test_signal_alert_rejects_missing_or_invalid_vwap_confirmation(self):
        for vwap in (None, 103.5, float("nan"), True, 10 ** 10000):
            result = self.signal_result()
            if vwap is None:
                result["signal_check"]["trigger"].pop("vwap")
            else:
                result["signal_check"]["trigger"]["vwap"] = vwap
            with self.subTest(vwap=vwap):
                with self.assertRaisesRegex(alerts.AlertError, "VWAP confirmation"):
                    alerts.format_signal_alert(result)

    def test_dispatch_scan_sends_only_ready_plan_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            sent = []
            sender = lambda message, token=None, chat_id=None: sent.append(message)
            report = {
                "strategy": "orb", "paper": True, "live_trading_enabled": False,
                "errors": [], "results": [
                    self.signal_result(),
                    self.signal_result("CONFIG_REQUIRED"),
                    self.signal_result("RISK_LIMIT_BLOCKED"),
                ],
            }
            first = alerts.dispatch_scan_telegram(report, state, sender=sender)
            second = alerts.dispatch_scan_telegram(report, state, sender=sender)
            self.assertEqual(len(sent), 1)
            self.assertEqual(len(first["delivered"]), 1)
            self.assertEqual(len(second["skipped"]), 1)

    def test_dispatch_scan_rejects_partial_or_live_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            report = {
                "strategy": "orb", "paper": True, "live_trading_enabled": False,
                "errors": [{"symbol": "AAA", "error": "bad data"}],
                "results": [self.signal_result()],
            }
            with self.assertRaisesRegex(alerts.AlertError, "partial scan"):
                alerts.dispatch_scan_telegram(report, state, sender=lambda *a, **k: None)
            report["errors"] = []
            report["live_trading_enabled"] = True
            with self.assertRaisesRegex(alerts.AlertError, "paper=true"):
                alerts.dispatch_scan_telegram(report, state, sender=lambda *a, **k: None)

    def test_failed_signal_send_is_not_marked_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            def fail(message, token=None, chat_id=None):
                raise alerts.AlertError("offline")
            report = {
                "strategy": "orb", "paper": True, "live_trading_enabled": False,
                "errors": [], "results": [self.signal_result()],
            }
            with self.assertRaises(alerts.AlertError):
                alerts.dispatch_scan_telegram(report, state, sender=fail)
            self.assertFalse(pathlib.Path(state).exists())


    def test_state_save_is_atomic_and_preserves_previous_state_on_serialization_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "state.json"
            original = {"version": 1, "sent": ["already-sent"]}
            alerts._save_state(path, original)
            with self.assertRaises(alerts.AlertError):
                alerts._save_state(path, {"version": 1, "sent": [object()]})
            self.assertEqual(alerts._load_state(path), original)
            self.assertEqual(sorted(p.name for p in pathlib.Path(tmp).iterdir()),
                             ["state.json"])

    def test_state_rejects_invalid_versions_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "state.json"
            for state in (
                {"version": 2, "sent": []},
                {"version": 1, "sent": ["x", "x"]},
                {"version": 1, "sent": [None]},
            ):
                path.write_text(__import__("json").dumps(state), encoding="utf-8")
                with self.subTest(state=state):
                    with self.assertRaises(alerts.AlertError):
                        alerts._load_state(path)

    def test_concurrent_dispatch_sends_same_alert_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(pathlib.Path(tmp) / "state.json")
            report = {"alerts": [self.alert()]}
            sent = []
            def sender(message, token=None, chat_id=None):
                sent.append(message)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(
                    lambda _: alerts.dispatch_telegram(report, state, sender=sender),
                    range(8)
                ))
            self.assertEqual(len(sent), 1)
            self.assertEqual(sum(len(result["delivered"]) for result in results), 1)
            self.assertEqual(sum(len(result["skipped"]) for result in results), 7)


if __name__ == "__main__":
    unittest.main()

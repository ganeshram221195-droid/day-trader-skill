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


if __name__ == "__main__":
    unittest.main()

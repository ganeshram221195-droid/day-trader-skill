import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "scan_upstox", ROOT / "trader-india" / "scan_upstox.py"
)
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class UpstoxScannerTests(unittest.TestCase):
    def test_registry_keeps_exchange_specific_keys(self):
        rows = [
            {"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE123A01016", "tick_size": 0.01},
            {"exchange": "BSE", "symbol": "500001", "instrument_key": "BSE_EQ|INE123A01016"},
        ]
        loaded = scanner.load_registry_from_rows(rows, ("NSE", "BSE"))
        self.assertEqual(len(loaded), 2)
        self.assertEqual(loaded[0]["tick_size"], 0.01)

    def test_rejects_mismatched_exchange_key(self):
        rows = [{"exchange": "BSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE123A01016"}]
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.load_registry_from_rows(rows, ("BSE",))

    def test_orb_requires_five_minute_bars(self):
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.run_scan([], interval=1, strategy="orb")


    def test_triggered_signal_builds_manual_trade_plan(self):
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5}
        }
        settings = {
            "capital_inr": 25000,
            "max_loss_per_trade_inr": 125,
            "max_position_value_inr": None,
            "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0,
            "slippage_per_share_inr": 0.10,
            "instrument_tick_sizes": {"NSE:AAA": 0.05},
        }
        result = scanner.create_plan_for_signal(signal, {"exchange": "NSE", "symbol": "AAA"}, settings)
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(result["execution"], "MANUAL_ONLY")
        self.assertLessEqual(result["max_planned_loss_inr"], 125)

    def test_missing_tick_size_blocks_plan(self):
        signal = {
            "status": "TRIGGERED", "opening_range_low": 99.0,
            "trigger": {"close": 103.5}
        }
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 125,
            "max_position_value_inr": None, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.1,
            "instrument_tick_sizes": {},
        }
        result = scanner.create_plan_for_signal(signal, {"exchange": "NSE", "symbol": "AAA"}, settings)
        self.assertEqual(result["status"], "CONFIG_REQUIRED")

    def test_config_rejects_live_trading_flag(self):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
            json.dump({"paper": False, "live_trading_enabled": True}, handle)
            handle.flush()
            with self.assertRaises(scanner.upstox.UpstoxDataError):
                scanner.load_config(handle.name)


if __name__ == "__main__":
    unittest.main()

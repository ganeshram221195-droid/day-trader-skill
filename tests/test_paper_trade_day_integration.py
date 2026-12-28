import datetime
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1] / "trader-india"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orb = load("paper_day_orb", "orb.py")
planner = load("paper_day_trade_plan", "trade_plan.py")
ledger = load("paper_day_ledger", "paper_ledger.py")
analytics = load("paper_day_analytics", "paper_analytics.py")


class PaperTradeDayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-28"
        self.risk = {
            "max_loss_per_trade_inr": 250,
            "max_trades_per_day": 2,
            "max_daily_loss_inr": 500,
            "max_position_value_inr": 25000,
            "max_portfolio_exposure_inr": 25000,
        }
        self.bars = [
            {"timestamp": self.day + "T09:15:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 100, "high": 102, "low": 99, "close": 101},
            {"timestamp": self.day + "T09:20:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 101, "high": 101.5, "low": 98, "close": 100},
            {"timestamp": self.day + "T09:25:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 100, "high": 101, "low": 99, "close": 100.5},
            {"timestamp": self.day + "T09:30:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 102, "high": 104, "low": 101.5, "close": 103},
        ]
        self.now = datetime.datetime.fromisoformat(self.day + "T09:35:00+05:30")
        self.temp = tempfile.TemporaryDirectory()
        self.ledger_path = str(pathlib.Path(self.temp.name) / "paper.json")

    def tearDown(self):
        self.temp.cleanup()

    def _plan(self):
        signal = orb.evaluate_orb(self.bars, self.now, 15, 5)
        self.assertEqual(signal["status"], "TRIGGERED")
        plan = planner.build_orb_trade_plan(
            signal, capital_inr=25000, max_loss_per_trade_inr=250,
            risk_reward=2, tick_size=0.05, max_position_value_inr=25000,
            estimated_round_trip_cost_inr=20, slippage_per_share_inr=0.02,
        )
        self.assertEqual(plan["status"], "PLAN_READY")
        self.assertEqual(plan["execution"], "MANUAL_ONLY")
        self.assertLessEqual(plan["max_planned_loss_inr"], 250)
        return plan

    def test_full_simulated_day_signal_to_closed_trade_analytics(self):
        plan = self._plan()
        opened = ledger.record_open_trade(
            self.ledger_path, plan, plan["entry"], self.risk, self.day
        )
        self.assertEqual(opened["status"], "OPEN")
        self.assertEqual(opened["quantity"], plan["quantity"])
        snapshot_open = ledger.daily_snapshot(
            ledger.load_ledger(self.ledger_path), self.day
        )
        self.assertEqual(snapshot_open["open_trades"], 1)
        self.assertGreater(snapshot_open["open_planned_risk_inr"], 0)

        closed = ledger.close_paper_trade(
            self.ledger_path, opened["trade_id"], plan["target"],
            plan["estimated_round_trip_cost_inr"],
        )
        self.assertEqual(closed["status"], "CLOSED")
        self.assertIsNotNone(closed["closed_at"])

        report = analytics.build_report(ledger.load_ledger(self.ledger_path))
        self.assertEqual(report["summary"]["closed_trade_count"], 1)
        self.assertEqual(report["summary"]["open_trade_count"], 0)
        self.assertEqual(report["summary"]["trade_count"], 1)
        self.assertEqual(report["summary"]["net_pnl_inr"], closed["realized_pnl_inr"])
        self.assertIn("DEMO", report["by_symbol"])
        self.assertEqual(report["execution"], "READ_ONLY_ANALYTICS")

    def test_daily_risk_gate_blocks_new_entry_after_trade_count_limit(self):
        plan = self._plan()
        ledger.record_open_trade(self.ledger_path, plan, plan["entry"], self.risk, self.day)
        ledger.record_open_trade(self.ledger_path, plan, plan["entry"], self.risk, self.day)
        gate = ledger.check_daily_limits(
            ledger.load_ledger(self.ledger_path), self.risk, self.day
        )
        self.assertFalse(gate["allowed"])
        self.assertIn("Maximum trades per day reached", gate["reasons"])
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(
                self.ledger_path, plan, plan["entry"], self.risk, self.day
            )

    def test_bad_actual_fill_is_rejected_before_paper_entry(self):
        plan = self._plan()
        with self.assertRaisesRegex(ledger.PaperLedgerError, "raises estimated risk"):
            ledger.record_open_trade(
                self.ledger_path, plan, plan["entry"] + 10, self.risk, self.day
            )
        self.assertEqual(ledger.load_ledger(self.ledger_path)["trades"], [])


if __name__ == "__main__":
    unittest.main()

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
scanner = load("paper_day_scanner", "scan_upstox.py")
from unittest.mock import patch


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
             "symbol": "DEMO", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
            {"timestamp": self.day + "T09:20:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 101, "high": 101.5, "low": 98, "close": 100, "volume": 1000},
            {"timestamp": self.day + "T09:25:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1000},
            {"timestamp": self.day + "T09:30:00+05:30", "exchange": "NSE",
             "symbol": "DEMO", "open": 102, "high": 104, "low": 101.5, "close": 103, "volume": 1000},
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

    def _plan_for_symbol(self, symbol, day=None):
        day = day or self.day
        bars = [
            dict(bar, timestamp=day + bar["timestamp"][10:], symbol=symbol)
            for bar in self.bars
        ]
        signal = orb.evaluate_orb(
            bars, datetime.datetime.fromisoformat(day + "T09:35:00+05:30"), 15, 5
        )
        self.assertEqual(signal["status"], "TRIGGERED")
        return planner.build_orb_trade_plan(
            signal, capital_inr=25000, max_loss_per_trade_inr=250,
            risk_reward=2, tick_size=0.05, max_position_value_inr=25000,
            estimated_round_trip_cost_inr=20, slippage_per_share_inr=0.02,
        )

    def test_competing_symbol_signals_respect_aggregate_exposure_cap(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=5000)
        alpha = self._plan_for_symbol("ALPHA")
        beta = self._plan_for_symbol("BETA")
        first = ledger.record_open_trade(
            self.ledger_path, alpha, alpha["entry"], risk, self.day
        )
        self.assertLessEqual(first["actual_entry"] * first["quantity"], 5000)
        with self.assertRaisesRegex(ledger.PaperLedgerError, "maximum portfolio exposure"):
            ledger.record_open_trade(
                self.ledger_path, beta, beta["entry"], risk, self.day
            )
        saved = ledger.load_ledger(self.ledger_path)["trades"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["symbol"], "ALPHA")

    def test_open_exposure_carries_across_days_then_releases_after_exit(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=5000)
        day_one_plan = self._plan_for_symbol("ALPHA", "2026-12-28")
        day_two_plan = self._plan_for_symbol("BETA", "2026-12-29")
        first = ledger.record_open_trade(
            self.ledger_path, day_one_plan, day_one_plan["entry"], risk, "2026-12-28"
        )
        with self.assertRaisesRegex(ledger.PaperLedgerError, "maximum portfolio exposure"):
            ledger.record_open_trade(
                self.ledger_path, day_two_plan, day_two_plan["entry"], risk, "2026-12-29"
            )
        ledger.close_paper_trade(
            self.ledger_path, first["trade_id"], day_one_plan["target"],
            day_one_plan["estimated_round_trip_cost_inr"],
        )
        second = ledger.record_open_trade(
            self.ledger_path, day_two_plan, day_two_plan["entry"], risk, "2026-12-29"
        )
        self.assertEqual(second["symbol"], "BETA")
        report = analytics.build_report(ledger.load_ledger(self.ledger_path))
        self.assertEqual(report["summary"]["closed_trade_count"], 1)
        self.assertEqual(report["summary"]["open_trade_count"], 1)
        self.assertIn("2026-12-28", report["by_day"])
        self.assertNotIn("2026-12-29", report["by_day"])

    def test_upstox_scanner_to_plan_to_ledger_uses_daily_risk_gate(self):
        rows = [{
            "exchange": "NSE", "symbol": "DEMO", "name": "Demo Ltd",
            "instrument_key": "NSE_EQ|INE123A01016", "tick_size": 0.05,
        }]
        settings = {
            "capital_inr": 25000,
            "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000,
            "risk_reward": 2,
            "estimated_round_trip_cost_inr": 20,
            "slippage_per_share_inr": 0.02,
            "instrument_tick_sizes": {},
        }
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=self.bars):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb", now=self.now,
                plan_settings=settings,
                daily_risk_gate=ledger.check_daily_limits(
                    {"trades": []}, self.risk, self.day
                ),
            )
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["results"][0]["status"], "TRIGGERED")
        plan = report["results"][0]["trade_plan"]
        self.assertEqual(plan["status"], "PLAN_READY")
        opened = ledger.record_open_trade(
            self.ledger_path, plan, plan["entry"], self.risk, self.day
        )
        self.assertEqual(opened["symbol"], "DEMO")

    def test_scanner_marks_signal_blocked_when_daily_gate_is_closed(self):
        rows = [{
            "exchange": "NSE", "symbol": "DEMO", "name": "Demo Ltd",
            "instrument_key": "NSE_EQ|INE123A01016", "tick_size": 0.05,
        }]
        settings = {
            "capital_inr": 25000,
            "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000,
            "risk_reward": 2,
            "estimated_round_trip_cost_inr": 20,
            "slippage_per_share_inr": 0.02,
            "instrument_tick_sizes": {},
        }
        closed_gate = {"allowed": False, "reasons": ["Maximum daily loss reached"]}
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=self.bars):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb", now=self.now,
                plan_settings=settings, daily_risk_gate=closed_gate,
            )
        self.assertEqual(report["results"][0]["status"], "TRIGGERED")
        self.assertEqual(report["results"][0]["trade_plan"]["status"], "RISK_LIMIT_BLOCKED")
        self.assertEqual(ledger.load_ledger(self.ledger_path)["trades"], [])

    def test_daily_loss_limit_resets_on_new_date_but_open_exposure_persists(self):
        risk = dict(self.risk, max_daily_loss_inr=250, max_portfolio_exposure_inr=25000)
        first_plan = self._plan_for_symbol("ALPHA", "2026-12-28")
        first = ledger.record_open_trade(
            self.ledger_path, first_plan, first_plan["entry"], risk, "2026-12-28"
        )
        # A gap below the stop creates a realized loss above the daily cap.
        # The planned risk was still within the cap when the entry was accepted.
        ledger.close_paper_trade(
            self.ledger_path, first["trade_id"], first_plan["stop_loss"] - 1.5,
            first_plan["estimated_round_trip_cost_inr"],
        )
        day_one_gate = ledger.check_daily_limits(
            ledger.load_ledger(self.ledger_path), risk, "2026-12-28"
        )
        self.assertFalse(day_one_gate["allowed"])
        self.assertIn("Maximum daily loss reached", day_one_gate["reasons"])

        second_plan = self._plan_for_symbol("BETA", "2026-12-29")
        day_two_gate = ledger.check_daily_limits(
            ledger.load_ledger(self.ledger_path), risk, "2026-12-29"
        )
        self.assertTrue(day_two_gate["allowed"])
        second = ledger.record_open_trade(
            self.ledger_path, second_plan, second_plan["entry"], risk, "2026-12-29"
        )
        self.assertEqual(second["status"], "OPEN")
        report = analytics.build_report(ledger.load_ledger(self.ledger_path))
        self.assertEqual(report["summary"]["closed_trade_count"], 1)
        self.assertEqual(report["summary"]["open_trade_count"], 1)
        self.assertIn("2026-12-28", report["by_day"])
        self.assertNotIn("2026-12-29", report["by_day"])

    def test_bad_actual_fill_is_rejected_before_paper_entry(self):
        plan = self._plan()
        plan["target"] = plan["entry"] + 20
        with self.assertRaisesRegex(ledger.PaperLedgerError, "raises estimated risk"):
            ledger.record_open_trade(
                self.ledger_path, plan, plan["entry"] + 10, self.risk, self.day
            )
        self.assertEqual(ledger.load_ledger(self.ledger_path)["trades"], [])


if __name__ == "__main__":
    unittest.main()

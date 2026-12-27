import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("paper_ledger", ROOT / "trader-india" / "paper_ledger.py")
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


class PaperLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(pathlib.Path(self.temp.name) / "paper.json")
        self.risk = {"max_trades_per_day": 2, "max_daily_loss_inr": 500, "max_loss_per_trade_inr": 250}
        self.plan = {
            "status": "PLAN_READY", "execution": "MANUAL_ONLY",
            "exchange": "NSE", "symbol": "TEST", "strategy": "ORB",
            "quantity": 10, "entry": 100, "stop_loss": 95, "target": 110,
            "max_planned_loss_inr": 250,
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_open_and_close_manual_paper_trade(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100.5, self.risk, "2026-12-28")
        closed = ledger.close_paper_trade(self.path, trade["trade_id"], 110, 5)
        self.assertEqual(closed["realized_pnl_inr"], 90.0)
        self.assertEqual(ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")["trades_opened"], 1)

    def test_blocks_after_daily_trade_limit(self):
        for _ in range(2):
            ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")

    def test_blocks_after_daily_loss_limit(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        ledger.close_paper_trade(self.path, trade["trade_id"], 40, 0)
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")

    def test_open_risk_is_reserved_against_daily_cap(self):
        ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        snapshot = ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")
        self.assertEqual(snapshot["open_planned_risk_inr"], 250)
        self.assertEqual(snapshot["daily_loss_inr"], 250)
        ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        snapshot = ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")
        self.assertEqual(snapshot["daily_loss_inr"], 500)
        self.assertFalse(ledger.check_daily_limits(ledger.load_ledger(self.path), self.risk, "2026-12-28")["allowed"])

    def test_rejects_plan_over_per_trade_risk(self):
        plan = dict(self.plan, max_planned_loss_inr=251)
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")

    def test_rejects_non_manual_plan(self):
        plan = dict(self.plan, execution="BROKER")
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")


if __name__ == "__main__":
    unittest.main()

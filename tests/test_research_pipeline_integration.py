import datetime
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1] / "trader-india"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collector = load("pipeline_collector", "collect_upstox_history.py")
journal = load("pipeline_signal_journal", "signal_journal.py")
outcomes = load("pipeline_outcomes", "evaluate_signal_outcomes.py")


class ResearchPipelineIntegrationTests(unittest.TestCase):
    def test_collected_dataset_is_accepted_by_outcome_evaluator(self):
        rows = [{"exchange": "NSE", "symbol": "AAA",
                 "instrument_key": "NSE_EQ|INE123A01016", "isin": "INE123A01016"}]
        fetched = [{
            "timestamp": "2026-12-28T09:35:00+05:30", "exchange": "NSE",
            "instrument_key": "NSE_EQ|INE123A01016", "open": 103,
            "high": 108, "low": 102, "close": 107, "volume": 100,
        }]
        with patch.object(collector.upstox, "fetch_historical_candles", return_value=fetched):
            candles, errors = collector.collect(
                rows, datetime.date(2026, 12, 28), datetime.date(2026, 12, 28),
                interval=5, pause_seconds=0,
            )
        self.assertEqual(errors, [])
        dataset = collector.build_report(
            rows, candles, datetime.date(2026, 12, 28),
            datetime.date(2026, 12, 28), 5,
        )
        parsed = outcomes.load_candles_from_payload(dataset) if hasattr(outcomes, "load_candles_from_payload") else None
        if parsed is None:
            # Exercise the same file-loading interface used by the CLI.
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "candles.json"
                path.write_text(json.dumps(dataset), encoding="utf-8")
                parsed = outcomes.load_candles(path)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["symbol"], "AAA")

    def test_journal_output_flows_into_outcome_evaluator(self):
        scan = {
            "strategy": "orb", "interval_minutes": 5, "paper": True,
            "live_trading_enabled": False,
            "results": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "status": "TRIGGERED",
                "latest_bar": {"timestamp": "2026-12-28T09:30:00+05:30"},
                "signal_check": {
                    "status": "TRIGGERED", "opening_range_high": 102,
                    "opening_range_low": 98,
                    "trigger": {"time": "2026-12-28T09:30:00+05:30", "close": 103},
                },
                "trade_plan": {"status": "CONFIG_REQUIRED"},
            }],
        }
        future_candles = [{
            "timestamp": "2026-12-28T09:35:00+05:30", "exchange": "NSE",
            "symbol": "AAA", "isin": "INE123A01016", "open": 103, "high": 108, "low": 102,
            "close": 107, "volume": 100,
        }]
        with tempfile.TemporaryDirectory() as folder:
            journal_path = pathlib.Path(folder) / "signals.jsonl"
            result = journal.record_report(scan, journal_path)
            self.assertEqual(result["new_records"], 1)
            records = outcomes.load_journal(journal_path)
            report = outcomes.evaluate_journal(records, outcomes.load_candle_rows(future_candles)
                if hasattr(outcomes, "load_candle_rows") else [
                    dict(future_candles[0], timestamp=outcomes._stamp(future_candles[0]["timestamp"], "test"))
                ], {"NSE:INE123A01016": 0.05}, risk_reward=1)
            self.assertEqual(report["summary"]["EVALUATED"], 1)
            self.assertEqual(report["outcomes"][0]["exit_reason"], "TARGET")


if __name__ == "__main__":
    unittest.main()

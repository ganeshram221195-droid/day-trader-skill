import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "paper_analytics", ROOT / "trader-india" / "paper_analytics.py"
)
analytics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analytics)


class PaperAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.ledger = {"trades": [
            {"trade_id": "a", "trade_date": "2026-12-01", "closed_at": "2026-12-01T10:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": 100, "strategy": "ORB", "symbol": "AAA"},
            {"trade_id": "b", "trade_date": "2026-12-01", "closed_at": "2026-12-01T11:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": -40, "strategy": "ORB", "symbol": "BBB"},
            {"trade_id": "c", "trade_date": "2026-12-02", "closed_at": "2026-12-02T10:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": 0, "strategy": "VWAP", "symbol": "AAA"},
            {"trade_id": "d", "trade_date": "2026-12-02", "status": "OPEN",
             "planned_risk_inr": 100, "strategy": "ORB", "symbol": "CCC"},
        ]}

    def test_summary_win_loss_expectancy_profit_factor(self):
        report = analytics.build_report(self.ledger)
        summary = report["summary"]
        self.assertEqual(summary["closed_trade_count"], 3)
        self.assertEqual(summary["open_trade_count"], 1)
        self.assertEqual(summary["net_pnl_inr"], 60)
        self.assertEqual(summary["win_rate_pct"], 33.33)
        self.assertEqual(summary["average_win_inr"], 100)
        self.assertEqual(summary["average_loss_inr"], -40)
        self.assertEqual(summary["profit_factor"], 2.5)
        self.assertEqual(summary["expectancy_inr"], 20)

    def test_rejects_overflowing_aggregate_profit_and_loss_totals(self):
        for values in ((1e308, 1e308), (-1e308, -1e308)):
            ledger = {"trades": [
                {
                    "trade_id": "overflow-%s" % index,
                    "trade_date": "2026-12-01",
                    "closed_at": "2026-12-01T10:%02d:00+05:30" % index,
                    "status": "CLOSED",
                    "realized_pnl_inr": value,
                }
                for index, value in enumerate(values)
            ]}
            with self.subTest(values=values):
                with self.assertRaisesRegex(
                    analytics.AnalyticsError,
                    "Aggregate paper-trade P&L exceeds the supported numeric range",
                ):
                    analytics.build_report(ledger)

    def test_drawdown_uses_chronological_realized_equity(self):
        report = analytics.build_report(self.ledger)
        self.assertEqual(report["summary"]["max_drawdown_inr"], 40)

    def test_grouped_day_strategy_and_symbol_stats(self):
        report = analytics.build_report(self.ledger)
        self.assertEqual(report["by_day"]["2026-12-01"]["net_pnl_inr"], 60)
        self.assertEqual(report["by_strategy"]["ORB"]["trade_count"], 2)
        self.assertEqual(report["by_symbol"]["AAA"]["trade_count"], 2)

    def test_open_trades_excluded_from_performance(self):
        report = analytics.build_report(self.ledger)
        self.assertNotIn("CCC", report["by_symbol"])
        self.assertEqual(report["summary"]["trade_count"], 3)

    def test_no_losses_has_explicit_infinite_profit_factor(self):
        report = analytics.build_report({"trades": [
            {"trade_id": "x", "trade_date": "2026-12-01", "closed_at": "2026-12-01T10:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": 25}
        ]})
        self.assertEqual(report["summary"]["profit_factor"], "INF")

    def test_invalid_closed_trade_data_fails_closed(self):
        with self.assertRaisesRegex(analytics.AnalyticsError, "invalid realized_pnl"):
            analytics.build_report({"trades": [
                {"trade_id": "x", "trade_date": "2026-12-01", "status": "CLOSED",
                 "realized_pnl_inr": "not-a-number"}
            ]})

    def test_rejects_duplicate_ids_and_unsupported_status(self):
        duplicate = {"trades": [
            {"trade_id": "x", "trade_date": "2026-12-01", "status": "OPEN", "planned_risk_inr": 1},
            {"trade_id": "x", "trade_date": "2026-12-01", "status": "CLOSED",
             "realized_pnl_inr": 1, "closed_at": "2026-12-01T10:00:00+05:30"},
        ]}
        with self.assertRaisesRegex(analytics.AnalyticsError, "duplicate trade ID"):
            analytics.build_report(duplicate)
        with self.assertRaisesRegex(analytics.AnalyticsError, "unsupported status"):
            analytics.build_report({"trades": [
                {"trade_id": "x", "trade_date": "2026-12-01", "status": "VOID"}
            ]})

    def test_rejects_closed_trade_without_timezone_aware_close_time(self):
        for closed_at in ("2026-12-01T10:00:00", None):
            with self.subTest(closed_at=closed_at):
                with self.assertRaises(analytics.AnalyticsError):
                    analytics.build_report({"trades": [
                        {"trade_id": "x", "trade_date": "2026-12-01",
                         "status": "CLOSED", "realized_pnl_inr": 5, "closed_at": closed_at}
                    ]})

    def test_rejects_boolean_and_numeric_string_accounting_values(self):
        for value in (True, "12.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(analytics.AnalyticsError, "invalid realized_pnl_inr"):
                    analytics.build_report({"trades": [{
                        "trade_id": "invalid-pnl", "trade_date": "2026-12-01",
                        "closed_at": "2026-12-01T10:00:00+05:30",
                        "status": "CLOSED", "realized_pnl_inr": value,
                    }]})
                with self.assertRaisesRegex(analytics.AnalyticsError, "invalid planned_risk_inr"):
                    analytics.build_report({"trades": [{
                        "trade_id": "invalid-risk", "trade_date": "2026-12-01",
                        "status": "OPEN", "planned_risk_inr": value,
                    }]})

    def test_rejects_unsupported_ledger_schema_version(self):
        for version in (0, 2, True, "1"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(analytics.AnalyticsError, "Unsupported paper ledger schema version"):
                    analytics.build_report({"version": version, "trades": []})

    def test_rejects_negative_open_trade_risk(self):
        with self.assertRaisesRegex(analytics.AnalyticsError, "negative planned_risk_inr"):
            analytics.build_report({"trades": [{
                "trade_id": "negative-risk", "trade_date": "2026-12-01",
                "status": "OPEN", "planned_risk_inr": -1,
            }]})

    def test_open_trade_risk_must_be_finite(self):
        with self.assertRaisesRegex(analytics.AnalyticsError, "planned_risk_inr"):
            analytics.build_report({"trades": [
                {"trade_id": "x", "trade_date": "2026-12-01",
                 "status": "OPEN", "planned_risk_inr": float("nan")}
            ]})

    def test_empty_ledger_returns_zero_metrics(self):
        summary = analytics.build_report({"trades": []})["summary"]
        self.assertEqual(summary["trade_count"], 0)
        self.assertEqual(summary["net_pnl_inr"], 0)
        self.assertEqual(summary["profit_factor"], None)

    def test_accepts_utc_close_timestamp_when_ist_trade_date_matches(self):
        ledger = {"trades": [
            {"trade_id": "utc-close", "trade_date": "2026-12-29",
             "closed_at": "2026-12-28T19:30:00+00:00",
             "status": "CLOSED", "realized_pnl_inr": 10}
        ]}
        report = analytics.build_report(ledger)
        self.assertEqual(report["by_day"]["2026-12-29"]["trade_count"], 1)

    def test_accepts_trade_closed_on_later_ist_date(self):
        ledger = {"trades": [
            {"trade_id": "overnight-close", "trade_date": "2026-12-28",
             "closed_at": "2026-12-28T19:30:00+00:00",
             "status": "CLOSED", "realized_pnl_inr": 10}
        ]}
        report = analytics.build_report(ledger)
        self.assertEqual(report["by_day"]["2026-12-28"]["trade_count"], 1)
        self.assertNotIn("2026-12-29", report["by_day"])

    def test_cli_refuses_existing_report_without_overwriting_it(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            output = pathlib.Path(directory) / "report.json"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            output.write_text("previous report\\n", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = analytics.main(["--ledger", str(ledger), "--out", str(output)])
            self.assertEqual(code, 1)
            self.assertIn("refusing to overwrite analytics report", stderr.getvalue())
            self.assertEqual(output.read_text(encoding="utf-8"), "previous report\\n")

    def test_cli_rejects_output_path_equal_to_ledger(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            original = ledger.read_text(encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = analytics.main(["--ledger", str(ledger), "--out", str(ledger)])
            self.assertEqual(code, 1)
            self.assertIn("must differ from ledger input", stderr.getvalue())
            self.assertEqual(ledger.read_text(encoding="utf-8"), original)

if __name__ == "__main__":
    unittest.main()

import copy
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "backtest_imported_prices", ROOT / "trader-india" / "backtest_imported_prices.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ImportedPriceBacktestTests(unittest.TestCase):
    def setUp(self):
        self.universe = {
            "schema_version": 1, "universe_name": "TEST INDEX", "exchange": "NSE",
            "coverage_from": "2026-01-01", "coverage_to": "2026-12-31",
            "coverage_verified": True, "coverage_source": "https://example.com/universe",
            "memberships": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE000A01011",
                "instrument_key": None, "instrument_key_verified": False,
                "effective_from": "2026-01-01", "effective_to": "2026-12-31",
                "verified": True, "source": "https://example.com/member"
            }]
        }
        self.dataset = {
            "schema_version": 1, "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
            "provider": "Test Vendor", "interval_minutes": 5,
            "price_adjustment_status": "ADJUSTED_VERIFIED",
            "source": {"file_name": "prices.csv", "sha256": "a" * 64},
            "candles": [{
                "timestamp": "2026-01-05T09:15:00+05:30", "exchange": "NSE",
                "symbol": "AAA", "isin": "INE000A01011",
                "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000
            }, {
                "timestamp": "2026-01-20T09:15:00+05:30", "exchange": "NSE",
                "symbol": "AAA", "isin": "INE000A01011",
                "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000
            }],
            "identity_validation": {"status": "PASSED"}
        }
        self.config = {
            "paper": True, "live_trading_enabled": False, "capital_inr": 25000,
            "risk_limits": {"max_loss_per_trade_inr": 250, "max_daily_loss_inr": 500,
                            "max_trades_per_day": 2, "max_position_value_inr": 25000},
            "trade_plan_cost_estimates": {"estimated_round_trip_cost_inr": 65,
                                          "slippage_per_share_inr": 0.05},
            "instrument_tick_sizes": {"NSE:INE000A01011": 0.05},
            "corporate_actions_adjustment": {"enabled": False}
        }
        self.calendar = {
            "schema_version": 1, "year": 2026,
            "exchanges": {"NSE": {"closed_dates": [], "special_sessions": []},
                          "BSE": {"closed_dates": [], "special_sessions": []}}
        }

    def run_it(self, **updates):
        args = dict(dataset=self.dataset, universe=self.universe, config=self.config,
                    calendar_doc=self.calendar, from_date="2026-01-01",
                    to_date="2026-01-31", split_date="2026-01-15")
        args.update(updates)
        return module.run_imported_backtest(**args)

    def test_rejects_boolean_and_string_risk_numbers(self):
        for value in (True, "250"):
            with self.subTest(value=value):
                config = copy.deepcopy(self.config)
                config["capital_inr"] = value
                with self.assertRaisesRegex(module.ImportedBacktestError, "capital_inr must be a JSON number"):
                    self.run_it(config=config)

    def test_rejects_non_string_and_noncanonical_backtest_dates(self):
        for dates in ((20260101, "2026-01-31", "2026-01-15"),
                      ("2026-1-1", "2026-01-31", "2026-01-15")):
            with self.subTest(dates=dates):
                with self.assertRaisesRegex(module.ImportedBacktestError, "canonical YYYY-MM-DD"):
                    self.run_it(from_date=dates[0], to_date=dates[1], split_date=dates[2])

    def test_rejects_boolean_or_string_cost_assumptions(self):
        for field, value in (("estimated_round_trip_cost_inr", True),
                             ("slippage_per_share_inr", "0.05")):
            with self.subTest(field=field, value=value):
                config = copy.deepcopy(self.config)
                config["trade_plan_cost_estimates"][field] = value
                with self.assertRaisesRegex(module.ImportedBacktestError, "Cost assumptions must be JSON numbers"):
                    self.run_it(config=config)

    def test_rejects_non_integer_or_boolean_daily_trade_limit(self):
        for value in (True, 2.5, "2", 0):
            with self.subTest(value=value):
                config = copy.deepcopy(self.config)
                config["risk_limits"]["max_trades_per_day"] = value
                with self.assertRaisesRegex(module.ImportedBacktestError, "max_trades_per_day must be a positive JSON integer"):
                    self.run_it(config=config)

    def test_refuses_dataset_without_identity_gate(self):
        data = copy.deepcopy(self.dataset)
        data.pop("identity_validation")
        with self.assertRaisesRegex(module.ImportedBacktestError, "must first pass"):
            self.run_it(dataset=data)

    def test_revalidates_identity_instead_of_trusting_flag(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["isin"] = "INE999Z01011"
        with self.assertRaisesRegex(module.ImportedBacktestError, "identity revalidation failed"):
            self.run_it(dataset=data)

    def test_rejects_non_object_corporate_action_config_even_when_empty(self):
        for value in ([], "", False):
            with self.subTest(value=value):
                config = copy.deepcopy(self.config)
                config["corporate_actions_adjustment"] = value
                with self.assertRaisesRegex(module.ImportedBacktestError, "corporate_actions_adjustment must be an object"):
                    self.run_it(config=config)

    def test_refuses_unknown_adjustment_status(self):
        data = copy.deepcopy(self.dataset)
        data["price_adjustment_status"] = "UNKNOWN"
        with self.assertRaisesRegex(module.ImportedBacktestError, "UNKNOWN"):
            self.run_it(dataset=data)

    def test_refuses_config_over_project_risk_limits(self):
        config = copy.deepcopy(self.config)
        config["risk_limits"]["max_loss_per_trade_inr"] = 251
        with self.assertRaisesRegex(module.ImportedBacktestError, "exceeds project limits"):
            self.run_it(config=config)

    def test_refuses_symbol_keyed_tick_size_without_isin_key(self):
        config = copy.deepcopy(self.config)
        config["instrument_tick_sizes"] = {"NSE:AAA": 0.05}
        with self.assertRaisesRegex(module.ImportedBacktestError, "verified rupee tick size for NSE:INE000A01011"):
            self.run_it(config=config)

    def test_refuses_missing_candle_isin_for_tick_size_lookup(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0].pop("isin")
        with self.assertRaisesRegex(module.ImportedBacktestError, "identity revalidation failed"):
            self.run_it(dataset=data)

    def test_refuses_missing_verified_tick_size(self):
        config = copy.deepcopy(self.config)
        config["instrument_tick_sizes"] = {}
        with self.assertRaisesRegex(module.ImportedBacktestError, "verified rupee tick"):
            self.run_it(config=config)

    def test_refuses_dataset_outside_requested_range(self):
        data = copy.deepcopy(self.dataset)
        data["candles"][0]["timestamp"] = "2026-02-02T09:15:00+05:30"
        with self.assertRaisesRegex(module.ImportedBacktestError, "outside requested date range"):
            self.run_it(dataset=data)

    def test_refuses_calendar_from_wrong_year(self):
        calendar = copy.deepcopy(self.calendar)
        calendar["year"] = 2025
        with self.assertRaisesRegex(module.ImportedBacktestError, "matching the requested period"):
            self.run_it(calendar_doc=calendar)

    def test_refuses_candles_on_dates_listed_closed_or_special_by_unverified_calendar(self):
        for field, value in (
            ("closed_dates", ["2026-01-05"]),
            ("special_sessions", [
                {"date": "2026-01-05", "description": "Special session",
                 "start_time": "14:20", "end_time": "15:30"}
            ]),
        ):
            with self.subTest(field=field):
                calendar = copy.deepcopy(self.calendar)
                calendar["exchanges"]["NSE"][field] = value
                with self.assertRaisesRegex(
                        module.ImportedBacktestError,
                        "listed as closed or special by the unverified calendar"):
                    self.run_it(calendar_doc=calendar)

    def test_refuses_universe_that_does_not_cover_requested_period(self):
        universe = copy.deepcopy(self.universe)
        universe["coverage_to"] = "2026-01-20"
        universe["memberships"][0]["effective_to"] = "2026-01-20"
        with self.assertRaisesRegex(module.ImportedBacktestError, "does not cover"):
            self.run_it(universe=universe)

    def test_refuses_portfolio_exposure_above_project_ceiling(self):
        config = copy.deepcopy(self.config)
        config["risk_limits"]["max_portfolio_exposure_inr"] = 25001
        with self.assertRaisesRegex(module.ImportedBacktestError, "exceeds ₹25,000"):
            self.run_it(config=config)

    def test_refuses_empty_development_or_out_of_sample_partition(self):
        for day, message in (
            ("2026-01-20", "No validated candles exist in the development period"),
            ("2026-01-05", "No validated candles exist in the out-of-sample period"),
        ):
            with self.subTest(day=day):
                data = copy.deepcopy(self.dataset)
                data["candles"] = [copy.deepcopy(data["candles"][0])]
                data["candles"][0]["timestamp"] = day + "T09:15:00+05:30"
                with self.assertRaisesRegex(module.ImportedBacktestError, message):
                    self.run_it(dataset=data)

    def test_returns_paper_only_report_with_evidence_caveats(self):
        data = copy.deepcopy(self.dataset)
        report = self.run_it(dataset=data)
        self.assertIs(report["paper"], True)
        self.assertIs(report["live_trading_enabled"], False)
        self.assertFalse(report["price_history_completeness_verified"])
        self.assertTrue(report["survivorship_bias_possible"])
        self.assertEqual(report["research_evidence_status"],
                         "INCOMPLETE_PRICE_HISTORY_AND_SURVIVORSHIP_EVIDENCE")
        self.assertTrue(report["universe"]["membership_archive_schema_validated"])
        self.assertTrue(report["universe"]["membership_intervals_validated"])
        self.assertFalse(report["universe"]["membership_archive_validated"])
        self.assertTrue(report["universe"]["membership_coverage_claimed_verified"])
        self.assertFalse(report["universe"]["membership_coverage_verified"])
        self.assertFalse(report["universe"]["source_manifest_structurally_complete"])
        self.assertFalse(report["universe"]["source_evidence_content_verified"])
        self.assertFalse(report["universe"]["price_history_coverage_verified"])
        self.assertTrue(report["session_calendar"]["schema_validated"])
        self.assertEqual(report["signal_confirmation"],
                         "CLOSE_ABOVE_OPENING_RANGE_AND_SESSION_VWAP")
        self.assertEqual(report["opening_range_minutes"], 15)
        self.assertEqual(report["ambiguity_policy"], "STOP_FIRST")
        self.assertFalse(report["session_calendar"]["source_authenticity_verified"])
        self.assertFalse(report["session_calendar"]["calendar_completeness_verified"])
        self.assertFalse(report["session_calendar"]["calendar_entries_used_to_suppress_sessions"])
        self.assertTrue(report["session_calendar"]["listed_closed_or_special_dates_rejected"])


    def test_output_path_must_not_overwrite_any_input_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            source = root / "dataset.json"
            source.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(
                    module.ImportedBacktestError, "distinct from every input file"):
                module._validate_output_path(source, (source, root / "universe.json"))
            # Resolve symlink aliases too, so an alternate path cannot overwrite an input.
            alias = root / "dataset-alias.json"
            try:
                alias.symlink_to(source)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are unavailable on this runner")
            with self.assertRaisesRegex(
                    module.ImportedBacktestError, "distinct from every input file"):
                module._validate_output_path(alias, (source,))

    def test_output_path_allows_a_distinct_report_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            source = root / "dataset.json"
            destination = root / "report.json"
            source.write_text("{}", encoding="utf-8")
            self.assertEqual(
                module._validate_output_path(destination, (source,)),
                destination.resolve(),
            )

    def test_cli_refuses_to_overwrite_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            inputs = []
            for name in ("dataset", "universe", "config", "calendar"):
                path = root / (name + ".json")
                path.write_text("{}", encoding="utf-8")
                inputs.append(path)
            output = root / "existing-report.json"
            output.write_text("preserve this earlier report\\n", encoding="utf-8")
            argv = [
                "--dataset", str(inputs[0]), "--universe", str(inputs[1]),
                "--config", str(inputs[2]), "--calendar", str(inputs[3]),
                "--from-date", "2026-01-01", "--to-date", "2026-01-31",
                "--split-date", "2026-01-15", "--out", str(output),
            ]
            from unittest.mock import patch
            with patch.object(module, "run_imported_backtest", return_value={}) as replay:
                self.assertEqual(module.main(argv), 1)
                replay.assert_called_once()
            self.assertEqual(
                output.read_text(encoding="utf-8"), "preserve this earlier report\\n"
            )

    def test_reports_candidate_sessions_without_observed_candles(self):
        report = self.run_it()
        coverage = report["session_coverage_diagnostic"]
        self.assertEqual(coverage["candidate_sessions"], 22)
        self.assertEqual(coverage["sessions_with_observed_candles"], 2)
        self.assertEqual(coverage["sessions_without_observed_candles"], 20)
        self.assertEqual(coverage["expected_bars_per_candidate_regular_session"], 75)
        self.assertEqual(coverage["sessions_with_fewer_than_candidate_regular_session_bars"], 2)
        self.assertEqual(
            [row["observed_bars"] for row in coverage["partial_session_examples"]],
            [1, 1],
        )
        self.assertEqual(coverage["status"], "OBSERVED_SESSION_GAPS")
        self.assertFalse(coverage["calendar_completeness_verified"])
        self.assertFalse(coverage["price_history_completeness_verified"])
        self.assertEqual(coverage["missing_session_examples"][0]["date"], "2026-01-01")

    def test_unverified_calendar_cannot_suppress_candidate_session_gaps(self):
        # Keep both development and out-of-sample candles: the backtest
        # intentionally fails closed when either partition is empty.
        data = copy.deepcopy(self.dataset)
        calendar = copy.deepcopy(self.calendar)
        calendar["exchanges"]["NSE"]["closed_dates"] = ["2026-01-06"]
        calendar["exchanges"]["NSE"]["special_sessions"] = [
            {"date": "2026-01-07", "description": "Special session",
             "start_time": "14:20", "end_time": "15:30"}
        ]
        report = self.run_it(dataset=data, calendar_doc=calendar)
        coverage = report["session_coverage_diagnostic"]
        self.assertEqual(coverage["candidate_sessions"], 22)
        self.assertEqual(coverage["sessions_with_observed_candles"], 2)
        self.assertEqual(coverage["sessions_without_observed_candles"], 20)
        self.assertIn("2026-01-06", [
            row["date"] for row in coverage["missing_session_examples"]
        ])
        self.assertIn("2026-01-07", [
            row["date"] for row in coverage["missing_session_examples"]
        ])
        self.assertFalse(coverage["calendar_entries_used_to_suppress_missing_sessions"])
        self.assertFalse(report["session_calendar"]["calendar_entries_used_to_suppress_sessions"])

    def test_replays_real_orb_trades_across_development_and_holdout(self):
        data = copy.deepcopy(self.dataset)
        data["candles"] = []
        for day in ("2026-01-05", "2026-01-20"):
            bars = [
                ("09:15:00", 100, 101, 99, 100),
                ("09:20:00", 100, 101, 99, 100),
                ("09:25:00", 100, 101, 99, 100),
                ("09:30:00", 100, 103, 100, 102),
                ("09:35:00", 102, 109, 102, 108),
            ]
            for clock, open_, high, low, close in bars:
                data["candles"].append({
                    "timestamp": day + "T" + clock + "+05:30",
                    "exchange": "NSE", "symbol": "AAA", "isin": "INE000A01011",
                    "open": open_, "high": high, "low": low, "close": close,
                    "volume": 1000,
                })

        report = self.run_it(dataset=data)
        development = report["development"]
        holdout = report["out_of_sample"]
        self.assertEqual(development["metrics"]["trade_count"], 1)
        self.assertEqual(holdout["metrics"]["trade_count"], 1)
        for period, expected_date in ((development, "2026-01-05"),
                                      (holdout, "2026-01-20")):
            trade = period["trades"][0]
            self.assertEqual(trade["date"], expected_date)
            self.assertEqual(trade["signal_time"], expected_date + "T09:30:00+05:30")
            self.assertEqual(trade["entry_time"], expected_date + "T09:35:00+05:30")
            self.assertEqual(trade["exit_reason"], "TARGET")
            self.assertGreater(trade["net_pnl_inr"], 0)
            self.assertEqual(trade["execution"], "HISTORICAL_SIMULATION_ONLY")

        self.assertEqual(
            report["cost_sensitivity"]["BASELINE"]["development"]["trade_count"], 1
        )
        self.assertEqual(
            report["cost_sensitivity"]["COSTS_1_5X"]["out_of_sample"]["trade_count"], 1
        )
        self.assertEqual(
            report["cost_sensitivity"]["COSTS_2X"]["development"]["trade_count"], 1
        )
        baseline_pnl = report["cost_sensitivity"]["BASELINE"]["development"]["net_pnl_inr"]
        one_half_cost_pnl = report["cost_sensitivity"]["COSTS_1_5X"]["development"]["net_pnl_inr"]
        double_cost_pnl = report["cost_sensitivity"]["COSTS_2X"]["development"]["net_pnl_inr"]
        self.assertGreater(baseline_pnl, one_half_cost_pnl)
        self.assertGreater(one_half_cost_pnl, double_cost_pnl)
        self.assertIs(report["paper"], True)
        self.assertIs(report["live_trading_enabled"], False)


if __name__ == "__main__":
    unittest.main()

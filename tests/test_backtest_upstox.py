import datetime
import importlib.util
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "backtest_upstox", ROOT / "trader-india" / "backtest_upstox.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class UpstoxBacktestRunnerTests(unittest.TestCase):
    def write_json(self, folder, name, value):
        path = pathlib.Path(folder) / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def registry_row(self, **updates):
        row = {
            "exchange": "NSE", "symbol": "AAA",
            "instrument_key": "NSE_EQ|INE002A01018",
            "instrument_key_verified": True, "tick_size": 0.05,
        }
        row.update(updates)
        return row

    def config(self, **updates):
        value = {
            "paper": True, "live_trading_enabled": False, "capital_inr": 25000,
            "risk_limits": {"max_loss_per_trade_inr": 250, "max_daily_loss_inr": 500,
                            "max_trades_per_day": 2, "max_position_value_inr": 25000},
            "trade_plan_cost_estimates": {
                "estimated_round_trip_cost_inr": 50, "slippage_per_share_inr": 0.05
            },
            "instrument_tick_sizes": {},
            "corporate_actions_adjustment": {
                "enabled": False,
                "source_price_adjustment_status": "UNKNOWN",
                "supported_price_actions": ["SPLIT", "BONUS"],
                "dividend_adjustments_enabled": False,
            },
        }
        value.update(updates)
        return value

    def test_month_chunks_cross_month_boundaries(self):
        chunks = list(runner.month_chunks(
            datetime.date(2026, 1, 30), datetime.date(2026, 3, 2)
        ))
        self.assertEqual(chunks, [
            (datetime.date(2026, 1, 30), datetime.date(2026, 1, 31)),
            (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
            (datetime.date(2026, 3, 1), datetime.date(2026, 3, 2)),
        ])

    def test_load_inputs_requires_verified_instrument_and_rupee_tick(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = self.write_json(folder, "registry.json", [
                self.registry_row(instrument_key_verified=False)
            ])
            config = self.write_json(folder, "config.json", self.config())
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "Unverified or missing instrument key"):
                runner.load_inputs(registry, config)

            registry = self.write_json(folder, "registry.json", [
                self.registry_row(tick_size=None, tick_size_native=5)
            ])
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "Missing verified rupee tick"):
                runner.load_inputs(registry, config)

    def test_load_inputs_fails_closed_on_zero_tick_and_unverified_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.write_json(folder, "config.json", self.config(
                instrument_tick_sizes={"NSE:AAA": 0.05}
            ))
            registry = self.write_json(folder, "registry.json", [
                self.registry_row(tick_size=0)
            ])
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "Tick size must be finite and positive"):
                runner.load_inputs(registry, config)

            registry = self.write_json(folder, "registry.json", [
                self.registry_row(),
                self.registry_row(symbol="BBB", instrument_key="NSE_EQ|INE003A01018",
                                  instrument_key_verified=False)
            ])
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "Unverified or missing instrument key"):
                runner.load_inputs(registry, config)

    def test_load_inputs_rejects_boolean_and_string_tick_sizes(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.write_json(folder, "config.json", self.config())
            for value in (True, "0.05"):
                with self.subTest(source="registry", value=value):
                    registry = self.write_json(folder, "registry.json", [
                        self.registry_row(tick_size=value)
                    ])
                    with self.assertRaisesRegex(
                            runner.upstox.UpstoxDataError, "tick size must be a JSON number"):
                        runner.load_inputs(registry, config)
            for value in (False, "0.05"):
                with self.subTest(source="config", value=value):
                    registry = self.write_json(folder, "registry.json", [
                        self.registry_row(tick_size=None)
                    ])
                    config_path = self.write_json(folder, "config.json", self.config(
                        instrument_tick_sizes={"NSE:AAA": value}
                    ))
                    with self.assertRaisesRegex(
                            runner.upstox.UpstoxDataError, "tick size must be a JSON number"):
                        runner.load_inputs(registry, config_path)

    def test_load_inputs_rejects_malformed_tick_size_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = self.write_json(folder, "registry.json", [self.registry_row()])
            config = self.write_json(folder, "config.json", self.config(
                instrument_tick_sizes=[]
            ))
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "must be a JSON object"):
                runner.load_inputs(registry, config)

    def test_load_inputs_rejects_unsafe_config_and_bad_key(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = self.write_json(folder, "registry.json", [self.registry_row()])
            config = self.write_json(folder, "config.json",
                                     self.config(live_trading_enabled=True))
            with self.assertRaises(runner.upstox.UpstoxDataError):
                runner.load_inputs(registry, config)
            config = self.write_json(folder, "config.json", self.config())
            registry = self.write_json(folder, "registry.json", [
                self.registry_row(instrument_key="BSE_EQ|INE002A01018")
            ])
            with self.assertRaises(runner.upstox.UpstoxDataError):
                runner.load_inputs(registry, config)

    def test_load_inputs_uses_configured_tick_and_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = [self.registry_row(symbol="AAA", tick_size=None),
                    self.registry_row(symbol="BBB", instrument_key="NSE_EQ|INE003A01018",
                                      tick_size=None)]
            registry = self.write_json(folder, "registry.json", rows)
            config = self.write_json(folder, "config.json", self.config(
                instrument_tick_sizes={"NSE:AAA": 0.05, "NSE:BBB": 0.1}
            ))
            selected, _ = runner.load_inputs(registry, config, limit=1)
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["tick_size"], 0.05)

    def test_fetch_period_chunks_and_attaches_symbol(self):
        row = {"exchange": "NSE", "symbol": "AAA",
               "instrument_key": "NSE_EQ|INE002A01018"}
        candle = {"timestamp": "2026-01-30T09:15:00+05:30",
                  "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}
        with mock.patch.object(runner.upstox, "fetch_historical_candles",
                               return_value=[dict(candle)]) as fetch, \
             mock.patch.object(runner.time, "sleep"):
            bars, errors = runner.fetch_period(
                [row], datetime.date(2026, 1, 30), datetime.date(2026, 2, 1),
                pause_seconds=0.1
            )
        self.assertEqual(len(fetch.call_args_list), 2)
        self.assertEqual(errors, [])
        self.assertEqual(bars[0]["symbol"], "AAA")

    def test_split_backtest_refuses_partial_data(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE002A01018",
                 "tick_size": 0.05}]
        with mock.patch.object(runner, "fetch_period", return_value=([], [
            {"symbol": "AAA", "error": "provider error"}
        ])):
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "refusing partial-universe"):
                runner.run_split_backtest(
                    rows, self.config(), datetime.date(2026, 1, 1),
                    datetime.date(2026, 1, 10), datetime.date(2026, 1, 5),
                    pause_seconds=0
                )

    def test_split_backtest_separates_development_and_holdout(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE002A01018",
                 "tick_size": 0.05}]
        bars = [
            {"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 10, "exchange": "NSE", "symbol": "AAA"}
        ]
        with mock.patch.object(runner, "fetch_period", return_value=(bars, [])):
            report = runner.run_split_backtest(
                rows, self.config(), datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 10), datetime.date(2026, 1, 5),
                pause_seconds=0
            )
        self.assertEqual(report["development"]["metrics"]["trade_count"], 0)
        self.assertEqual(report["out_of_sample"]["metrics"]["trade_count"], 0)
        self.assertTrue(report["paper"])
        self.assertFalse(report["live_trading_enabled"])
        self.assertEqual(report["data_quality"]["price_adjustment_status"], "UNKNOWN")
        self.assertFalse(report["data_quality"]["corporate_actions_modeled"])
        self.assertTrue(report["data_quality"]["survivorship_bias_possible"])
        self.assertFalse(report["data_quality"]["historical_universe_membership_reconstructed"])
        self.assertFalse(report["data_quality"]["special_or_shortened_sessions_modeled"])
        self.assertFalse(report["data_quality"]["exchange_holiday_calendar_verified"])
        self.assertEqual(report["data_quality"]["zero_volume_candle_policy"], "PRESERVED_UNVERIFIED_BACKTEST_REJECTS_AFFECTED_CANDIDATES")

    def test_split_backtest_filters_bars_to_verified_point_in_time_membership(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE002A01018",
                 "tick_size": 0.05}]
        doc = {
            "schema_version": 1, "universe_name": "Test universe", "exchange": "NSE",
            "coverage_from": "2025-12-31", "coverage_to": "2026-01-31",
            "coverage_verified": True,
            "coverage_source": "https://www.niftyindices.com/reports/historical-data",
            "coverage_method": "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS",
            "source_manifest": {
                "snapshots": [
                    {
                        "snapshot_date": "2025-12-31", "file": "2025-12.csv",
                        "sha256": "a" * 64,
                        "source_urls": ["https://www.niftyindices.com/reports/historical-data"],
                        "member_count": 1, "evidence_files": {"dec.zip": "b" * 64}
                    },
                    {
                        "snapshot_date": "2026-01-31", "file": "2026-01.csv",
                        "sha256": "c" * 64,
                        "source_urls": ["https://www.niftyindices.com/reports/historical-data"],
                        "member_count": 1, "evidence_files": {"jan.zip": "d" * 64}
                    }
                ],
                "changes_file": {"file": "changes.csv", "sha256": "e" * 64,
                                 "event_count": 0, "evidence_files": {}}
            },
            "change_events": [],
            "memberships": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE002A01018",
                "instrument_key": "NSE_EQ|INE002A01018", "instrument_key_verified": True,
                "effective_from": "2025-12-31", "effective_to": "2026-01-31",
                "verified": True, "source": "https://www.niftyindices.com/reports/historical-data"
            }]
        }
        bars = [
            {"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
            {"timestamp": "2026-01-06T09:15:00+05:30", "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
        ]
        with mock.patch.object(runner, "fetch_period", return_value=(bars, [])):
            report = runner.run_split_backtest(
                rows, self.config(), datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 10), datetime.date(2026, 1, 5),
                pause_seconds=0, universe_doc=doc
            )
        self.assertEqual(report["data_quality"]["universe"]["mode"],
                         "VERIFIED_POINT_IN_TIME_MEMBERSHIP")
        self.assertTrue(report["data_quality"]["survivorship_bias_possible"])
        # A structurally complete manifest is not independently verified
        # source evidence, so historical reconstitution bias remains possible.
        self.assertTrue(report["data_quality"]["universe"]["index_reconstitution_bias_possible"])
        self.assertTrue(report["data_quality"]["universe"]["price_history_survivorship_bias_possible"])
        self.assertTrue(report["data_quality"]["historical_universe_membership_reconstructed"])

    def test_split_backtest_rejects_falsey_non_object_corporate_action_config(self):
        rows = [{"exchange": "NSE", "symbol": "AAA",
                 "instrument_key": "NSE_EQ|INE002A01018", "tick_size": 0.05}]
        for value in ([], "", False, 0):
            with self.subTest(value=value):
                with mock.patch.object(runner, "fetch_period", return_value=([], [])):
                    with self.assertRaisesRegex(
                            runner.upstox.UpstoxDataError,
                            "corporate_actions_adjustment must be a JSON object"):
                        runner.run_split_backtest(
                            rows, self.config(corporate_actions_adjustment=value),
                            datetime.date(2026, 1, 1), datetime.date(2026, 1, 10),
                            datetime.date(2026, 1, 5), pause_seconds=0
                        )

    def test_corporate_action_adjustment_is_opt_in_and_reported(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "isin": "INE002A01018", "instrument_key": "NSE_EQ|INE002A01018",
                 "tick_size": 0.05}]
        bars = [{"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 110,
                 "low": 90, "close": 105, "volume": 1000, "exchange": "NSE", "symbol": "AAA", "isin": "INE002A01018"}]
        actions = {"schema_version": 1, "events": [{
            "event_id": "AAA-BONUS-1", "exchange": "NSE", "symbol": "AAA", "isin": "INE002A01018",
            "action_type": "BONUS", "ex_date": "2026-01-06", "price_factor": 0.5,
            "verified": True, "source_url": "https://www.nseindia.com/corporates/corporateActions",
            "source_document_file": "official-notice.pdf",
            "source_document_sha256": "a" * 64
        }]}
        enabled = self.config(corporate_actions_adjustment={
            "enabled": True, "source_price_adjustment_status": "UNADJUSTED_VERIFIED"
        })
        with mock.patch.object(runner, "fetch_period", return_value=(bars, [])):
            report = runner.run_split_backtest(
                rows, enabled, datetime.date(2026, 1, 1), datetime.date(2026, 1, 10),
                datetime.date(2026, 1, 5), pause_seconds=0, corporate_actions_doc=actions
            )
        self.assertEqual(report["data_quality"]["price_adjustment_status"],
                         "SPLIT_BONUS_ADJUSTED_BY_PROJECT")
        self.assertTrue(report["data_quality"]["corporate_actions_modeled"])
        self.assertEqual(report["data_quality"]["corporate_actions_adjustment"]["adjusted_candle_count"], 1)

    def test_corporate_action_adjustment_fails_closed_without_verified_source_or_file(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE002A01018",
                 "tick_size": 0.05}]
        bars = [{"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 110,
                 "low": 90, "close": 105, "volume": 1000, "exchange": "NSE", "symbol": "AAA"}]
        enabled = self.config(corporate_actions_adjustment={"enabled": True})
        with mock.patch.object(runner, "fetch_period", return_value=(bars, [])):
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "no --corporate-actions"):
                runner.run_split_backtest(
                    rows, enabled, datetime.date(2026, 1, 1), datetime.date(2026, 1, 10),
                    datetime.date(2026, 1, 5), pause_seconds=0
                )
            with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "UNADJUSTED_VERIFIED"):
                runner.run_split_backtest(
                    rows, self.config(corporate_actions_adjustment={
                        "enabled": True, "source_price_adjustment_status": "UNKNOWN"
                    }), datetime.date(2026, 1, 1), datetime.date(2026, 1, 10),
                    datetime.date(2026, 1, 5), pause_seconds=0,
                    corporate_actions_doc={"schema_version": 1, "events": []}
                )

    def test_split_backtest_does_not_overstate_calendar_verification(self):
        rows = [{"exchange": "NSE", "symbol": "AAA",
                 "instrument_key": "NSE_EQ|INE002A01018", "tick_size": 0.05}]
        bars = [
            {"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 10, "exchange": "NSE", "symbol": "AAA"}
        ]
        calendar_doc = {
            "schema_version": 1, "year": 2026,
            "exchanges": {
                "NSE": {"closed_dates": [], "special_sessions": []},
                "BSE": {"closed_dates": [], "special_sessions": []},
            },
        }
        calendar = runner.market_calendar.validate_calendar(calendar_doc)
        with mock.patch.object(runner, "fetch_period", return_value=(bars, [])):
            report = runner.run_split_backtest(
                rows, self.config(), datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 10), datetime.date(2026, 1, 5),
                pause_seconds=0, session_calendar=calendar
            )
        self.assertFalse(report["data_quality"]["exchange_holiday_calendar_verified"])
        self.assertTrue(report["data_quality"]["calendar_schema_validated"])
        self.assertFalse(report["data_quality"]["calendar_source_authority_verified"])
        self.assertFalse(report["data_quality"]["calendar_completeness_verified"])
        self.assertEqual(report["data_quality"]["session_calendar_policy"],
                         "PROVIDED_CALENDAR_EXCLUSIONS_SOURCE_UNVERIFIED")

    def test_calendar_must_cover_full_backtest_year(self):
        calendar_doc = {
            "schema_version": 1, "year": 2025,
            "exchanges": {
                "NSE": {"closed_dates": [], "special_sessions": []},
                "BSE": {"closed_dates": [], "special_sessions": []},
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            registry = self.write_json(folder, "registry.json", [self.registry_row()])
            config = self.write_json(folder, "config.json", self.config())
            calendar = self.write_json(folder, "calendar.json", calendar_doc)
            with self.assertRaisesRegex(runner.market_calendar.MarketCalendarError,
                                        "does not cover 2026-01-05"):
                loaded = runner.market_calendar.validate_calendar(
                    json.loads(pathlib.Path(calendar).read_text(encoding="utf-8")))
                runner.market_calendar.exclusion_reason(
                    loaded, "NSE", datetime.date(2026, 1, 5))

    def test_cost_sensitivity_replays_same_bars_with_higher_costs(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "tick_size": 0.05}]
        bars = [
            {"timestamp": "2026-01-05T09:15:00+05:30", "open": 100, "high": 101,
             "low": 99, "close": 100, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
            {"timestamp": "2026-01-05T09:20:00+05:30", "open": 100, "high": 102,
             "low": 99, "close": 101, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
            {"timestamp": "2026-01-05T09:25:00+05:30", "open": 101, "high": 102,
             "low": 100, "close": 101.5, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
            {"timestamp": "2026-01-05T09:30:00+05:30", "open": 102, "high": 104,
             "low": 101, "close": 103, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
            {"timestamp": "2026-01-05T09:35:00+05:30", "open": 103, "high": 112,
             "low": 102, "close": 111, "volume": 10, "exchange": "NSE", "symbol": "AAA"},
        ]
        base = {"capital_inr": 25000, "max_loss_per_trade_inr": 250,
                "max_daily_loss_inr": 500, "max_trades_per_day": 2,
                "max_position_value_inr": 25000,
                "estimated_round_trip_cost_inr": 50,
                "slippage_per_share_inr": 0.05, "interval_minutes": 5}
        original_bars = json.dumps(bars, sort_keys=True)
        original_base = dict(base)
        result = runner.cost_sensitivity(bars, rows, base)
        self.assertEqual([item["scenario"] for item in result],
                         ["BASELINE", "COSTS_1_5X", "COSTS_2X"])
        self.assertEqual([item["cost_multiplier"] for item in result], [1.0, 1.5, 2.0])
        self.assertEqual([item["metrics"]["trade_count"] for item in result], [1, 1, 1])
        # The baseline sensitivity replay must exactly match the ordinary engine
        # on the same bars and assumptions; stress runs may change sizing/net P&L,
        # but must not mutate the source data or caller-owned assumptions.
        direct = runner.backtest.run_backtest(
            bars, tick_size={"NSE:AAA": 0.05}, **base
        )
        self.assertEqual(result[0]["metrics"], direct["metrics"])
        self.assertEqual(result[0]["trades"], direct["trades"])
        self.assertEqual(json.dumps(bars, sort_keys=True), original_bars)
        self.assertEqual(base, original_base)
        for scenario in result[1:]:
            self.assertEqual(scenario["trades"][0]["signal_time"],
                             result[0]["trades"][0]["signal_time"])
            self.assertEqual(scenario["trades"][0]["entry_time"],
                             result[0]["trades"][0]["entry_time"])
            self.assertEqual(scenario["trades"][0]["exit_time"],
                             result[0]["trades"][0]["exit_time"])
        self.assertGreater(result[0]["trades"][0]["net_pnl_inr"],
                           result[2]["trades"][0]["net_pnl_inr"])
        self.assertGreater(result[0]["trades"][0]["quantity"],
                           result[2]["trades"][0]["quantity"])

    def test_cost_sensitivity_rejects_invalid_multiplier(self):
        with self.assertRaisesRegex(runner.upstox.UpstoxDataError, "at least 1"):
            runner.cost_sensitivity([], [], {}, [("INVALID", 0.5)])

    def test_validation_summary_flags_weak_or_small_holdout(self):
        development = {"metrics": {"trade_count": 45, "win_rate_pct": 52.0, "profit_factor": 1.2, "expectancy_inr": 12.0, "average_r": 0.2, "max_drawdown_inr": 300.0, "max_consecutive_losses": 4}}
        holdout = {"metrics": {"trade_count": 12, "win_rate_pct": 40.0, "profit_factor": 0.8, "expectancy_inr": -8.0, "average_r": -0.1, "max_drawdown_inr": 450.0, "max_consecutive_losses": 6, "net_pnl_inr": -96.0}}
        result = runner.validation_summary(development, holdout)
        self.assertEqual(result["out_of_sample_trade_count"], 12)
        self.assertEqual(result["comparisons"]["win_rate_pct"]["out_of_sample_minus_development"], -12.0)
        self.assertEqual(result["flags"], ["SMALL_OUT_OF_SAMPLE_SAMPLE", "OUT_OF_SAMPLE_NET_LOSS", "OUT_OF_SAMPLE_PROFIT_FACTOR_BELOW_1", "OUT_OF_SAMPLE_NEGATIVE_EXPECTANCY"])

    def test_validation_summary_marks_empty_holdout_inconclusive(self):
        result = runner.validation_summary({"metrics": {"trade_count": 10}}, {"metrics": {"trade_count": 0, "net_pnl_inr": 0}})
        self.assertIn("NO_OUT_OF_SAMPLE_TRADES", result["flags"])
        self.assertIn("inconclusive", result["interpretation"])

    def test_split_date_must_leave_holdout_period(self):
        with self.assertRaises(runner.upstox.UpstoxDataError):
            runner.run_split_backtest(
                [], self.config(), datetime.date(2026, 1, 1),
                datetime.date(2026, 1, 5), datetime.date(2026, 1, 5),
                pause_seconds=0
            )


if __name__ == "__main__":
    unittest.main()

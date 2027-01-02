import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("backtest_orb", ROOT / "trader-india" / "backtest_orb.py")
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)


def candle(time, open_, high, low, close, symbol="AAA"):
    return {"timestamp": "2026-12-28T%s+05:30" % time, "exchange": "NSE",
            "symbol": symbol, "open": open_, "high": high, "low": low,
            "close": close, "volume": 1000}


def session(exit_bar):
    exit_bar = dict(exit_bar)
    exit_bar["timestamp"] = exit_bar["timestamp"].replace("T09:35:00", "T09:40:00")
    return [
        candle("09:15:00", 100, 101, 99, 100),
        candle("09:20:00", 100, 102, 99, 101),
        candle("09:25:00", 101, 102, 100, 101.5),
        candle("09:30:00", 102, 104, 101, 103),
        candle("09:35:00", 103, 104, 102, 103.5),
        exit_bar,
    ]


class OrbBacktestTests(unittest.TestCase):
    def run_bt(self, bars, **overrides):
        args = {"capital_inr": 25000, "max_loss_per_trade_inr": 250,
                "tick_size": 0.05, "risk_reward": 1.0,
                "estimated_round_trip_cost_inr": 5,
                "slippage_per_share_inr": 0.05}
        args.update(overrides)
        return bt.run_backtest(bars, **args)

    def test_backtest_requires_vwap_confirmation(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            # This bar's high lifts cumulative VWAP while its close stays
            # inside the opening range.
            candle("09:30:00", 102, 130, 100, 102),
            candle("09:35:00", 102, 104, 101, 103),
        ]
        import datetime
        start = datetime.datetime(2026, 12, 28, 9, 40)
        for i in range(70):
            stamp = start + datetime.timedelta(minutes=5 * i)
            bars.append({
                "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                "exchange": "NSE", "symbol": "AAA",
                "open": 103, "high": 104, "low": 102, "close": 103,
                "volume": 1000,
            })
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertIn("NO_VWAP_CONFIRMATION", [item["reason"] for item in result["skipped"]])

    def test_later_breakout_can_confirm_after_initial_vwap_failure(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:30:00", 102, 130, 100, 102),
            candle("09:35:00", 102, 104, 101, 103),
            candle("09:40:00", 103, 106, 102, 105),
            candle("09:45:00", 104, 110, 103, 109.5),
        ]
        result = self.run_bt(bars)
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["signal_time"], "2026-12-28T09:40:00+05:30")
        self.assertLess(result["trades"][0]["signal_vwap"], 105)

    def test_trigger_records_session_vwap_confirmation(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)))
        trade = result["trades"][0]
        self.assertGreater(trade["signal_vwap"], 0)
        self.assertEqual(result["signal_confirmation"], "CLOSE_ABOVE_OPENING_RANGE_AND_SESSION_VWAP")
        self.assertGreater(trade["entry"], 0)

    def test_target_exit_and_net_metrics(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)))
        trade = result["trades"][0]
        self.assertEqual(trade["exit_reason"], "TARGET")
        self.assertEqual(trade["exit"], 107)
        self.assertGreater(trade["net_pnl_inr"], 0)
        self.assertEqual(result["metrics"]["trade_count"], 1)
        self.assertEqual(result["metrics"]["wins"], 1)

    def test_entry_uses_next_candle_open_not_breakout_close(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:30:00", 102, 104, 101, 103),
            candle("09:35:00", 105, 106, 104, 105.5),
            candle("09:40:00", 105.5, 112, 105, 111),
        ]
        result = self.run_bt(bars)
        trade = result["trades"][0]
        self.assertEqual(trade["signal_time"], "2026-12-28T09:30:00+05:30")
        self.assertEqual(trade["entry_time"], "2026-12-28T09:35:00+05:30")
        self.assertEqual(trade["entry"], 105)
        self.assertEqual(trade["exit_reason"], "TARGET")

    def test_entry_candle_is_checked_for_stop_and_target(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:30:00", 102, 104, 101, 103),
            candle("09:35:00", 103, 108, 98, 104),
        ]
        result = self.run_bt(bars)
        trade = result["trades"][0]
        self.assertEqual(trade["exit_time"], "2026-12-28T09:35:00+05:30")
        self.assertEqual(trade["exit_reason"], "STOP")
        self.assertTrue(trade["same_candle_stop_target_ambiguous"])

    def test_stop_exit(self):
        result = self.run_bt(session(candle("09:35:00", 103, 104, 98, 99)))
        self.assertEqual(result["trades"][0]["exit_reason"], "STOP")
        self.assertLess(result["trades"][0]["net_pnl_inr"], 0)

    def test_stop_gap_uses_adverse_candle_open_not_stop_price(self):
        result = self.run_bt(session(candle("09:35:00", 95, 100, 94, 96)))
        trade = result["trades"][0]
        self.assertEqual(trade["exit_reason"], "STOP_GAP")
        self.assertEqual(trade["stop_loss"], 99.0)
        self.assertEqual(trade["exit"], 95.0)
        self.assertLess(trade["exit"], trade["stop_loss"])

    def test_stop_gap_reports_realized_risk_budget_breach(self):
        result = self.run_bt(
            session(candle("09:35:00", 95, 100, 94, 96)),
            max_loss_per_trade_inr=250,
        )
        trade = result["trades"][0]
        self.assertEqual(trade["exit_reason"], "STOP_GAP")
        self.assertTrue(trade["risk_budget_exceeded"])
        self.assertGreater(trade["risk_budget_excess_inr"], 0)

    def test_same_candle_stop_and_target_uses_conservative_stop(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 98, 104)))
        trade = result["trades"][0]
        self.assertEqual(trade["exit_reason"], "STOP")
        self.assertTrue(trade["same_candle_stop_target_ambiguous"])

    def test_target_gap_uses_favourable_candle_open(self):
        result = self.run_bt(session(candle("09:35:00", 110, 112, 109, 111)))
        trade = result["trades"][0]
        self.assertEqual(trade["exit_reason"], "TARGET_GAP")
        self.assertEqual(trade["exit"], 110.0)

    def test_simultaneous_signals_use_deterministic_symbol_tiebreak(self):
        def candidate(symbol):
            return [
                candle("09:15:00", 100, 101, 99, 100, symbol),
                candle("09:20:00", 100, 102, 99, 101, symbol),
                candle("09:25:00", 101, 102, 100, 101.5, symbol),
                candle("09:30:00", 102, 104, 101, 103, symbol),
                candle("09:35:00", 103, 104, 102, 103.5, symbol),
                candle("09:40:00", 103, 108, 102, 107, symbol),
            ]

        aaa, zzz = candidate("AAA"), candidate("ZZZ")
        first = self.run_bt(aaa + zzz, max_trades_per_day=2)
        reversed_input = self.run_bt(zzz + aaa, max_trades_per_day=2)
        self.assertEqual([trade["symbol"] for trade in first["trades"]], ["AAA"])
        self.assertEqual([trade["symbol"] for trade in reversed_input["trades"]], ["AAA"])
        self.assertIn(
            "PORTFOLIO_POSITION_ALREADY_OPEN",
            [item["reason"] for item in first["skipped"]],
        )

    def test_missing_candle_before_breakout_invalidates_trade(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:35:00", 103, 108, 102, 107),
            candle("09:40:00", 107, 108, 106, 107),
        ]
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "INCOMPLETE_INTRADAY_DATA")

    def test_missing_candle_during_holding_period_invalidates_trade(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:30:00", 102, 104, 101, 103),
            candle("09:40:00", 103, 104, 98, 99),
        ]
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "INCOMPLETE_INTRADAY_DATA")

    def test_missing_candle_in_no_signal_session_is_not_silently_ignored(self):
        import datetime
        start = datetime.datetime(2026, 12, 28, 9, 15)
        bars = []
        for i in range(75):
            stamp = start + datetime.timedelta(minutes=5 * i)
            if stamp.strftime("%H:%M:%S") == "09:40:00":
                continue
            bars.append({
                "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                "exchange": "NSE", "symbol": "AAA",
                "open": 100, "high": 102, "low": 99, "close": 101,
                "volume": 1000,
            })
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "INCOMPLETE_INTRADAY_DATA")
        self.assertEqual(
            result["skipped"][0]["detail"],
            "CANNOT_CONFIRM_NO_SIGNAL_WITH_INCOMPLETE_SESSION",
        )

    def test_session_close_requires_final_regular_session_candle(self):
        bars = [
            candle("09:15:00", 100, 101, 99, 100),
            candle("09:20:00", 100, 102, 99, 101),
            candle("09:25:00", 101, 102, 100, 101.5),
            candle("09:30:00", 102, 104, 101, 103),
            candle("09:35:00", 103, 104, 102, 103.5),
        ]
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "INCOMPLETE_INTRADAY_DATA")

    def test_zero_volume_opening_range_candle_rejects_candidate(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["volume"] = 0
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "ZERO_VOLUME_CANDLE_UNVERIFIED")
        self.assertEqual(result["skipped"][0]["detail"], "OPENING_RANGE")
        self.assertEqual(result["data_quality"]["zero_volume_candle_count"], 1)

    def test_zero_volume_breakout_candle_cannot_trigger_trade(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[3]["volume"] = 0
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "ZERO_VOLUME_CANDLE_UNVERIFIED")
        self.assertEqual(result["skipped"][0]["detail"], "PRE_SIGNAL_OR_SIGNAL")

    def test_zero_volume_entry_or_holding_candle_rejects_candidate(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[4]["volume"] = 0
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "ZERO_VOLUME_CANDLE_UNVERIFIED")
        self.assertEqual(result["skipped"][0]["detail"], "ENTRY_OR_HOLDING_PERIOD")

    def test_market_holiday_bars_are_excluded_from_performance(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        calendar = {"year": 2026, "exchanges": {
            "NSE": {"closed_dates": {"2026-12-28"}, "special_sessions": {}},
            "BSE": {"closed_dates": set(), "special_sessions": {}},
        }}
        result = self.run_bt(bars, session_calendar=calendar)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["metrics"]["trade_count"], 0)
        self.assertEqual(result["skipped"][0]["reason"], "MARKET_HOLIDAY")

    def test_special_session_bars_are_excluded_until_session_model_is_supported(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        calendar = {"year": 2026, "exchanges": {
            "NSE": {"closed_dates": set(), "special_sessions": {
                "2026-12-28": {"date": "2026-12-28", "description": "Special session",
                               "start_time": "14:20", "end_time": "15:30"}}},
            "BSE": {"closed_dates": set(), "special_sessions": {}},
        }}
        result = self.run_bt(bars, session_calendar=calendar)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "SPECIAL_SESSION_EXCLUDED")

    def test_weekend_bars_are_excluded_without_calendar(self):
        bars = [dict(row, timestamp=row["timestamp"].replace("2026-12-28", "2026-12-27"))
                for row in session(candle("09:35:00", 103, 108, 102, 107))]
        result = self.run_bt(bars)
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "NON_TRADING_WEEKEND")

    def test_rejects_non_string_timestamp_instead_of_coercing_it(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["timestamp"] = 20261228091500
        with self.assertRaisesRegex(bt.BacktestError, "ISO timestamp string"):
            self.run_bt(bars)

    def test_rejects_non_string_exchange_or_symbol_instead_of_coercing_it(self):
        for field in ("exchange", "symbol"):
            with self.subTest(field=field):
                bars = session(candle("09:35:00", 103, 108, 102, 107))
                bars[0][field] = 123
                with self.assertRaisesRegex(bt.BacktestError, "string NSE/BSE exchange and symbol"):
                    self.run_bt(bars)

    def test_duplicate_candle_timestamps_are_rejected(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars.append(dict(bars[-1]))
        with self.assertRaisesRegex(bt.BacktestError, "Duplicate candle timestamp"):
            self.run_bt(bars)

    def test_off_grid_candle_timestamps_are_rejected(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[1]["timestamp"] = "2026-12-28T09:21:00+05:30"
        with self.assertRaisesRegex(bt.BacktestError, "not aligned"):
            self.run_bt(bars)

    def test_incomplete_opening_range_is_skipped(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 102, 107))[:2])
        self.assertEqual(result["trades"], [])
        self.assertEqual(result["skipped"][0]["reason"], "INCOMPLETE_OPENING_RANGE")

    def test_position_value_cap(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)),
                             max_position_value_inr=500)
        self.assertLessEqual(result["trades"][0]["quantity"] * result["trades"][0]["entry"], 500)

    def test_result_includes_symbol_and_day_breakdowns(self):
        result = self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)))
        self.assertIn("AAA", result["breakdowns"]["by_symbol"])
        self.assertIn("2026-12-28", result["breakdowns"]["by_day"])
        self.assertEqual(result["breakdowns"]["by_symbol"]["AAA"]["trade_count"], 1)
        self.assertEqual(result["breakdowns"]["by_day"]["2026-12-28"]["trade_count"], 1)
        self.assertEqual(result["breakdowns"]["by_symbol"]["AAA"]["net_pnl_inr"],
                         result["metrics"]["net_pnl_inr"])

    def test_daily_trade_limit_resets_on_next_trading_day(self):
        day_two = [
            {"timestamp": "2026-12-29T%s+05:30" % t, "exchange": "NSE",
             "symbol": "AAA", "open": o, "high": h, "low": l, "close": c, "volume": 1000}
            for t, o, h, l, c in [
                ("09:15:00", 100, 101, 99, 100),
                ("09:20:00", 100, 102, 99, 101),
                ("09:25:00", 101, 102, 100, 101.5),
                ("09:30:00", 102, 104, 101, 103),
                ("09:35:00", 103, 104, 102, 103.5),
                ("09:40:00", 103, 108, 102, 107),
            ]
        ]
        result = self.run_bt(
            session(candle("09:35:00", 103, 108, 102, 107)) + day_two,
            max_trades_per_day=1,
        )
        self.assertEqual(len(result["trades"]), 2)
        self.assertEqual([trade["date"] for trade in result["trades"]],
                         ["2026-12-28", "2026-12-29"])
        self.assertEqual(result["metrics"]["trade_count"], 2)

    def test_daily_loss_cap_blocks_later_symbol_after_realized_loss(self):
        first = [
            candle("09:15:00", 100, 101, 99, 100, "AAA"),
            candle("09:20:00", 100, 102, 99, 101, "AAA"),
            candle("09:25:00", 101, 102, 100, 101.5, "AAA"),
            candle("09:30:00", 102, 104, 101, 103, "AAA"),
            candle("09:35:00", 103, 104, 98, 99, "AAA"),
        ]
        later = [
            candle("09:15:00", 100, 101, 99, 100, "BBB"),
            candle("09:20:00", 100, 102, 99, 101, "BBB"),
            candle("09:25:00", 101, 102, 100, 101.5, "BBB"),
            candle("09:30:00", 101.5, 102, 101, 101.5, "BBB"),
            candle("09:35:00", 101, 102, 100, 101, "BBB"),
            candle("09:40:00", 102, 104, 101, 103, "BBB"),
            candle("09:45:00", 103, 104, 98, 99, "BBB"),
        ]
        result = self.run_bt(
            first + later, max_trades_per_day=2, max_daily_loss_inr=250
        )
        self.assertEqual([trade["symbol"] for trade in result["trades"]], ["AAA"])
        self.assertLess(result["trades"][0]["net_pnl_inr"], -1)
        self.assertIn(
            "DAILY_LOSS_LIMIT_RISK_RESERVE",
            [item["reason"] for item in result["skipped"]],
        )

    def test_daily_loss_cap_reserves_next_trade_planned_risk(self):
        first = [
            candle("09:15:00", 100, 101, 99, 100, "AAA"),
            candle("09:20:00", 100, 102, 99, 101, "AAA"),
            candle("09:25:00", 101, 102, 100, 101.5, "AAA"),
            candle("09:30:00", 102, 104, 101, 103, "AAA"),
            candle("09:35:00", 103, 104, 98, 99, "AAA"),
        ]
        later = [
            candle("09:15:00", 100, 101, 99, 100, "BBB"),
            candle("09:20:00", 100, 102, 99, 101, "BBB"),
            candle("09:25:00", 101, 102, 100, 101.5, "BBB"),
            candle("09:30:00", 101.5, 102, 101, 101.5, "BBB"),
            candle("09:35:00", 101, 102, 100, 101, "BBB"),
            candle("09:40:00", 102, 104, 101, 103, "BBB"),
            candle("09:45:00", 103, 104, 98, 99, "BBB"),
        ]
        result = self.run_bt(
            first + later, max_trades_per_day=2, max_daily_loss_inr=300
        )
        self.assertEqual([trade["symbol"] for trade in result["trades"]], ["AAA"])
        reserve = next(
            item for item in result["skipped"]
            if item["reason"] == "DAILY_LOSS_LIMIT_RISK_RESERVE"
        )
        self.assertGreater(reserve["planned_risk_inr"], 0)
        self.assertLess(reserve["realized_daily_pnl_inr"], 0)
        self.assertTrue(result["risk_controls"]["next_trade_planned_risk_reserved"])
        self.assertFalse(result["risk_controls"]["daily_loss_cap_is_guaranteed"])


    def test_rejects_boolean_or_string_numeric_risk_parameters(self):
        for field, value in (("capital_inr", True), ("max_loss_per_trade_inr", "250"),
                             ("tick_size", False), ("risk_reward", "2")):
            with self.subTest(field=field, value=value):
                args = {"capital_inr": 25000, "max_loss_per_trade_inr": 250,
                        "tick_size": 0.05, "risk_reward": 1.0}
                args[field] = value
                with self.assertRaises(bt.BacktestError):
                    bt.run_backtest([], **args)

    def test_rejects_non_integer_or_boolean_backtest_limits(self):
        for field, value in (("max_trades_per_day", True),
                             ("max_trades_per_day", 2.0),
                             ("opening_range_minutes", True),
                             ("interval_minutes", 5.0),
                             ("interval_minutes", False)):
            with self.subTest(field=field, value=value):
                with self.assertRaises(bt.BacktestError):
                    self.run_bt([], **{field: value})

    def test_rejects_interval_that_does_not_tile_regular_session(self):
        with self.assertRaisesRegex(bt.BacktestError, "Opening range and interval"):
            self.run_bt([], opening_range_minutes=14, interval_minutes=7)

    def test_rejects_boolean_or_string_cost_assumptions(self):
        for field, value in (("estimated_round_trip_cost_inr", True),
                             ("estimated_round_trip_cost_inr", "5"),
                             ("slippage_per_share_inr", False),
                             ("slippage_per_share_inr", "0.05")):
            with self.subTest(field=field, value=value):
                with self.assertRaises(bt.BacktestError):
                    self.run_bt([], **{field: value})

    def test_empty_backtest_has_empty_breakdowns(self):
        result = self.run_bt([])
        self.assertEqual(result["breakdowns"], {"by_symbol": {}, "by_day": {}})

    def test_portfolio_exposure_cap_limits_simulated_position_size(self):
        result = self.run_bt(
            session(candle("09:35:00", 103, 108, 102, 107)),
            max_portfolio_exposure_inr=500,
        )
        trade = result["trades"][0]
        self.assertLessEqual(trade["quantity"] * trade["entry"], 500)

    def test_invalid_fractional_trade_limit_is_rejected(self):
        with self.assertRaisesRegex(bt.BacktestError, "positive integer"):
            self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)),
                        max_trades_per_day=1.5)

    def test_invalid_tick_size_rejected(self):
        with self.assertRaises(bt.BacktestError):
            self.run_bt(session(candle("09:35:00", 103, 108, 102, 107)), tick_size=0)

    def test_tick_size_mapping_rejects_non_string_or_blank_keys(self):
        for key in (123, "", "   "):
            with self.subTest(key=key):
                with self.assertRaisesRegex(bt.BacktestError, "mapping keys must be non-empty strings"):
                    self.run_bt([], tick_size={key: 0.05})

    def test_tick_size_mapping_rejects_case_normalization_collisions(self):
        with self.assertRaisesRegex(bt.BacktestError, "duplicate normalized keys"):
            self.run_bt([], tick_size={"NSE:AAA": 0.05, "nse:aaa": 0.1})

    def test_rejects_missing_volume_instead_of_treating_it_as_zero(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        del bars[0]["volume"]
        with self.assertRaisesRegex(bt.BacktestError, "Candles require numeric OHLC and volume"):
            self.run_bt(bars)

    def test_rejects_fractional_volume_without_truncating(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["volume"] = 1000.5
        with self.assertRaisesRegex(bt.BacktestError, "non-negative integer"):
            self.run_bt(bars)

    def test_rejects_boolean_volume(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["volume"] = True
        with self.assertRaisesRegex(bt.BacktestError, "non-negative integer"):
            self.run_bt(bars)

    def test_rejects_numeric_string_volume(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["volume"] = "1000"
        with self.assertRaisesRegex(bt.BacktestError, "non-negative integer"):
            self.run_bt(bars)

    def test_rejects_boolean_ohlc_values(self):
        for field in ("open", "high", "low", "close"):
            with self.subTest(field=field):
                bars = session(candle("09:35:00", 103, 108, 102, 107))
                bars[0][field] = True
                with self.assertRaisesRegex(bt.BacktestError, "JSON numbers"):
                    self.run_bt(bars)

    def test_rejects_numeric_string_ohlc_without_coercion(self):
        for field in ("open", "high", "low", "close"):
            with self.subTest(field=field):
                bars = session(candle("09:35:00", 103, 108, 102, 107))
                bars[0][field] = str(bars[0][field])
                with self.assertRaisesRegex(bt.BacktestError, "JSON numbers"):
                    self.run_bt(bars)

    def test_rejects_ohlc_integer_that_overflows_float_conversion(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["open"] = 10 ** 10000
        with self.assertRaisesRegex(bt.BacktestError, "finite JSON numbers"):
            self.run_bt(bars)

    def test_daily_trade_limit_applies_across_symbols(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars += [dict(row, symbol="BBB") for row in session(candle("09:35:00", 103, 108, 102, 107))]
        result = self.run_bt(bars, max_trades_per_day=1)
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["skipped"][0]["reason"], "PORTFOLIO_POSITION_ALREADY_OPEN")


    def test_daily_trade_limit_uses_earliest_signal_not_symbol_order(self):
        early = [
            candle("09:15:00", 100, 101, 99, 100, "ZZZ"),
            candle("09:20:00", 100, 102, 99, 101, "ZZZ"),
            candle("09:25:00", 101, 102, 100, 101.5, "ZZZ"),
            candle("09:30:00", 102, 104, 101, 103, "ZZZ"),
            candle("09:35:00", 103, 104, 102, 103.5, "ZZZ"),
            candle("09:40:00", 103, 108, 102, 107, "ZZZ"),
        ]
        late = [
            candle("09:15:00", 100, 101, 99, 100, "AAA"),
            candle("09:20:00", 100, 102, 99, 101, "AAA"),
            candle("09:25:00", 101, 102, 100, 101.5, "AAA"),
            candle("09:30:00", 101.5, 102, 101, 101.5, "AAA"),
            candle("09:35:00", 102, 103, 101, 102, "AAA"),
            candle("09:40:00", 102, 104, 101, 103, "AAA"),
            candle("09:45:00", 103, 104, 102, 103.5, "AAA"),
            candle("09:50:00", 103, 108, 102, 107, "AAA"),
        ]
        result = self.run_bt(late + early, max_trades_per_day=1)
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["symbol"], "ZZZ")

    def test_overlapping_portfolio_trade_is_skipped(self):
        first = [
            candle("09:15:00", 100, 101, 99, 100, "AAA"),
            candle("09:20:00", 100, 102, 99, 101, "AAA"),
            candle("09:25:00", 101, 102, 100, 101.5, "AAA"),
            candle("09:30:00", 102, 104, 101, 103, "AAA"),
            candle("09:35:00", 103, 104, 102, 103, "AAA"),
            candle("09:40:00", 103, 108, 102, 107, "AAA"),
        ]
        second = [
            candle("09:15:00", 100, 101, 99, 100, "BBB"),
            candle("09:20:00", 100, 102, 99, 101, "BBB"),
            candle("09:25:00", 101, 102, 100, 101.5, "BBB"),
            candle("09:35:00", 102, 104, 101, 103, "BBB"),
            candle("09:40:00", 103, 108, 102, 107, "BBB"),
        ]
        result = self.run_bt(first + second, max_trades_per_day=2)
        self.assertEqual([t["symbol"] for t in result["trades"]], ["AAA"])
        self.assertIn("PORTFOLIO_POSITION_ALREADY_OPEN", [s["reason"] for s in result["skipped"]])

    def test_rejects_timestamp_with_invalid_timezone_offset(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        bars[0]["timestamp"] = "2026-12-28T09:15:00+99:99"
        with self.assertRaisesRegex(bt.BacktestError, "ISO timestamp"):
            self.run_bt(bars)

    def test_rejects_conflicting_isins_within_symbol_session(self):
        bars = session(candle("09:35:00", 103, 108, 102, 107))
        for bar in bars:
            bar["isin"] = "INE000A01001"
        bars[-1]["isin"] = "INE000B01001"
        with self.assertRaisesRegex(bt.BacktestError, "Conflicting ISIN identities"):
            self.run_bt(bars)

    def test_rejects_non_string_or_blank_isin_identity(self):
        for invalid in (12345, True, "", "   "):
            with self.subTest(isin=invalid):
                bars = session(candle("09:35:00", 103, 108, 102, 107))
                bars[0]["isin"] = invalid
                with self.assertRaisesRegex(bt.BacktestError, "ISIN must be a non-empty string"):
                    self.run_bt(bars)


if __name__ == "__main__":
    unittest.main()

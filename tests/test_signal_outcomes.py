import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "evaluate_signal_outcomes", ROOT / "trader-india" / "evaluate_signal_outcomes.py"
)
outcomes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(outcomes)


def bar(time, high, low, close, symbol="AAA", isin="INE00AAA0101"):
    return {"timestamp": "2026-12-28T%s+05:30" % time, "exchange": "NSE",
            "symbol": symbol, "isin": isin, "open": close, "high": high, "low": low,
            "close": close, "volume": 100}


def complete_session_rows(last_time="15:25:00", omit=None):
    """Create contiguous five-minute bars after the 09:30 signal candle."""
    rows = []
    current = outcomes.datetime.datetime.fromisoformat("2026-12-28T09:35:00+05:30")
    final = outcomes.datetime.datetime.fromisoformat("2026-12-28T" + last_time + "+05:30")
    omitted = set(omit or ())
    while current <= final:
        label = current.strftime("%H:%M:%S")
        if label not in omitted:
            rows.append(bar(label, 106, 102, 105))
        current += outcomes.datetime.timedelta(minutes=5)
    return rows


def signal(status="TRIGGERED", symbol="AAA"):
    return {"dedupe_key": "key-" + symbol, "exchange": "NSE", "symbol": symbol,
            "isin": "INE00AAA0101" if symbol == "AAA" else "INE00BBB0101",
            "signal_status": status, "candle_timestamp": "2026-12-28T09:30:00+05:30",
            "opening_range_low": 98,
            "trigger": {"time": "2026-12-28T09:30:00+05:30", "close": 103}}


class SignalOutcomeTests(unittest.TestCase):
    def test_target_is_evaluated_on_subsequent_candle(self):
        result = outcomes.evaluate_signal(signal(), [bar("09:35:00", 110, 102, 108)],
                                          {"NSE:INE00AAA0101": 0.05}, risk_reward=1)
        self.assertEqual(result["outcome_status"], "EVALUATED")
        self.assertEqual(result["exit_reason"], "TARGET")
        self.assertEqual(result["entry"], 103)
        self.assertEqual(result["exit"], 108)

    def test_stop_first_when_same_candle_hits_both_levels(self):
        result = outcomes.evaluate_signal(signal(), [bar("09:35:00", 110, 97, 104)],
                                          {"NSE:INE00AAA0101": 0.05}, risk_reward=1)
        self.assertEqual(result["exit_reason"], "STOP")
        self.assertTrue(result["same_candle_stop_target_ambiguous"])

    def test_only_candles_strictly_after_signal_are_used(self):
        result = outcomes.evaluate_signal(signal(), [bar("09:30:00", 120, 90, 100)],
                                          {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["outcome_status"], "NO_POST_SIGNAL_CANDLES")

    def test_no_breakout_is_not_simulated_as_trade(self):
        result = outcomes.evaluate_signal(signal("NO_BREAKOUT"), [],
                                          {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["outcome_status"], "NOT_TRIGGERED")

    def test_missing_tick_size_fails_closed(self):
        result = outcomes.evaluate_signal(signal(), [bar("09:35:00", 110, 97, 104)], {})
        self.assertEqual(result["outcome_status"], "CONFIG_REQUIRED")

    def test_other_symbol_and_other_day_candles_are_ignored(self):
        rows = [bar("09:35:00", 110, 97, 104, "BBB"),
                {"timestamp": "2026-12-29T09:35:00+05:30", "exchange": "NSE",
                 "symbol": "AAA", "open": 103, "high": 110, "low": 97,
                 "close": 104, "volume": 100}]
        result = outcomes.evaluate_signal(signal(), rows, {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["outcome_status"], "NO_POST_SIGNAL_CANDLES")


    def test_excursions_stop_at_exit_candle_and_ignore_later_prices(self):
        rows = [
            bar("09:35:00", 105, 102, 104),
            bar("09:40:00", 100, 97, 99),  # stop is reached here
            bar("09:45:00", 150, 80, 120),  # must not affect open-trade excursions
        ]
        result = outcomes.evaluate_signal(signal(), rows, {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["exit_reason"], "STOP")
        self.assertEqual(result["max_favourable_excursion_per_share"], 2)
        self.assertEqual(result["max_adverse_excursion_per_share"], 6)


    def test_performance_summary_aggregates_evaluated_outcomes_only(self):
        rows = [signal(), signal("NO_BREAKOUT", "BBB")]
        result = outcomes.evaluate_journal(
            rows, [bar("09:35:00", 110, 102, 108)],
            {"NSE:INE00AAA0101": 0.05}, risk_reward=1,
        )
        self.assertEqual(result["performance"]["evaluated_trades"], 1)
        self.assertEqual(result["performance"]["wins"], 1)
        self.assertEqual(result["performance"]["win_rate_pct"], 100.0)
        self.assertEqual(result["performance"]["target_exits"], 1)
        self.assertEqual(result["performance"]["total_realised_r"], 1.0)

    def test_session_close_is_rejected_when_dataset_ends_before_final_bar(self):
        rows = complete_session_rows(last_time="15:20:00")
        result = outcomes.evaluate_signal(signal(), rows, {"NSE:INE00AAA0101": 0.05},
                                          interval_minutes=5)
        self.assertEqual(result["outcome_status"], "INCOMPLETE_SESSION_DATA")
        self.assertEqual(result["expected_final_candle_timestamp"],
                         "2026-12-28T15:25:00+05:30")

    def test_session_close_is_rejected_when_an_intraday_candle_is_missing(self):
        rows = [bar("09:35:00", 105, 102, 104),
                bar("09:45:00", 106, 102, 105),
                bar("15:25:00", 106, 102, 105)]
        result = outcomes.evaluate_signal(signal(), rows, { "NSE:INE00AAA0101": 0.05 },
                                          interval_minutes=5)
        self.assertEqual(result["outcome_status"], "INCOMPLETE_SESSION_DATA")
        self.assertEqual(result["reason"], "MISSING_OR_MISALIGNED_INTRADAY_CANDLE")
        self.assertEqual(result["expected_candle_timestamp"],
                         "2026-12-28T09:40:00+05:30")
        self.assertEqual(result["actual_candle_timestamp"],
                         "2026-12-28T09:45:00+05:30")

    def test_stop_outcome_is_rejected_when_a_prior_candle_is_missing(self):
        rows = [bar("09:35:00", 105, 102, 104),
                bar("09:40:00", 105, 102, 104),
                bar("09:50:00", 105, 97, 99),
                bar("15:25:00", 106, 102, 105)]
        result = outcomes.evaluate_signal(signal(), rows, { "NSE:INE00AAA0101": 0.05 },
                                          interval_minutes=5)
        self.assertEqual(result["outcome_status"], "INCOMPLETE_SESSION_DATA")
        self.assertEqual(result["reason"], "MISSING_OR_MISALIGNED_INTRADAY_CANDLE")

    def test_session_close_is_allowed_when_final_bar_is_present(self):
        rows = complete_session_rows()
        result = outcomes.evaluate_signal(signal(), rows, {"NSE:INE00AAA0101": 0.05},
                                          interval_minutes=5)
        self.assertEqual(result["outcome_status"], "EVALUATED")
        self.assertEqual(result["exit_reason"], "SESSION_CLOSE")

    def test_journal_evaluation_enforces_dataset_interval_coverage(self):
        rows = [bar("09:35:00", 105, 102, 104),
                bar("15:20:00", 106, 102, 105)]
        result = outcomes.evaluate_journal(
            [signal()], rows, {"NSE:INE00AAA0101": 0.05}, interval_minutes=5
        )
        self.assertEqual(result["summary"]["INCOMPLETE_SESSION_DATA"], 1)
        self.assertEqual(result["performance"]["evaluated_trades"], 0)

    def test_dataset_loader_rejects_duplicate_symbol_timestamps(self):
        import json
        import tempfile
        duplicate = bar("09:35:00", 105, 102, 104)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "candles.json"
            path.write_text(json.dumps({"interval_minutes": 5,
                                        "candles": [duplicate, duplicate]}),
                            encoding="utf-8")
            with self.assertRaisesRegex(outcomes.OutcomeError,
                                        "Duplicate candle timestamp"):
                outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_non_string_timestamps(self):
        import json
        import tempfile
        for timestamp in (123, None, True):
            row = dict(bar("09:35:00", 105, 102, 104), timestamp=timestamp)
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps([row]), encoding="utf-8")
                with self.subTest(timestamp=timestamp):
                    with self.assertRaisesRegex(outcomes.OutcomeError, "timestamp string"):
                        outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_boolean_or_string_ohlc(self):
        import json
        import tempfile
        for field, value in (("open", True), ("high", "105"), ("close", None)):
            row = bar("09:35:00", 105, 102, 104)
            row[field] = value
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps([row]), encoding="utf-8")
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(outcomes.OutcomeError, "numeric OHLCV"):
                        outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_fractional_or_boolean_volume(self):
        import json
        import tempfile
        for volume in (1.5, True, "100"):
            row = bar("09:35:00", 105, 102, 104)
            row["volume"] = volume
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps([row]), encoding="utf-8")
                with self.subTest(volume=volume):
                    with self.assertRaises(outcomes.OutcomeError):
                        outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_non_string_listing_identity(self):
        import json
        import tempfile
        row = dict(bar("09:35:00", 105, 102, 104), symbol=123)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "candles.json"
            path.write_text(json.dumps([row]), encoding="utf-8")
            with self.assertRaisesRegex(outcomes.OutcomeError, "string exchange and symbol fields"):
                outcomes.load_candle_dataset(path)

    def test_dataset_loader_preserves_interval_metadata(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "candles.json"
            path.write_text(json.dumps({"interval_minutes": 5, "candles": []}),
                            encoding="utf-8")
            rows, interval = outcomes.load_candle_dataset(path)
        self.assertEqual(rows, [])
        self.assertEqual(interval, 5)

    def test_journal_summary_includes_non_triggered_observations(self):
        result = outcomes.evaluate_journal([signal(), signal("NO_BREAKOUT", "BBB")],
                                           [bar("09:35:00", 110, 97, 104)],
                                           {"NSE:INE00AAA0101": 0.05}, risk_reward=1)
        self.assertEqual(result["summary"]["EVALUATED"], 1)
        self.assertEqual(result["summary"]["NOT_TRIGGERED"], 1)


    def test_symbol_only_tick_size_is_not_accepted(self):
        result = outcomes.evaluate_signal(signal(), [bar("09:35:00", 110, 102, 108)],
                                          {"AAA": 0.05})
        self.assertEqual(result["outcome_status"], "CONFIG_REQUIRED")
        self.assertEqual(result["reason"], "MISSING_VERIFIED_TICK_SIZE")

    def test_wrong_isin_candles_are_not_used_even_when_symbol_matches(self):
        rows = [bar("09:35:00", 110, 97, 104, isin="INE00ZZZ0101")]
        result = outcomes.evaluate_signal(signal(), rows, {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["outcome_status"], "NO_POST_SIGNAL_CANDLES")

    def test_same_isin_with_wrong_symbol_candles_are_not_used(self):
        rows = [bar("09:35:00", 110, 97, 104, symbol="RENAMED",
                    isin="INE00AAA0101")]
        result = outcomes.evaluate_signal(
            signal(), rows, {"NSE:INE00AAA0101": 0.05}
        )
        self.assertEqual(result["outcome_status"], "NO_POST_SIGNAL_CANDLES")

    def test_triggered_signal_without_isin_fails_closed(self):
        item = signal()
        item.pop("isin")
        result = outcomes.evaluate_signal(item, [bar("09:35:00", 110, 102, 108)],
                                          {"NSE:INE00AAA0101": 0.05})
        self.assertEqual(result["outcome_status"], "CONFIG_REQUIRED")
        self.assertEqual(result["reason"], "MISSING_OR_INVALID_STABLE_ISIN")

    def test_dataset_loader_rejects_missing_isin(self):
        import json
        import tempfile
        row = bar("09:35:00", 105, 102, 104)
        row.pop("isin")
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "candles.json"
            path.write_text(json.dumps([row]), encoding="utf-8")
            with self.assertRaisesRegex(outcomes.OutcomeError, "valid Indian ISIN"):
                outcomes.load_candle_dataset(path)


    def test_number_rejects_integer_too_large_for_float_conversion(self):
        with self.assertRaisesRegex(outcomes.OutcomeError, "finite JSON number"):
            outcomes._number(10 ** 10000, "Oversized number")

    def test_dataset_loader_rejects_oversized_ohlc_and_volume(self):
        import json
        import tempfile
        # Keep the JSON integer below Python's decimal-digit parsing limit while
        # still far beyond the range representable as a finite float.
        cases = (("open", 10 ** 4000), ("volume", 10 ** 4000))
        for field, value in cases:
            row = bar("09:35:00", 105, 102, 104)
            row[field] = value
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps([row]), encoding="utf-8")
                with self.subTest(field=field):
                    with self.assertRaisesRegex(outcomes.OutcomeError, "oversized OHLCV"):
                        outcomes.load_candle_dataset(path)


    def test_atomic_report_write_creates_complete_json_without_existing_destination(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory) / "reports" / "outcomes.json"
            target.parent.mkdir()
            outcomes._write_json_atomic(target, {"new": [1, 2, 3]})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")),
                             {"new": [1, 2, 3]})
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_atomic_report_write_refuses_existing_destination(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory) / "outcomes.json"
            target.write_text("previous report\\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                outcomes._write_json_atomic(target, {"new": [1, 2, 3]})
            self.assertEqual(target.read_text(encoding="utf-8"), "previous report\\n")
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_atomic_report_serialization_failure_preserves_existing_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            target = pathlib.Path(directory) / "outcomes.json"
            target.write_text("previous report\\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                outcomes._write_json_atomic(target, {"invalid": float("nan")})
            self.assertEqual(target.read_text(encoding="utf-8"), "previous report\\n")
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_cli_refuses_to_overwrite_an_input_file(self):
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            journal = pathlib.Path(directory) / "journal.jsonl"
            candles = pathlib.Path(directory) / "candles.json"
            config = pathlib.Path(directory) / "config.json"
            journal.write_text('{"preserve": true}\\n', encoding="utf-8")
            candles.write_text("[]\\n", encoding="utf-8")
            config.write_text('{"paper": true, "live_trading_enabled": false}\\n',
                              encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = outcomes.main([
                    "--journal", str(journal), "--candles", str(candles),
                    "--config", str(config), "--out", str(journal),
                ])
            self.assertEqual(code, 1)
            self.assertIn("must not overwrite an input file", stderr.getvalue())
            self.assertEqual(journal.read_text(encoding="utf-8"), '{"preserve": true}\\n')


    def test_dataset_loader_rejects_candles_outside_regular_session(self):
        import json
        import tempfile
        for stamp in ("09:14:00", "15:30:00", "15:35:00"):
            row = bar(stamp, 105, 102, 104)
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps({"interval_minutes": 5, "candles": [row]}),
                                encoding="utf-8")
                with self.subTest(timestamp=stamp):
                    with self.assertRaisesRegex(outcomes.OutcomeError, "regular-session interval grid"):
                        outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_off_grid_or_seconds_timestamps(self):
        import json
        import tempfile
        for stamp in ("09:16:00", "09:35:30"):
            row = bar(stamp, 105, 102, 104)
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "candles.json"
                path.write_text(json.dumps({"interval_minutes": 5, "candles": [row]}),
                                encoding="utf-8")
                with self.subTest(timestamp=stamp):
                    with self.assertRaisesRegex(outcomes.OutcomeError, "regular-session interval grid"):
                        outcomes.load_candle_dataset(path)

    def test_dataset_loader_rejects_interval_that_does_not_divide_session(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "candles.json"
            path.write_text(json.dumps({"interval_minutes": 7, "candles": []}),
                            encoding="utf-8")
            with self.assertRaisesRegex(outcomes.OutcomeError, "divisor of the 375-minute"):
                outcomes.load_candle_dataset(path)

    def test_signal_timestamp_must_match_dataset_interval_grid(self):
        item = signal()
        item["candle_timestamp"] = "2026-12-28T09:32:00+05:30"
        result = outcomes.evaluate_signal(
            item, [bar("09:35:00", 110, 102, 108)],
            {"NSE:INE00AAA0101": 0.05}, interval_minutes=5
        )
        self.assertEqual(result["outcome_status"], "INVALID_SIGNAL_TIMESTAMP")
        self.assertEqual(result["reason"], "SIGNAL_CANDLE_OUTSIDE_SESSION_INTERVAL_GRID")


    def test_tick_rounding_rejects_numeric_overflow(self):
        for rounder in (outcomes._floor_tick, outcomes._ceil_tick):
            with self.subTest(rounder=rounder.__name__):
                with self.assertRaisesRegex(outcomes.OutcomeError, "configured tick size"):
                    rounder(1e308, 1e-308)

    def test_positive_number_error_message_is_unambiguous(self):
        with self.assertRaisesRegex(outcomes.OutcomeError, "finite and positive"):
            outcomes._number(0, "Tick size", positive=True)


if __name__ == "__main__":
    unittest.main()

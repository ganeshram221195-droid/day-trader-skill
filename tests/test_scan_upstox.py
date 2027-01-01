import importlib.util
import pathlib
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "scan_upstox", ROOT / "trader-india" / "scan_upstox.py"
)
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class UpstoxScannerTests(unittest.TestCase):
    def test_registry_keeps_exchange_specific_keys(self):
        rows = [
            {"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True, "tick_size": 0.01},
            {"exchange": "BSE", "symbol": "500001", "isin": "INE123A01016", "instrument_key": "BSE_EQ|INE123A01016", "instrument_key_verified": True},
        ]
        loaded = scanner.load_registry_from_rows(rows, ("NSE", "BSE"))
        self.assertEqual(len(loaded), 2)
        self.assertIsNone(loaded[0]["tick_size"])

    def test_registry_rejects_non_string_exchange_and_symbol(self):
        cases = (
            {"exchange": None, "symbol": "AAA"},
            {"exchange": 1, "symbol": "AAA"},
            {"exchange": "NSE", "symbol": 123},
            {"exchange": "NSE", "symbol": "BAD SYMBOL"},
        )
        for identity in cases:
            row = dict(identity, instrument_key="NSE_EQ|INE123A01016",
                       instrument_key_verified=True)
            with self.subTest(identity=identity):
                with self.assertRaises(scanner.upstox.UpstoxDataError):
                    scanner.load_registry_from_rows([row], ("NSE", "BSE"))

    def test_registry_ignores_malformed_fields_on_unselected_exchange(self):
        rows = [
            {"exchange": "BSE", "symbol": None},
            {"exchange": "NSE", "symbol": "AAA",
             "instrument_key": "NSE_EQ|INE123A01016",
             "instrument_key_verified": True},
        ]
        loaded = scanner.load_registry_from_rows(rows, ("NSE",))
        self.assertEqual([row["symbol"] for row in loaded], ["AAA"])

    def test_registry_tick_size_requires_explicit_verification(self):
        rows = [{
            "exchange": "NSE", "symbol": "AAA",
            "isin": "INE123A01016",
            "instrument_key": "NSE_EQ|INE123A01016",
            "instrument_key_verified": True, "tick_size": 0.05,
        }]
        loaded = scanner.load_registry_from_rows(rows, ("NSE",))
        self.assertIsNone(loaded[0]["tick_size"])

        rows[0]["tick_size_verified"] = True
        loaded = scanner.load_registry_from_rows(rows, ("NSE",))
        self.assertEqual(loaded[0]["tick_size"], 0.05)

    def test_rejects_mismatched_exchange_key(self):
        rows = [{"exchange": "BSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True}]
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.load_registry_from_rows(rows, ("BSE",))


    def test_rejects_unverified_key_even_when_format_looks_valid(self):
        rows = [{"exchange": "NSE", "symbol": "AAA",
                 "instrument_key": "NSE_EQ|INE123A01016",
                 "instrument_key_verified": False}]
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.load_registry_from_rows(rows, ("NSE",))

    def test_rejects_selected_exchange_row_missing_key(self):
        rows = [{"exchange": "NSE", "symbol": "AAA", "instrument_key_verified": False}]
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.load_registry_from_rows(rows, ("NSE",))

    def test_orb_requires_five_minute_bars(self):
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.run_scan([], interval=1, strategy="orb")

    def test_run_scan_rejects_malformed_daily_risk_gate_before_fetching(self):
        cases = (
            [],
            {"allowed": 1, "reasons": []},
            {"allowed": True, "reasons": ["unexpected blocker"]},
            {"allowed": False, "reasons": []},
            {"allowed": False, "reasons": [""]},
            {"allowed": False, "reasons": [None]},
        )
        for gate in cases:
            with self.subTest(gate=gate):
                with self.assertRaises(scanner.upstox.UpstoxDataError):
                    scanner.run_scan([], daily_risk_gate=gate)

    def test_orb_scan_rejects_invalid_clock_before_fetching(self):
        import datetime
        invalid_clocks = (0, "", [], datetime.datetime(2026, 12, 28, 10, 0))
        row = {
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016",
        }
        for now in invalid_clocks:
            with self.subTest(now=now):
                with patch.object(scanner.upstox, "fetch_intraday_candles") as fetch:
                    with self.assertRaisesRegex(
                            scanner.upstox.UpstoxDataError,
                            "ORB scan current time must be a timezone-aware datetime"):
                        scanner.run_scan([row], strategy="orb", now=now)
                fetch.assert_not_called()

    def test_run_scan_rejects_malformed_top_level_arguments(self):
        cases = (
            (None, 5, "data", None),
            ([], True, "data", None),
            ([], 4, "data", None),
            ([], 5, "unknown", None),
            ([], 5, "data", 0),
            ([], 5, "data", -1),
            ([], 5, "data", True),
        )
        for rows, interval, strategy, limit in cases:
            with self.subTest(rows=rows, interval=interval, strategy=strategy, limit=limit):
                with self.assertRaises(scanner.upstox.UpstoxDataError):
                    scanner.run_scan(rows, interval=interval, strategy=strategy, limit=limit)

    def test_run_scan_excludes_configured_exchange_holidays(self):
        import datetime
        row = {
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "isin": "INE123A01016",
        }
        holiday_bar = {
            "timestamp": "2026-12-28T09:35:00+05:30",
            "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000,
        }
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=[holiday_bar]):
            report = scanner.run_scan(
                [row], interval=5, strategy="data",
                holidays={"NSE": ["2026-12-28"]},
            )
        self.assertEqual(report["results"][0]["bar_count"], 0)
        self.assertEqual(report["results"][0]["status"], "NO_REGULAR_SESSION_BARS")

    def test_run_scan_applies_holidays_only_to_matching_exchange(self):
        rows = [
            {"exchange": "NSE", "symbol": "AAA", "name": "Alpha",
             "instrument_key": "NSE_EQ|INE123A01016", "isin": "INE123A01016"},
            {"exchange": "BSE", "symbol": "500001", "name": "Beta",
             "instrument_key": "BSE_EQ|INE123A01016", "isin": "INE123A01016"},
        ]
        bar = {
            "timestamp": "2026-12-28T09:35:00+05:30",
            "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000,
        }
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=[bar]):
            report = scanner.run_scan(
                rows, interval=5, strategy="data",
                holidays={"NSE": [], "BSE": ["2026-12-28"]},
            )
        self.assertEqual(report["results"][0]["bar_count"], 1)
        self.assertEqual(report["results"][1]["bar_count"], 0)

    def test_run_scan_rejects_malformed_holiday_configuration(self):
        row = {
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "isin": "INE123A01016",
        }
        with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "holiday configuration"):
            scanner.run_scan([row], holidays={"NSE": "2026-12-28"})

    def test_run_scan_reports_malformed_registry_rows_without_aborting(self):
        report = scanner.run_scan([None, {"exchange": "NSE"}])
        self.assertEqual(report["results"], [])
        self.assertEqual(len(report["errors"]), 2)
        self.assertEqual(report["errors"][0]["row"], 0)
        self.assertEqual(report["errors"][1]["exchange"], "NSE")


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
            "instrument_tick_sizes": {"NSE:INE123A01016": 0.05},
        }
        result = scanner.create_plan_for_signal(
            signal, {"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016"}, settings
        )
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(result["execution"], "MANUAL_ONLY")
        self.assertEqual(result["isin"], "INE123A01016")
        self.assertLessEqual(result["max_planned_loss_inr"], 125)

    def test_trade_plan_rejects_signal_identity_mismatch(self):
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 125,
            "max_position_value_inr": None, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.1,
            "instrument_tick_sizes": {"NSE:INE123A01016": 0.05},
        }
        row = {"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016"}
        for mismatch in ({"exchange": "BSE"}, {"symbol": "BBB"}):
            signal = {
                "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
                "opening_range_low": 99.0, "trigger": {"close": 103.5},
            }
            signal.update(mismatch)
            with self.subTest(mismatch=mismatch):
                with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "does not match"):
                    scanner.create_plan_for_signal(signal, row, settings)

    def test_symbol_keyed_tick_size_does_not_apply_without_stable_isin(self):
        signal = {
            "status": "TRIGGERED", "opening_range_low": 99.0,
            "trigger": {"close": 103.5}
        }
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 125,
            "max_position_value_inr": None, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.1,
            "instrument_tick_sizes": {"NSE:AAA": 0.05},
        }
        with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "stable ISIN"):
            scanner.create_plan_for_signal(
                signal, {"exchange": "NSE", "symbol": "AAA"}, settings
            )

    def test_registry_rejects_isin_mismatch_with_verified_key(self):
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "isin": "INE999Z01000",
            "instrument_key": "NSE_EQ|INE123A01016",
            "instrument_key_verified": True,
        }]
        with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "ISIN must match"):
            scanner.load_registry_from_rows(rows, ("NSE",))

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
        result = scanner.create_plan_for_signal(signal, {"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016"}, settings)
        self.assertEqual(result["status"], "CONFIG_REQUIRED")

    def test_daily_risk_gate_blocks_ready_orb_plan(self):
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True, "tick_size": 0.05, "tick_size_verified": True,
        }]
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5},
        }
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.05,
            "instrument_tick_sizes": {},
        }
        blocked_gate = {"allowed": False, "reasons": ["Maximum trades per day reached"]}
        current_bar = {"timestamp": "2026-12-28T09:35:00+05:30"}
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=[current_bar]), \
             patch.object(scanner.orb, "evaluate_orb", return_value=signal):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb",
                now=__import__("datetime").datetime.fromisoformat("2026-12-28T09:40:00+05:30"),
                plan_settings=settings, daily_risk_gate=blocked_gate,
            )
        self.assertEqual(report["results"][0]["trade_plan"]["status"], "RISK_LIMIT_BLOCKED")
        self.assertIn("Maximum trades per day reached",
                      report["results"][0]["trade_plan"]["reason"])

    def test_daily_risk_gate_does_not_block_when_allowed(self):
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "tick_size": 0.05, "tick_size_verified": True,
        }]
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5},
        }
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.05,
            "instrument_tick_sizes": {},
        }
        current_bar = {"timestamp": "2026-12-28T09:35:00+05:30"}
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=[current_bar]), \
             patch.object(scanner.orb, "evaluate_orb", return_value=signal):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb",
                now=__import__("datetime").datetime.fromisoformat("2026-12-28T09:40:00+05:30"),
                plan_settings=settings, daily_risk_gate={"allowed": True, "reasons": []},
            )
        self.assertEqual(report["results"][0]["trade_plan"]["status"], "PLAN_READY")



    def test_historical_scan_never_creates_actionable_trade_plan(self):
        import datetime
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
            "tick_size": 0.05, "tick_size_verified": True,
        }]
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5},
        }
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.05,
            "instrument_tick_sizes": {"NSE:INE123A01016": 0.05},
        }
        with patch.object(scanner.upstox, "fetch_historical_candles", return_value=[]), \
             patch.object(scanner.orb, "evaluate_orb", return_value=signal):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb",
                from_date="2026-12-28", to_date="2026-12-28",
                now=datetime.datetime(2026, 12, 28, 10, 0,
                                      tzinfo=datetime.timezone(
                                          datetime.timedelta(hours=5, minutes=30))),
                plan_settings=settings,
            )
        self.assertEqual(report["results"][0]["trade_plan"]["status"],
                         "REVALIDATION_REQUIRED")
        self.assertIn("Historical scans are research-only",
                      report["results"][0]["trade_plan"]["reason"])

    def test_closed_session_never_creates_actionable_trade_plan(self):
        import datetime
        ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
            "tick_size": 0.05, "tick_size_verified": True,
        }]
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T15:25:00+05:30", "close": 103.5},
        }
        bars = [{"timestamp": "2026-12-28T15:25:00+05:30"}]
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.05,
            "instrument_tick_sizes": {"NSE:INE123A01016": 0.05},
        }
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=bars), \
             patch.object(scanner.orb, "evaluate_orb", return_value=signal):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb",
                now=datetime.datetime(2026, 12, 28, 15, 35, tzinfo=ist),
                plan_settings=settings,
            )
        self.assertEqual(report["results"][0]["trade_plan"]["status"],
                         "REVALIDATION_REQUIRED")
        self.assertIn("regular market session is closed",
                      report["results"][0]["trade_plan"]["reason"])

    def test_old_breakout_does_not_create_a_fresh_trade_plan(self):
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "instrument_key_verified": True,
            "tick_size": 0.05, "tick_size_verified": True,
        }]
        signal = {
            "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
            "opening_range_low": 99.0,
            "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5},
        }
        bars = [
            {"timestamp": "2026-12-28T09:35:00+05:30"},
            {"timestamp": "2026-12-28T09:40:00+05:30"},
        ]
        now = __import__("datetime").datetime.fromisoformat("2026-12-28T09:45:00+05:30")
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=bars), \
             patch.object(scanner.orb, "evaluate_orb", return_value=signal):
            report = scanner.run_scan(rows, interval=5, strategy="orb", now=now,
                                      plan_settings={"capital_inr": 25000})
        plan = report["results"][0]["trade_plan"]
        self.assertEqual(plan["status"], "REVALIDATION_REQUIRED")
        self.assertIn("latest completed candle", plan["reason"])

    def test_run_scan_preserves_registry_symbol_in_vwap_signal_and_plan(self):
        import datetime
        ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        def candle(minute, high, low, close):
            return {
                "timestamp": datetime.datetime(2026, 12, 28, 9, minute, tzinfo=ist).isoformat(),
                "exchange": "NSE", "instrument_key": "NSE_EQ|INE123A01016",
                "open": low, "high": high, "low": low, "close": close, "volume": 1000,
            }
        bars = [candle(15, 101, 99, 100), candle(20, 102, 99, 101),
                candle(25, 103, 100, 102), candle(30, 104, 101, 103.5)]
        rows = [{
            "exchange": "NSE", "symbol": "AAA", "name": "Alpha",
            "instrument_key": "NSE_EQ|INE123A01016", "tick_size": 0.05, "tick_size_verified": True,
        }]
        settings = {
            "capital_inr": 25000, "max_loss_per_trade_inr": 250,
            "max_position_value_inr": 25000, "risk_reward": 2.0,
            "estimated_round_trip_cost_inr": 5.0, "slippage_per_share_inr": 0.05,
            "instrument_tick_sizes": {},
        }
        with patch.object(scanner.upstox, "fetch_intraday_candles", return_value=bars):
            report = scanner.run_scan(
                rows, interval=5, strategy="orb",
                now=datetime.datetime(2026, 12, 28, 9, 35, tzinfo=ist),
                plan_settings=settings, daily_risk_gate={"allowed": True, "reasons": []},
            )
        self.assertEqual(report["errors"], [])
        signal = report["results"][0]["signal_check"]
        self.assertEqual(signal["status"], "TRIGGERED")
        self.assertEqual(signal["symbol"], "AAA")
        self.assertEqual(report["results"][0]["trade_plan"]["symbol"], "AAA")

    def test_optional_journal_records_complete_orb_scan(self):
        report = {
            "strategy": "orb", "paper": True, "live_trading_enabled": False,
            "interval_minutes": 5, "errors": [],
            "results": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "status": "TRIGGERED",
                "latest_bar": {"timestamp": "2026-12-28T09:35:00+05:30"},
                "signal_check": {"status": "TRIGGERED",
                    "opening_range_high": 102, "opening_range_low": 98,
                    "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103}},
            }],
        }
        import tempfile
        import pathlib
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "signals.jsonl"
            result = scanner.journal_scan_report(report, path)
            self.assertEqual(result["new_records"], 1)
            self.assertTrue(path.exists())

    def test_optional_journal_rejects_partial_scan(self):
        report = {"strategy": "orb", "errors": [{"symbol": "AAA"}]}
        with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "partial-universe"):
            scanner.journal_scan_report(report, "unused.jsonl")

    def test_optional_journal_rejects_non_orb_scan(self):
        with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "only be used"):
            scanner.journal_scan_report({"strategy": "data", "errors": []}, "unused.jsonl")

    def test_optional_journal_rejects_non_object_report(self):
        for report in (None, [], "invalid"):
            with self.subTest(report=report):
                with self.assertRaisesRegex(scanner.upstox.UpstoxDataError, "JSON object"):
                    scanner.journal_scan_report(report, "unused.jsonl")

    def test_cli_wires_successful_orb_scan_to_signal_journal(self):
        import contextlib
        import io
        import json
        import tempfile
        report = {
            "strategy": "orb", "paper": True, "live_trading_enabled": False,
            "interval_minutes": 5, "errors": [],
            "results": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "status": "TRIGGERED",
                "latest_bar": {"timestamp": "2026-12-28T09:35:00+05:30"},
                "signal_check": {
                    "status": "TRIGGERED", "opening_range_high": 102,
                    "opening_range_low": 98,
                    "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103},
                },
            }],
        }
        with tempfile.TemporaryDirectory() as folder:
            journal_path = str(pathlib.Path(folder) / "signals.jsonl")
            stdout = io.StringIO()
            with patch.object(scanner.market, "selected_exchanges", return_value=("NSE",)), \
                 patch.object(scanner, "load_registry", return_value=[{"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "instrument_key": "NSE_EQ|INE123A01016"}]), \
                 patch.object(scanner, "load_config", return_value={"risk_limits": {}}), \
                 patch.object(scanner.paper_ledger, "load_ledger", return_value={"trades": []}), \
                 patch.object(scanner.paper_ledger, "check_daily_limits", return_value={"allowed": True, "reasons": []}), \
                 patch.object(scanner, "run_scan", return_value=report), \
                 contextlib.redirect_stdout(stdout):
                status = scanner.main([
                    "--registry", "unused.json", "--config", "unused.json",
                    "--exchange", "NSE", "--strategy", "orb",
                    "--journal", journal_path,
                ])
            self.assertEqual(status, 0)
            records = [json.loads(line) for line in pathlib.Path(journal_path).read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["symbol"], "AAA")
            self.assertEqual(json.loads(stdout.getvalue())["signal_journal"]["new_records"], 1)

    def test_cli_refuses_to_journal_partial_scan(self):
        import contextlib
        import io
        import tempfile
        report = {
            "strategy": "orb", "paper": True, "live_trading_enabled": False,
            "interval_minutes": 5, "errors": [{"symbol": "BBB", "error": "provider timeout"}],
            "results": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "status": "TRIGGERED",
                "latest_bar": {"timestamp": "2026-12-28T09:35:00+05:30"},
                "signal_check": {"status": "TRIGGERED", "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103}},
            }],
        }
        with tempfile.TemporaryDirectory() as folder:
            journal_path = str(pathlib.Path(folder) / "signals.jsonl")
            stderr = io.StringIO()
            with patch.object(scanner.market, "selected_exchanges", return_value=("NSE",)), \
                 patch.object(scanner, "load_registry", return_value=[{"exchange": "NSE", "symbol": "AAA", "isin": "INE123A01016", "instrument_key": "NSE_EQ|INE123A01016"}]), \
                 patch.object(scanner, "load_config", return_value={"risk_limits": {}}), \
                 patch.object(scanner.paper_ledger, "load_ledger", return_value={"trades": []}), \
                 patch.object(scanner.paper_ledger, "check_daily_limits", return_value={"allowed": True, "reasons": []}), \
                 patch.object(scanner, "run_scan", return_value=report), \
                 contextlib.redirect_stderr(stderr):
                status = scanner.main([
                    "--registry", "unused.json", "--config", "unused.json",
                    "--exchange", "NSE", "--strategy", "orb",
                    "--journal", journal_path,
                ])
            self.assertEqual(status, 1)
            self.assertIn("partial-universe", stderr.getvalue())
            self.assertFalse(pathlib.Path(journal_path).exists())

    def test_cli_refuses_to_journal_limited_universe_scan(self):
        import contextlib
        import io
        from unittest.mock import patch
        stderr = io.StringIO()
        with patch.object(scanner, "run_scan") as run_scan, contextlib.redirect_stderr(stderr):
            status = scanner.main([
                "--strategy", "orb", "--journal", "signals.jsonl", "--limit", "2"
            ])
        self.assertEqual(status, 1)
        self.assertIn("complete-universe scan", stderr.getvalue())
        run_scan.assert_not_called()

    def test_plan_settings_reject_malformed_nested_config(self):
        for config in (
            {"risk_limits": []},
            {"trade_plan_cost_estimates": []},
            {"instrument_tick_sizes": []},
        ):
            with self.subTest(config=config):
                with self.assertRaises(scanner.upstox.UpstoxDataError):
                    scanner.build_plan_settings(config)

    def test_plan_settings_reject_invalid_tick_size_mapping(self):
        cases = (
            {"NSE:AAA": 0.05},
            {"NSE:INE123A01016": 0},
            {"NSE:INE123A01016": True},
            {"NSE:INE123A01016": float("nan")},
            {"NSE:INE123A01016": float("inf")},
            {"NSE:INE123A01016": 10 ** 10000},
            {"OTHER:INE123A01016": 0.05},
        )
        for mapping in cases:
            with self.subTest(mapping=mapping):
                with self.assertRaises(scanner.upstox.UpstoxDataError):
                    scanner.build_plan_settings({"instrument_tick_sizes": mapping})

    def test_plan_settings_accept_empty_tick_registry(self):
        self.assertEqual(
            scanner.build_plan_settings({"instrument_tick_sizes": {}})["instrument_tick_sizes"], {}
        )

    def test_config_rejects_live_trading_flag(self):
        import json
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
            json.dump({"paper": False, "live_trading_enabled": True}, handle)
            handle.flush()
            with self.assertRaises(scanner.upstox.UpstoxDataError):
                scanner.load_config(handle.name)

    def test_cli_refuses_existing_scan_report_before_scanning(self):
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "scan.json"
            output.write_text("previous scan\\n", encoding="utf-8")
            stderr = io.StringIO()
            with patch.object(scanner, "load_registry") as load_registry, contextlib.redirect_stderr(stderr):
                status = scanner.main(["--registry", "registry.json", "--config", "config.json",
                                       "--out", str(output)])
            self.assertEqual(status, 1)
            self.assertIn("refusing to overwrite scan report", stderr.getvalue())
            load_registry.assert_not_called()
            self.assertEqual(output.read_text(encoding="utf-8"), "previous scan\\n")

    def test_cli_rejects_scan_output_aliasing_registry(self):
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            registry = pathlib.Path(directory) / "registry.json"
            registry.write_text("[]", encoding="utf-8")
            stderr = io.StringIO()
            with patch.object(scanner, "load_registry") as load_registry, contextlib.redirect_stderr(stderr):
                status = scanner.main(["--registry", str(registry), "--config", "config.json",
                                       "--out", str(registry)])
            self.assertEqual(status, 1)
            self.assertIn("differ from registry, config", stderr.getvalue())
            load_registry.assert_not_called()
            self.assertEqual(registry.read_text(encoding="utf-8"), "[]")

    def test_cli_rejects_deferred_telegram_options(self):
        import contextlib
        import io
        for option in ("--telegram-alerts", "--notification-state"):
            with self.subTest(option=option):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as raised:
                        scanner.main([option])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("unrecognized arguments", stderr.getvalue())

if __name__ == "__main__":
    unittest.main()

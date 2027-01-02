import contextlib
import concurrent.futures
import importlib.util
import io
import multiprocessing
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("paper_ledger", ROOT / "trader-india" / "paper_ledger.py")
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


def _multiprocess_open_worker(path, plan, risk, start_event, result_queue):
    start_event.wait(10)
    try:
        ledger.record_open_trade(path, plan, 100, risk, "2026-12-28")
        result_queue.put("opened")
    except ledger.PaperLedgerError:
        result_queue.put("blocked")


class PaperLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(pathlib.Path(self.temp.name) / "paper.json")
        self.config = pathlib.Path(self.temp.name) / "config.json"
        self.plan_path = pathlib.Path(self.temp.name) / "plan.json"
        self.risk = {"max_trades_per_day": 2, "max_daily_loss_inr": 500, "max_loss_per_trade_inr": 250, "max_portfolio_exposure_inr": 25000}
        self.plan = {
            "status": "PLAN_READY", "execution": "MANUAL_ONLY",
            "exchange": "NSE", "symbol": "TEST", "strategy": "ORB",
            "quantity": 10, "entry": 100, "stop_loss": 95, "target": 110,
            "max_planned_loss_inr": 250,
        }
        self.config.write_text(json.dumps({"risk_limits": self.risk}), encoding="utf-8")
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_rejects_invalid_trade_dates_for_snapshot_and_open(self):
        for invalid_day in ("28-12-2026", "2026-02-30", ""):
            with self.subTest(day=invalid_day):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.daily_snapshot({"trades": []}, invalid_day)
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(self.path, self.plan, 100, self.risk, invalid_day)

    def test_none_date_uses_current_ist_date(self):
        snapshot = ledger.daily_snapshot({"trades": []}, None)
        self.assertEqual(snapshot["trade_date"], __import__("datetime").datetime.now(ledger.IST).date().isoformat())

    def test_load_rejects_trade_ids_with_leading_or_trailing_whitespace(self):
        for trade_id in (" padded", "padded ", "  "):
            with self.subTest(trade_id=trade_id):
                data = {"trades": [{"trade_id": trade_id}]}
                pathlib.Path(self.path).write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(ledger.PaperLedgerError, "no valid trade ID"):
                    ledger.load_ledger(self.path)

    def test_load_rejects_duplicate_trade_ids(self):
        data = {"trades": [
            {"trade_id": "duplicate", "trade_date": "2026-12-28", "status": "OPEN"},
            {"trade_id": "duplicate", "trade_date": "2026-12-28", "status": "CLOSED"},
        ]}
        pathlib.Path(self.path).write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "duplicate trade ID"):
            ledger.load_ledger(self.path)

    def test_load_rejects_unsupported_or_boolean_schema_version(self):
        for version in (2, 0, True, "1"):
            with self.subTest(version=version):
                pathlib.Path(self.path).write_text(
                    json.dumps({"version": version, "trades": []}),
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ledger.PaperLedgerError, "Unsupported paper ledger schema version"):
                    ledger.load_ledger(self.path)

    def test_snapshot_and_daily_gate_reject_unsupported_schema_versions(self):
        for version in (2, 0, True, "1"):
            with self.subTest(version=version):
                invalid = {"version": version, "trades": []}
                with self.assertRaisesRegex(
                    ledger.PaperLedgerError,
                    "Unsupported paper ledger schema version",
                ):
                    ledger.daily_snapshot(invalid, "2026-12-28")
                with self.assertRaisesRegex(
                    ledger.PaperLedgerError,
                    "Unsupported paper ledger schema version",
                ):
                    ledger.check_daily_limits(invalid, self.risk, "2026-12-28")

    def test_snapshot_rejects_missing_or_duplicate_trade_ids(self):
        cases = (
            [{"trade_date": "2026-12-28", "status": "OPEN", "planned_risk_inr": 1}],
            [
                {"trade_id": "same", "trade_date": "2026-12-28", "status": "OPEN", "planned_risk_inr": 1},
                {"trade_id": "same", "trade_date": "2026-12-28", "status": "OPEN", "planned_risk_inr": 1},
            ],
        )
        for trades in cases:
            with self.subTest(trades=trades):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.daily_snapshot({"trades": trades}, "2026-12-28")
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.check_daily_limits({"trades": trades}, self.risk, "2026-12-28")

    def test_close_rejects_duplicate_ids_without_mutating_ledger(self):
        opened = ledger.record_open_trade(
            self.path, self.plan, 100, self.risk, "2026-12-28"
        )
        data = ledger.load_ledger(self.path)
        data["trades"].append(dict(data["trades"][0]))
        # Simulate on-disk corruption; save_ledger now rejects invalid structures.
        pathlib.Path(self.path).write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "duplicate trade ID"):
            ledger.close_paper_trade(self.path, opened["trade_id"], 110, 0)
        stored = json.loads(pathlib.Path(self.path).read_text(encoding="utf-8"))
        self.assertEqual(stored["trades"][0]["status"], "OPEN")

    def test_snapshot_accepts_legacy_ledger_without_explicit_version(self):
        snapshot = ledger.daily_snapshot({"trades": []}, "2026-12-28")
        self.assertEqual(snapshot["trades_opened"], 0)

    def test_load_rejects_missing_trade_id_and_non_object_record(self):
        for trades in ([{"status": "OPEN"}], ["not-a-trade"]):
            with self.subTest(trades=trades):
                pathlib.Path(self.path).write_text(json.dumps({"trades": trades}), encoding="utf-8")
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.load_ledger(self.path)

    def test_rejects_planned_entry_outside_stop_and_target(self):
        for planned_entry in (0, 95, 110, 120):
            with self.subTest(planned_entry=planned_entry):
                plan = dict(self.plan, entry=planned_entry)
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(
                        self.path, plan, 100, self.risk, "2026-12-28"
                    )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_rejects_missing_or_invalid_listing_identity(self):
        cases = (
            dict(self.plan, exchange=None),
            dict(self.plan, exchange="BOTH"),
            dict(self.plan, symbol=None),
            dict(self.plan, symbol=""),
            dict(self.plan, symbol="BAD SYMBOL"),
        )
        for plan in cases:
            with self.subTest(plan=plan):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(
                        self.path, plan, 100, self.risk, "2026-12-28"
                    )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_normalizes_listing_identity_when_opening_trade(self):
        plan = dict(self.plan, exchange="nse", symbol=" test ")
        trade = ledger.record_open_trade(
            self.path, plan, 100, self.risk, "2026-12-28"
        )
        self.assertEqual(trade["exchange"], "NSE")
        self.assertEqual(trade["symbol"], "TEST")

    def test_persists_plan_isin_for_stable_monitoring_identity(self):
        self.plan["isin"] = "INE123A01016"
        trade = ledger.record_open_trade(
            self.path, self.plan, 100, self.risk, "2026-12-28"
        )
        self.assertEqual(trade["isin"], "INE123A01016")
        self.assertEqual(
            ledger.load_ledger(self.path)["trades"][0]["isin"], "INE123A01016"
        )

    def test_rejects_malformed_plan_isin(self):
        for invalid in (123, "INE123", "US1234567890", "INE123A0101 "):
            with self.subTest(isin=invalid):
                plan = dict(self.plan, isin=invalid)
                with self.assertRaisesRegex(ledger.PaperLedgerError, "valid 12-character Indian"):
                    ledger.record_open_trade(
                        self.path, plan, 100, self.risk, "2026-12-28"
                    )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_open_and_close_manual_paper_trade(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100.5, self.risk, "2026-12-28")
        closed = ledger.close_paper_trade(self.path, trade["trade_id"], 110, 5)
        self.assertEqual(closed["realized_pnl_inr"], 90.0)
        self.assertEqual(ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")["trades_opened"], 1)

    def test_close_defaults_to_round_trip_cost_estimate_from_opening_plan(self):
        plan = dict(self.plan, estimated_round_trip_cost_inr=25)
        trade = ledger.record_open_trade(
            self.path, plan, 100, self.risk, "2026-12-28"
        )
        self.assertEqual(trade["planned_round_trip_cost_estimate_inr"], 25)
        closed = ledger.close_paper_trade(
            self.path, trade["trade_id"], 110
        )
        self.assertEqual(closed["estimated_costs_inr"], 25)
        self.assertEqual(closed["cost_source"], "OPENING_PLAN_ESTIMATE")
        self.assertEqual(closed["realized_pnl_inr"], 75)

    def test_close_allows_explicit_cost_override(self):
        plan = dict(self.plan, estimated_round_trip_cost_inr=25)
        trade = ledger.record_open_trade(
            self.path, plan, 100, self.risk, "2026-12-28"
        )
        closed = ledger.close_paper_trade(
            self.path, trade["trade_id"], 110, 7
        )
        self.assertEqual(closed["estimated_costs_inr"], 7)
        self.assertEqual(closed["cost_source"], "MANUALLY_SUPPLIED_EXIT_COST")
        self.assertEqual(closed["realized_pnl_inr"], 93)

    def test_records_timezone_aware_manual_entry_timestamp(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        opened_at = __import__("datetime").datetime.fromisoformat(trade["opened_at"])
        self.assertIsNotNone(opened_at.tzinfo)
        self.assertEqual(opened_at.utcoffset().total_seconds(), 19800)

    def test_open_creates_missing_parent_directory_before_locking(self):
        nested_path = pathlib.Path(self.temp.name) / "new" / "nested" / "paper.json"
        trade = ledger.record_open_trade(
            str(nested_path), self.plan, 100, self.risk, "2026-12-28"
        )
        self.assertTrue(nested_path.is_file())
        self.assertEqual(
            ledger.load_ledger(str(nested_path))["trades"][0]["trade_id"],
            trade["trade_id"],
        )

    def test_concurrent_open_attempts_respect_daily_trade_cap(self):
        risk = dict(self.risk, max_trades_per_day=1)

        def attempt_open():
            try:
                ledger.record_open_trade(
                    self.path, self.plan, 100, risk, "2026-12-28"
                )
                return "opened"
            except ledger.PaperLedgerError:
                return "blocked"

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt_open(), range(2)))
        self.assertEqual(results.count("opened"), 1)
        self.assertEqual(results.count("blocked"), 1)
        self.assertEqual(
            ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")["trades_opened"],
            1,
        )

    def test_separate_processes_serialize_concurrent_open_attempts(self):
        risk = dict(self.risk, max_trades_per_day=1)
        ctx = multiprocessing.get_context("spawn")
        start_event = ctx.Event()
        result_queue = ctx.Queue()
        workers = [
            ctx.Process(
                target=_multiprocess_open_worker,
                args=(self.path, self.plan, risk, start_event, result_queue),
            )
            for _ in range(2)
        ]
        for worker in workers:
            worker.start()
        start_event.set()
        for worker in workers:
            worker.join(20)
        try:
            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.assertEqual([worker.exitcode for worker in workers], [0, 0])
            results = [result_queue.get(timeout=5) for _ in workers]
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join()
            result_queue.close()
        self.assertEqual(results.count("opened"), 1)
        self.assertEqual(results.count("blocked"), 1)
        snapshot = ledger.daily_snapshot(
            ledger.load_ledger(self.path), "2026-12-28"
        )
        self.assertEqual(snapshot["trades_opened"], 1)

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

    def test_actual_open_risk_is_reserved_against_daily_cap(self):
        risk = dict(self.risk, max_daily_loss_inr=100)
        ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        snapshot = ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")
        self.assertEqual(snapshot["open_planned_risk_inr"], 50.0)
        self.assertEqual(snapshot["daily_loss_inr"], 50.0)
        ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        snapshot = ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")
        self.assertEqual(snapshot["daily_loss_inr"], 100.0)
        self.assertFalse(ledger.check_daily_limits(ledger.load_ledger(self.path), risk, "2026-12-28")["allowed"])

    def test_new_trade_is_rejected_if_its_risk_would_exceed_daily_cap(self):
        risk = dict(self.risk, max_daily_loss_inr=100)
        first_plan = dict(self.plan, quantity=16, max_planned_loss_inr=80)
        ledger.record_open_trade(self.path, first_plan, 100, risk, "2026-12-28")
        with self.assertRaisesRegex(
                ledger.PaperLedgerError, "would exceed maximum daily loss"):
            ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        snapshot = ledger.daily_snapshot(
            ledger.load_ledger(self.path), "2026-12-28"
        )
        self.assertEqual(snapshot["trades_opened"], 1)
        self.assertEqual(snapshot["daily_loss_inr"], 80.0)

    def test_rejects_boolean_plan_and_risk_values(self):
        cases = (
            (dict(self.plan, quantity=True), self.risk),
            (dict(self.plan, max_planned_loss_inr=True), self.risk),
            (dict(self.plan, stop_loss=True), self.risk),
            (dict(self.plan, target=True), self.risk),
            (self.plan, dict(self.risk, max_loss_per_trade_inr=True)),
            (self.plan, dict(self.risk, max_daily_loss_inr=True)),
            (self.plan, dict(self.risk, max_trades_per_day=True)),
        )
        for plan, risk in cases:
            with self.subTest(plan=plan, risk=risk):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(self.path, plan, 100, risk, "2026-12-28")
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_rejects_numeric_strings_in_plan_and_risk_inputs(self):
        cases = (
            (dict(self.plan, quantity="10"), self.risk),
            (dict(self.plan, entry="100"), self.risk),
            (dict(self.plan, max_planned_loss_inr="50"), self.risk),
            (dict(self.plan, stop_loss="95"), self.risk),
            (self.plan, dict(self.risk, max_loss_per_trade_inr="250")),
            (self.plan, dict(self.risk, max_daily_loss_inr="500")),
            (self.plan, dict(self.risk, max_trades_per_day="2")),
        )
        for plan, risk in cases:
            with self.subTest(plan=plan, risk=risk):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(
                        self.path, plan, 100, risk, "2026-12-28"
                    )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_rejects_numeric_strings_in_persisted_risk_values(self):
        opened = ledger.record_open_trade(
            self.path, self.plan, 100, self.risk, "2026-12-28"
        )
        data = ledger.load_ledger(self.path)
        data["trades"][0]["planned_risk_inr"] = "50"
        ledger.save_ledger(self.path, data)
        with self.assertRaisesRegex(ledger.PaperLedgerError, "invalid planned risk"):
            ledger.daily_snapshot(ledger.load_ledger(self.path), "2026-12-28")

    def test_rejects_boolean_exit_fill_and_costs(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        for exit_fill, costs in ((True, 0), (110, True)):
            with self.subTest(exit_fill=exit_fill, costs=costs):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.close_paper_trade(self.path, trade["trade_id"], exit_fill, costs)
        still_open = ledger.load_ledger(self.path)["trades"][0]
        self.assertEqual(still_open["status"], "OPEN")
        self.assertNotIn("actual_exit", still_open)

    def test_rejects_fractional_or_non_finite_plan_quantity(self):
        for quantity in (10.5, float("nan"), float("inf"), 0, -1):
            with self.subTest(quantity=quantity):
                plan = dict(self.plan, quantity=quantity)
                with self.assertRaisesRegex(ledger.PaperLedgerError, "quantity"):
                    ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")

    def test_rejects_actual_entry_fill_that_exceeds_risk_budget(self):
        plan = dict(self.plan, target=200)
        with self.assertRaisesRegex(ledger.PaperLedgerError, "Actual entry fill raises estimated risk"):
            ledger.record_open_trade(self.path, plan, 120.1, self.risk, "2026-12-28")

    def test_blocks_new_entry_when_aggregate_open_exposure_exceeds_cap(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=1500)
        ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "maximum portfolio exposure"):
            ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")

    def test_allows_new_entry_at_exact_portfolio_exposure_cap(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=2000)
        ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        second = ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        self.assertEqual(second["status"], "OPEN")

    def test_portfolio_exposure_includes_open_positions_from_prior_days(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=1500)
        prior = ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-27")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "maximum portfolio exposure"):
            ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        self.assertEqual(ledger.load_ledger(self.path)["trades"][0]["trade_id"], prior["trade_id"])

    def test_closed_position_releases_portfolio_exposure(self):
        risk = dict(self.risk, max_portfolio_exposure_inr=1500)
        first = ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        ledger.close_paper_trade(self.path, first["trade_id"], 101, 0)
        second = ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")
        self.assertEqual(second["status"], "OPEN")

    def test_rejects_invalid_portfolio_exposure_cap(self):
        for cap in (0, -1, float("nan"), float("inf"), "bad"):
            with self.subTest(cap=cap):
                risk = dict(self.risk, max_portfolio_exposure_inr=cap)
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(self.path, self.plan, 100, risk, "2026-12-28")

    def test_rejects_actual_entry_above_position_value_cap(self):
        risk = dict(self.risk, max_position_value_inr=1000)
        with self.assertRaisesRegex(ledger.PaperLedgerError, "exceeds maximum position value"):
            ledger.record_open_trade(self.path, self.plan, 100.5, risk, "2026-12-28")

    def test_rejects_invalid_daily_risk_limits_fail_closed(self):
        invalid_limits = (
            dict(self.risk, max_daily_loss_inr=float("nan")),
            dict(self.risk, max_daily_loss_inr=float("inf")),
            dict(self.risk, max_daily_loss_inr=0),
            dict(self.risk, max_trades_per_day=float("nan")),
            dict(self.risk, max_trades_per_day=float("inf")),
            dict(self.risk, max_trades_per_day=1.5),
            dict(self.risk, max_trades_per_day=0),
        )
        for limits in invalid_limits:
            with self.subTest(limits=limits):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.check_daily_limits({"trades": []}, limits, "2026-12-28")

    def test_daily_gate_rejects_non_object_risk_limits(self):
        for limits in (None, [], "invalid", 5):
            with self.subTest(limits=limits):
                with self.assertRaisesRegex(
                    ledger.PaperLedgerError, "Daily risk limits must be an object"
                ):
                    ledger.check_daily_limits(
                        {"trades": []}, limits, "2026-12-28"
                    )

    def test_open_rejects_non_object_risk_limits_without_creating_ledger(self):
        for limits in (None, [], "invalid", 5):
            with self.subTest(limits=limits):
                with self.assertRaisesRegex(
                    ledger.PaperLedgerError, "Risk limits must be an object"
                ):
                    ledger.record_open_trade(
                        self.path, self.plan, 100, limits, "2026-12-28"
                    )
                self.assertFalse(pathlib.Path(self.path).exists())

    def test_missing_daily_limits_block_new_entries(self):
        result = ledger.check_daily_limits({"trades": []}, {}, "2026-12-28")
        self.assertFalse(result["allowed"])
        self.assertTrue(result["reasons"])

    def test_daily_gate_blocks_stale_open_trade_from_prior_date(self):
        ledger.save_ledger(self.path, {"trades": [{
            "trade_id": "prior-day-open",
            "trade_date": "2026-12-27",
            "status": "OPEN",
            "planned_risk_inr": 50,
        }]})
        gate = ledger.check_daily_limits(
            ledger.load_ledger(self.path), self.risk, "2026-12-28"
        )
        self.assertFalse(gate["allowed"])
        self.assertIn(
            "Open trade from another date requires reconciliation before new entries",
            gate["reasons"],
        )

    def test_daily_snapshot_validates_dates_and_statuses_before_filtering(self):
        cases = (
            {"trade_id": "bad-date", "trade_date": "not-a-date", "status": "CLOSED"},
            {"trade_id": "missing-date", "status": "CLOSED"},
            {"trade_id": "bad-status", "trade_date": "2026-12-27", "status": "PENDING"},
        )
        for trade in cases:
            with self.subTest(trade=trade):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.daily_snapshot({"trades": [trade]}, "2026-12-28")

    def test_daily_snapshot_rejects_malformed_records_before_date_filtering(self):
        with self.assertRaisesRegex(ledger.PaperLedgerError, "malformed trade record"):
            ledger.daily_snapshot({"trades": ["corrupt"]}, "2026-12-28")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "trades array"):
            ledger.daily_snapshot({}, "2026-12-28")

    def test_portfolio_exposure_rejects_unknown_status_even_on_another_date(self):
        data = {"trades": [
            {"trade_id": "old", "trade_date": "2026-12-27", "status": "UNKNOWN"}
        ]}
        ledger.save_ledger(self.path, data)
        with self.assertRaisesRegex(ledger.PaperLedgerError, "unsupported trade status"):
            ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")

    def test_daily_snapshot_rejects_corrupt_open_or_closed_accounting(self):
        cases = [
            {"status": "OPEN", "planned_risk_inr": float("nan")},
            {"status": "OPEN", "planned_risk_inr": -1},
            {"status": "CLOSED", "realized_pnl_inr": float("inf")},
            {"status": "CLOSED", "realized_pnl_inr": "bad"},
            {"status": "UNKNOWN"},
        ]
        for trade in cases:
            with self.subTest(trade=trade):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.daily_snapshot({"trades": [dict(trade, trade_date="2026-12-28")]}, "2026-12-28")

    def test_close_rejects_corrupt_stored_entry_without_mutating_ledger(self):
        opened = ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        data = ledger.load_ledger(self.path)
        data["trades"][0]["quantity"] = 1.5
        ledger.save_ledger(self.path, data)
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.close_paper_trade(self.path, opened["trade_id"], 110, 0)
        still_open = ledger.load_ledger(self.path)["trades"][0]
        self.assertEqual(still_open["status"], "OPEN")
        self.assertNotIn("actual_exit", still_open)

    def test_rejects_non_finite_exit_fill_or_costs(self):
        trade = ledger.record_open_trade(self.path, self.plan, 100, self.risk, "2026-12-28")
        for exit_fill, costs in ((float("nan"), 0), (float("inf"), 0),
                                 (100, float("nan")), (100, float("inf"))):
            with self.subTest(exit_fill=exit_fill, costs=costs):
                with self.assertRaisesRegex(ledger.PaperLedgerError, "must be finite"):
                    ledger.close_paper_trade(self.path, trade["trade_id"], exit_fill, costs)
        still_open = ledger.load_ledger(self.path)["trades"][0]
        self.assertEqual(still_open["status"], "OPEN")
        self.assertIsNone(still_open["realized_pnl_inr"])

    def test_rejects_entry_at_or_below_stop_loss(self):
        with self.assertRaisesRegex(ledger.PaperLedgerError, "above the stop-loss"):
            ledger.record_open_trade(self.path, self.plan, 95, self.risk, "2026-12-28")

    def test_rejects_actual_entry_at_or_above_planned_target(self):
        for entry_fill in (110, 110.5):
            with self.subTest(entry_fill=entry_fill):
                with self.assertRaisesRegex(ledger.PaperLedgerError, "at or above the planned target"):
                    ledger.record_open_trade(
                        self.path, self.plan, entry_fill, self.risk, "2026-12-28"
                    )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_rejects_missing_or_invalid_planned_target(self):
        for target in (None, 0, -1, float("nan"), float("inf")):
            with self.subTest(target=target):
                plan = dict(self.plan, target=target)
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])

    def test_rejects_plan_over_per_trade_risk(self):
        plan = dict(self.plan, max_planned_loss_inr=251)
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")

    def test_rejects_non_manual_plan(self):
        plan = dict(self.plan, execution="BROKER")
        with self.assertRaises(ledger.PaperLedgerError):
            ledger.record_open_trade(self.path, plan, 100, self.risk, "2026-12-28")

    def test_cli_open_close_and_snapshot(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ledger.main(["open", "--plan", str(self.plan_path), "--entry-fill", "100.5",
                         "--config", str(self.config), "--ledger", self.path, "--date", "2026-12-28"])
        opened = json.loads(out.getvalue())
        self.assertIn("no order was sent", opened["message"])
        trade_id = opened["trade"]["trade_id"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ledger.main(["close", "--trade-id", trade_id, "--exit-fill", "110",
                         "--estimated-costs", "5", "--ledger", self.path])
        closed = json.loads(out.getvalue())
        self.assertEqual(closed["trade"]["status"], "CLOSED")
        self.assertEqual(closed["trade"]["realized_pnl_inr"], 90.0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ledger.main(["snapshot", "--ledger", self.path, "--date", "2026-12-28"])
        self.assertEqual(json.loads(out.getvalue())["trades_opened"], 1)

    def test_legacy_snapshot_flags_still_work(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ledger.main(["--ledger", self.path, "--date", "2026-12-28"])
        self.assertEqual(json.loads(out.getvalue())["trades_opened"], 0)


    def test_save_rejects_invalid_ledger_structure_before_replacing_file(self):
        original = json.dumps({"version": 1, "trades": []}, indent=2) + "\n"
        pathlib.Path(self.path).write_text(original, encoding="utf-8")
        invalid_ledgers = (
            {},
            {"version": 2, "trades": []},
            {"version": 1, "trades": [{"trade_id": "duplicate"}, {"trade_id": "duplicate"}]},
            {"version": 1, "trades": ["malformed"]},
        )
        for invalid in invalid_ledgers:
            with self.subTest(invalid=invalid):
                with self.assertRaises(ledger.PaperLedgerError):
                    ledger.save_ledger(self.path, invalid)
                self.assertEqual(
                    pathlib.Path(self.path).read_text(encoding="utf-8"),
                    original,
                )

    def test_save_wraps_parent_directory_creation_failure(self):
        with mock.patch.object(
            pathlib.Path, "mkdir", side_effect=OSError("simulated mkdir failure")
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot prepare paper ledger directory"
            ):
                ledger.save_ledger(self.path, {"version": 1, "trades": []})
        self.assertFalse(pathlib.Path(self.path).exists())

    def test_save_wraps_temporary_file_creation_failure_and_preserves_previous_ledger(self):
        original = json.dumps({"version": 1, "trades": []}, indent=2) + "\n"
        pathlib.Path(self.path).write_text(original, encoding="utf-8")
        with mock.patch.object(
            ledger.tempfile, "mkstemp",
            side_effect=OSError("simulated temporary-file creation failure"),
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot persist paper ledger"
            ):
                ledger.save_ledger(
                    self.path,
                    {"version": 1, "trades": [{"trade_id": "replacement"}]},
                )
        self.assertEqual(
            pathlib.Path(self.path).read_text(encoding="utf-8"), original
        )
        leftovers = list(pathlib.Path(self.temp.name).glob("paper.json.*"))
        self.assertEqual(leftovers, [])

    def test_save_failure_preserves_previous_ledger_and_cleans_temporary_file(self):
        original = json.dumps({"version": 1, "trades": []}, indent=2) + "\n"
        pathlib.Path(self.path).write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(ledger.PaperLedgerError, "Cannot persist paper ledger"):
            ledger.save_ledger(self.path, {"version": 1, "trades": [], "not_json": object()})
        self.assertEqual(pathlib.Path(self.path).read_text(encoding="utf-8"), original)
        leftovers = list(pathlib.Path(self.temp.name).glob("paper.json.*"))
        self.assertEqual(leftovers, [])


    def test_save_descriptor_is_closed_when_file_handle_setup_fails(self):
        real_close = ledger.os.close
        with mock.patch.object(
            ledger.os, "fdopen", side_effect=OSError("simulated fdopen failure")
        ), mock.patch.object(ledger.os, "close", wraps=real_close) as close:
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot persist paper ledger"
            ):
                ledger.save_ledger(
                    self.path, {"version": 1, "trades": []}
                )
        close.assert_called_once()

    def test_save_cleanup_failure_does_not_mask_persistence_error(self):
        with mock.patch.object(
            ledger.os, "fdopen", side_effect=OSError("simulated fdopen failure")
        ), mock.patch.object(
            ledger.os, "unlink", side_effect=OSError("simulated cleanup failure")
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "simulated fdopen failure"
            ):
                ledger.save_ledger(
                    self.path, {"version": 1, "trades": []}
                )

    def test_lock_wraps_parent_directory_creation_failure(self):
        with mock.patch.object(
            pathlib.Path, "mkdir", side_effect=OSError("simulated directory failure")
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot prepare paper ledger lock directory"
            ):
                with ledger._ledger_lock(self.path):
                    self.fail("Lock setup should fail before entering the context")

    def test_lock_close_failure_does_not_mask_operation_error(self):
        real_close = ledger.os.close
        lock_handle = None

        def fdopen_with_failing_close(fd, mode):
            def close_then_fail():
                real_close(fd)
                raise OSError("simulated lock close failure")
            return mock.Mock(fileno=lambda: fd, close=close_then_fail)

        with mock.patch.object(
            ledger.os, "fdopen", side_effect=fdopen_with_failing_close
        ):
            with self.assertRaisesRegex(ValueError, "original operation failure"):
                with ledger._ledger_lock(self.path):
                    raise ValueError("original operation failure")

    def test_lock_validation_error_is_preserved_when_descriptor_close_fails(self):
        real_close = ledger.os.close

        def close_then_fail(fd):
            real_close(fd)
            raise OSError("simulated close failure")

        with mock.patch.object(
            ledger.os, "fstat", return_value=mock.Mock(st_mode=0)
        ), mock.patch.object(
            ledger.os, "close", side_effect=close_then_fail
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "lock must be a regular file"
            ):
                with ledger._ledger_lock(self.path):
                    self.fail("Invalid lock file must be rejected")

    def test_lock_descriptor_is_closed_when_file_handle_setup_fails(self):
        real_close = ledger.os.close
        with mock.patch.object(
            ledger.os, "fdopen", side_effect=OSError("simulated fdopen failure")
        ), mock.patch.object(ledger.os, "close", wraps=real_close) as close:
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot prepare paper ledger lock safely"
            ):
                with ledger._ledger_lock(self.path):
                    self.fail("Lock setup should fail before entering the context")
        close.assert_called_once()

    def test_open_refuses_symlinked_lock_file_and_preserves_target(self):
        lock_target = pathlib.Path(self.temp.name) / "real-lock"
        lock_link = pathlib.Path(self.path + ".lock")
        original = b"do not modify this lock target"
        lock_target.write_bytes(original)
        try:
            lock_link.symlink_to(lock_target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("Symlink creation is unavailable: %s" % exc)
        with self.assertRaisesRegex(
            ledger.PaperLedgerError, "symlink|safely"
        ):
            ledger.record_open_trade(
                self.path, self.plan, 100, self.risk, "2026-12-28"
            )
        self.assertTrue(lock_link.is_symlink())
        self.assertEqual(lock_target.read_bytes(), original)
        self.assertFalse(pathlib.Path(self.path).exists())

    def test_save_refuses_symlink_and_preserves_link_target(self):
        target = pathlib.Path(self.temp.name) / "real-ledger.json"
        link = pathlib.Path(self.temp.name) / "paper.json"
        original = json.dumps({"version": 1, "trades": []}, indent=2) + "\n"
        target.write_text(original, encoding="utf-8")
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("Symlink creation is unavailable: %s" % exc)
        with self.assertRaisesRegex(
            ledger.PaperLedgerError, "Refusing to replace a symlink"
        ):
            ledger.save_ledger(
                str(link), {"version": 1, "trades": [{"trade_id": "new"}]}
            )
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_atomic_replace_failure_preserves_previous_ledger_and_cleans_temp_file(self):
        original = json.dumps({"version": 1, "trades": []}, indent=2) + "\n"
        pathlib.Path(self.path).write_text(original, encoding="utf-8")
        replacement = {"version": 1, "trades": [{"trade_id": "replacement"}]}
        with mock.patch.object(
            ledger.os, "replace", side_effect=OSError("simulated replace failure")
        ):
            with self.assertRaisesRegex(
                ledger.PaperLedgerError, "Cannot persist paper ledger"
            ):
                ledger.save_ledger(self.path, replacement)
        self.assertEqual(
            pathlib.Path(self.path).read_text(encoding="utf-8"), original
        )
        leftovers = list(pathlib.Path(self.temp.name).glob("paper.json.*"))
        self.assertEqual(leftovers, [])

    def test_daily_snapshot_rejects_overflowing_aggregate_totals(self):
        for status, field in (("OPEN", "planned_risk_inr"),
                              ("CLOSED", "realized_pnl_inr")):
            trades = [
                {"trade_id": "large-1", "trade_date": "2026-12-28",
                 "status": status, field: 1e308},
                {"trade_id": "large-2", "trade_date": "2026-12-28",
                 "status": status, field: 1e308},
            ]
            with self.subTest(status=status):
                with self.assertRaisesRegex(
                    ledger.PaperLedgerError, "totals must remain finite"
                ):
                    ledger.daily_snapshot({"trades": trades}, "2026-12-28")

    def test_close_rejects_overflowing_realized_pnl_without_mutating_trade(self):
        opened = ledger.record_open_trade(
            self.path, self.plan, 100, self.risk, "2026-12-28"
        )
        data = ledger.load_ledger(self.path)
        data["trades"][0]["actual_entry"] = 1
        data["trades"][0]["quantity"] = 1e308
        ledger.save_ledger(self.path, data)
        with self.assertRaisesRegex(
            ledger.PaperLedgerError, "Realized P&L.*finite"
        ):
            ledger.close_paper_trade(
                self.path, opened["trade_id"], 1e308, 0
            )
        stored = ledger.load_ledger(self.path)["trades"][0]
        self.assertEqual(stored["status"], "OPEN")
        self.assertNotIn("actual_exit", stored)

    def test_open_rejects_overflowing_actual_risk_before_persisting(self):
        plan = dict(
            self.plan, entry=1e308, stop_loss=5e307, target=1.5e308,
            quantity=1e308, max_planned_loss_inr=1e308,
        )
        risk = dict(self.risk, max_loss_per_trade_inr=1e308,
                    max_position_value_inr=1e308)
        with self.assertRaisesRegex(
            ledger.PaperLedgerError, "must remain finite"
        ):
            ledger.record_open_trade(
                self.path, plan, 1e308, risk, "2026-12-28"
            )
        self.assertEqual(ledger.load_ledger(self.path)["trades"], [])


    def test_open_rejects_overflowing_existing_portfolio_exposure(self):
        ledger.save_ledger(self.path, {"version": 1, "trades": [{
            "trade_id": "oversized-existing",
            "trade_date": "2026-12-28",
            "status": "OPEN",
            "actual_entry": 100,
            "quantity": 1e308,
        }]})
        with self.assertRaisesRegex(
            ledger.PaperLedgerError, "Open trade exposure exceeds"
        ):
            ledger.record_open_trade(
                self.path, self.plan, 100, self.risk, "2026-12-28"
            )
        stored = ledger.load_ledger(self.path)
        self.assertEqual(len(stored["trades"]), 1)
        self.assertEqual(stored["trades"][0]["trade_id"], "oversized-existing")


if __name__ == "__main__":
    unittest.main()

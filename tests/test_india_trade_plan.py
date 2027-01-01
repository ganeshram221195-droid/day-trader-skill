import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_trade_plan", ROOT / "trader-india" / "trade_plan.py")
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)


def build_plan(*args, **kwargs):
    # Unit-test fixture: an explicit tick, never an implicit production default.
    kwargs.setdefault("tick_size", 0.05)
    return plan.build_orb_trade_plan(*args, **kwargs)


def signal():
    return {
        "status": "TRIGGERED", "exchange": "NSE", "symbol": "AAA",
        "opening_range_low": 99.0,
        "trigger": {"time": "2026-12-28T09:35:00+05:30", "close": 103.5}
    }


class IndiaTradePlanTests(unittest.TestCase):
    def test_builds_plan_and_sizes_by_risk(self):
        result = build_plan(signal(), capital_inr=25000,
                                           max_loss_per_trade_inr=125)
        self.assertEqual(result["status"], "PLAN_READY")
        self.assertEqual(result["entry"], 103.5)
        self.assertEqual(result["stop_loss"], 99.0)
        self.assertEqual(result["target"], 112.5)
        self.assertEqual(result["quantity"], 27)
        self.assertEqual(result["gross_price_risk_inr"], 121.5)
        self.assertEqual(result["max_planned_loss_inr"], 121.5)
        self.assertEqual(result["execution"], "MANUAL_ONLY")

    def test_costs_and_slippage_reduce_position_size(self):
        result = build_plan(
            signal(), capital_inr=25000, max_loss_per_trade_inr=125,
            estimated_round_trip_cost_inr=5, slippage_per_share_inr=0.10)
        self.assertEqual(result["quantity"], 25)
        self.assertEqual(result["estimated_round_trip_cost_inr"], 10.0)
        self.assertEqual(result["max_planned_loss_inr"], 122.5)

    def test_requires_explicit_tick_size(self):
        with self.assertRaisesRegex(plan.TradePlanError, "explicitly supplied"):
            plan.build_orb_trade_plan(
                signal(), capital_inr=25000, max_loss_per_trade_inr=125
            )

    def test_rejects_negative_cost_estimate(self):
        with self.assertRaises(plan.TradePlanError):
            build_plan(signal(), capital_inr=25000,
                                      max_loss_per_trade_inr=125,
                                      estimated_round_trip_cost_inr=-1)

    def test_rejects_non_triggered_signal(self):
        item = signal()
        item["status"] = "NO_BREAKOUT"
        with self.assertRaises(plan.TradePlanError):
            build_plan(item, capital_inr=25000, max_loss_per_trade_inr=125)

    def test_rejects_insufficient_capital_for_one_share(self):
        item = signal()
        item["trigger"]["close"] = 30000
        result = build_plan(item, capital_inr=25000,
                                           max_loss_per_trade_inr=125)
        self.assertEqual(result["status"], "REJECTED")

    def test_respects_position_value_cap(self):
        result = build_plan(signal(), capital_inr=25000,
                                           max_loss_per_trade_inr=1000,
                                           max_position_value_inr=1000)
        self.assertLessEqual(result["capital_required_inr"], 1000)

    def test_rejects_boolean_numeric_inputs(self):
        cases = (
            {"capital_inr": True},
            {"max_loss_per_trade_inr": True},
            {"risk_reward": True},
            {"tick_size": True},
            {"estimated_round_trip_cost_inr": True},
            {"slippage_per_share_inr": True},
            {"max_position_value_inr": True},
        )
        for override in cases:
            kwargs = {
                "capital_inr": 25000,
                "max_loss_per_trade_inr": 125,
            }
            kwargs.update(override)
            with self.subTest(override=override):
                with self.assertRaises(plan.TradePlanError):
                    build_plan(signal(), **kwargs)

    def test_rejects_numeric_strings_instead_of_coercing_them(self):
        cases = (
            {"capital_inr": "25000"},
            {"max_loss_per_trade_inr": "125"},
            {"risk_reward": "2"},
            {"tick_size": "0.05"},
            {"estimated_round_trip_cost_inr": "5"},
            {"slippage_per_share_inr": "0.10"},
            {"max_position_value_inr": "1000"},
        )
        for override in cases:
            kwargs = {
                "capital_inr": 25000,
                "max_loss_per_trade_inr": 125,
            }
            kwargs.update(override)
            with self.subTest(override=override):
                with self.assertRaises(plan.TradePlanError):
                    build_plan(signal(), **kwargs)

    def test_rejects_numeric_string_market_prices(self):
        item = signal()
        item["trigger"]["close"] = "103.5"
        with self.assertRaises(plan.TradePlanError):
            build_plan(item, capital_inr=25000, max_loss_per_trade_inr=125)
        item = signal()
        item["opening_range_low"] = "99.0"
        with self.assertRaises(plan.TradePlanError):
            build_plan(item, capital_inr=25000, max_loss_per_trade_inr=125)

    def test_rejects_boolean_market_prices(self):
        for field in ("close",):
            item = signal()
            item["trigger"][field] = True
            with self.subTest(field=field):
                with self.assertRaises(plan.TradePlanError):
                    build_plan(
                        item, capital_inr=25000, max_loss_per_trade_inr=125
                    )
        item = signal()
        item["opening_range_low"] = True
        with self.assertRaises(plan.TradePlanError):
            build_plan(
                item, capital_inr=25000, max_loss_per_trade_inr=125
            )

    def test_rejects_arithmetic_overflow_in_trade_plan(self):
        cases = (
            {"risk_reward": 1e308},
            {"slippage_per_share_inr": 1e308},
            {"tick_size": 1e-308},
        )
        for override in cases:
            kwargs = {
                "capital_inr": 25000,
                "max_loss_per_trade_inr": 125,
            }
            kwargs.update(override)
            with self.subTest(override=override):
                with self.assertRaises(plan.TradePlanError):
                    build_plan(signal(), **kwargs)

    def test_rejects_invalid_risk_settings(self):
        with self.assertRaises(plan.TradePlanError):
            build_plan(signal(), capital_inr=25000,
                                      max_loss_per_trade_inr=0)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Risk-checked, long-only trade plans. This module never places orders."""
import math


class TradePlanError(ValueError):
    pass


def _number(value, label):
    """Accept JSON numbers only; reject booleans, strings and non-finite values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TradePlanError("%s must be a JSON number" % label)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise TradePlanError("%s must be a finite JSON number" % label)
    if not math.isfinite(number):
        raise TradePlanError("%s must be finite" % label)
    return number


def _floor_to_tick(value, tick_size):
    return round(math.floor((value + 1e-12) / tick_size) * tick_size, 10)


def _ceil_to_tick(value, tick_size):
    return round(math.ceil((value - 1e-12) / tick_size) * tick_size, 10)


def build_orb_trade_plan(signal, *, capital_inr, max_loss_per_trade_inr,
                         risk_reward=2.0, tick_size=None,
                         max_position_value_inr=None,
                         estimated_round_trip_cost_inr=0.0,
                         slippage_per_share_inr=0.0):
    """Build a long-only plan using a user-configured all-in risk estimate.

    Entry is the trigger candle close; stop is the opening-range low rounded
    down to tick size. Quantity is capped by all-in planned loss and capital.
    Cost inputs are estimates supplied by the operator, not broker quotes.
    """
    if tick_size is None:
        raise TradePlanError("tick_size must be explicitly supplied from a verified instrument mapping")
    if not isinstance(signal, dict) or signal.get("status") != "TRIGGERED":
        raise TradePlanError("signal must have status TRIGGERED")
    trigger = signal.get("trigger")
    if not isinstance(trigger, dict):
        raise TradePlanError("trigger candle is missing")
    try:
        entry_raw = _number(trigger["close"], "Trigger close")
        range_low = _number(signal["opening_range_low"], "Opening-range low")
        capital = _number(capital_inr, "Capital")
        risk_budget = _number(max_loss_per_trade_inr, "Risk budget")
        rr = _number(risk_reward, "Risk/reward")
        tick = _number(tick_size, "Tick size")
        fixed_cost = _number(estimated_round_trip_cost_inr, "Fixed costs")
        slippage = _number(slippage_per_share_inr, "Slippage")
    except (KeyError, TypeError, ValueError):
        raise TradePlanError("required prices and risk settings must be numeric")
    if min(entry_raw, range_low, capital, risk_budget, rr, tick) <= 0:
        raise TradePlanError("prices, capital, risk budget, R:R and tick size must be positive")
    if fixed_cost < 0 or slippage < 0:
        raise TradePlanError("estimated costs and slippage cannot be negative")
    if entry_raw <= range_low:
        raise TradePlanError("entry must be above the opening-range low")

    try:
        entry = _ceil_to_tick(entry_raw, tick)
        stop = _floor_to_tick(range_low, tick)
        per_share_price_risk = round(entry - stop, 10)
        if not all(math.isfinite(value) for value in (entry, stop, per_share_price_risk)):
            raise TradePlanError("tick-rounded prices exceed safe numeric limits")
        if per_share_price_risk <= 0 or stop <= 0:
            raise TradePlanError("stop-loss must be below entry and above zero")

        # Slippage is charged on both entry and exit; fixed cost is round-trip.
        all_in_risk_per_share = per_share_price_risk + (2 * slippage)
        risk_available_for_shares = risk_budget - fixed_cost
        if not math.isfinite(all_in_risk_per_share) or all_in_risk_per_share <= 0:
            raise TradePlanError("all-in per-share risk exceeds safe numeric limits")
        risk_quantity = math.floor(risk_available_for_shares / all_in_risk_per_share)
        capital_cap = capital
        if max_position_value_inr is not None:
            try:
                position_cap = _number(max_position_value_inr, "Maximum position value")
            except (TypeError, ValueError):
                raise TradePlanError("max_position_value_inr must be numeric")
            if not math.isfinite(position_cap) or position_cap <= 0:
                raise TradePlanError("max_position_value_inr must be positive")
            capital_cap = min(capital_cap, position_cap)
        capital_quantity = math.floor(capital_cap / entry)
        quantity = min(risk_quantity, capital_quantity)
        if quantity < 1:
            return {"status": "REJECTED", "reason": "risk budget or available capital is insufficient for one share"}

        target = _ceil_to_tick(entry + rr * per_share_price_risk, tick)
        gross_price_risk = round(quantity * per_share_price_risk, 2)
        estimated_costs = round(fixed_cost + quantity * 2 * slippage, 2)
        all_in_planned_loss = round(gross_price_risk + estimated_costs, 2)
        gross_reward = round(quantity * (target - entry), 2)
        net_reward_estimate = round(gross_reward - estimated_costs, 2)
        calculated = (
            target, gross_price_risk, estimated_costs, all_in_planned_loss,
            gross_reward, net_reward_estimate, quantity * entry,
            (target - entry) / per_share_price_risk,
        )
        if not all(math.isfinite(value) for value in calculated):
            raise TradePlanError("trade-plan outputs exceed safe numeric limits")
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        if isinstance(exc, TradePlanError):
            raise
        raise TradePlanError("trade-plan arithmetic exceeded safe numeric limits")
    return {
        "status": "PLAN_READY",
        "exchange": signal.get("exchange"),
        "symbol": signal.get("symbol"),
        "strategy": "ORB",
        "direction": "LONG",
        "entry": entry,
        "stop_loss": stop,
        "target": target,
        "risk_reward_gross": round((target - entry) / per_share_price_risk, 4),
        "risk_reward_estimated_net": round(net_reward_estimate / all_in_planned_loss, 4) if all_in_planned_loss else None,
        "quantity": quantity,
        "capital_required_inr": round(quantity * entry, 2),
        "gross_price_risk_inr": gross_price_risk,
        "estimated_round_trip_cost_inr": estimated_costs,
        "max_planned_loss_inr": all_in_planned_loss,
        "risk_budget_inr": round(risk_budget, 2),
        "per_share_price_risk_inr": per_share_price_risk,
        "signal_time": trigger.get("time"),
        "execution": "MANUAL_ONLY",
        "costs_are_estimates": True,
        "notes": [
            "Entry uses the completed breakout candle close; an actual manual fill may differ.",
            "Estimated costs and slippage are operator inputs, not guaranteed broker charges.",
            "Actual gaps, partial fills and slippage can exceed this planned loss.",
            "Tick size is configurable and must be verified for the instrument."
        ]
    }

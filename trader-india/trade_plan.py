#!/usr/bin/env python3
"""Risk-checked, long-only trade plans. This module never places orders."""
import math


class TradePlanError(ValueError):
    pass


def _floor_to_tick(value, tick_size):
    return round(math.floor((value + 1e-12) / tick_size) * tick_size, 10)


def _ceil_to_tick(value, tick_size):
    return round(math.ceil((value - 1e-12) / tick_size) * tick_size, 10)


def build_orb_trade_plan(signal, *, capital_inr, max_loss_per_trade_inr,
                         risk_reward=2.0, tick_size=0.05,
                         max_position_value_inr=None):
    """Build a gross-risk plan from a completed ORB signal.

    Entry is the trigger candle close; stop is the opening-range low rounded
    down to tick size; target is risk_reward times the per-share risk.
    Quantity is capped by both the risk budget and available capital.
    Brokerage, taxes, spread and slippage are not included.
    """
    if not isinstance(signal, dict) or signal.get("status") != "TRIGGERED":
        raise TradePlanError("signal must have status TRIGGERED")
    trigger = signal.get("trigger")
    if not isinstance(trigger, dict):
        raise TradePlanError("trigger candle is missing")
    try:
        entry_raw = float(trigger["close"])
        range_low = float(signal["opening_range_low"])
        capital = float(capital_inr)
        risk_budget = float(max_loss_per_trade_inr)
        rr = float(risk_reward)
        tick = float(tick_size)
    except (KeyError, TypeError, ValueError):
        raise TradePlanError("required prices and risk settings must be numeric")
    if not all(math.isfinite(x) for x in (entry_raw, range_low, capital, risk_budget, rr, tick)):
        raise TradePlanError("prices and risk settings must be finite")
    if min(entry_raw, range_low, capital, risk_budget, rr, tick) <= 0:
        raise TradePlanError("prices, capital, risk budget, R:R and tick size must be positive")
    if entry_raw <= range_low:
        raise TradePlanError("entry must be above the opening-range low")

    entry = _ceil_to_tick(entry_raw, tick)
    stop = _floor_to_tick(range_low, tick)
    per_share_risk = round(entry - stop, 10)
    if per_share_risk <= 0 or stop <= 0:
        raise TradePlanError("stop-loss must be below entry and above zero")

    risk_quantity = math.floor(risk_budget / per_share_risk)
    capital_cap = capital
    if max_position_value_inr is not None:
        try:
            position_cap = float(max_position_value_inr)
        except (TypeError, ValueError):
            raise TradePlanError("max_position_value_inr must be numeric")
        if not math.isfinite(position_cap) or position_cap <= 0:
            raise TradePlanError("max_position_value_inr must be positive")
        capital_cap = min(capital_cap, position_cap)
    capital_quantity = math.floor(capital_cap / entry)
    quantity = min(risk_quantity, capital_quantity)
    if quantity < 1:
        return {"status": "REJECTED", "reason": "risk budget or available capital is insufficient for one share"}

    target = _ceil_to_tick(entry + rr * per_share_risk, tick)
    planned_risk = round(quantity * per_share_risk, 2)
    return {
        "status": "PLAN_READY",
        "exchange": signal.get("exchange"),
        "symbol": signal.get("symbol"),
        "strategy": "ORB",
        "direction": "LONG",
        "entry": entry,
        "stop_loss": stop,
        "target": target,
        "risk_reward": round((target - entry) / per_share_risk, 4),
        "quantity": quantity,
        "capital_required_inr": round(quantity * entry, 2),
        "max_planned_gross_loss_inr": planned_risk,
        "risk_budget_inr": round(risk_budget, 2),
        "per_share_risk_inr": per_share_risk,
        "signal_time": trigger.get("time"),
        "execution": "MANUAL_ONLY",
        "costs_included": False,
        "notes": [
            "Entry uses the completed breakout candle close; an actual manual fill may differ.",
            "Gross risk excludes brokerage, taxes, spread and slippage.",
            "Tick size is configurable and must be verified for the instrument."
        ]
    }

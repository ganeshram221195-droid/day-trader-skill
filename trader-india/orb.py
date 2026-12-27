#!/usr/bin/env python3
"""Deterministic long-only opening-range breakout evaluator for India cash bars."""
import datetime


class OrbError(ValueError):
    pass


def evaluate_orb(bars, now, opening_range_minutes=15, interval_minutes=5):
    if not isinstance(now, datetime.datetime):
        raise OrbError("now must be a datetime")
    if now.tzinfo is None:
        raise OrbError("now must be timezone-aware")
    if opening_range_minutes <= 0 or interval_minutes <= 0 or opening_range_minutes % interval_minutes:
        raise OrbError("opening range must be a positive multiple of the bar interval")
    local_now = now.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    day = local_now.date()
    open_dt = datetime.datetime.combine(day, datetime.time(9, 15), local_now.tzinfo)
    range_end = open_dt + datetime.timedelta(minutes=opening_range_minutes)
    bar_delta = datetime.timedelta(minutes=interval_minutes)
    session_end = datetime.datetime.combine(day, datetime.time(15, 30), local_now.tzinfo)

    usable = []
    for raw in bars:
        stamp = datetime.datetime.fromisoformat(raw["timestamp"])
        if stamp.tzinfo is None:
            raise OrbError("bar timestamps must include a timezone")
        stamp = stamp.astimezone(local_now.tzinfo)
        if stamp.date() != day or stamp < open_dt or stamp + bar_delta > min(local_now, session_end):
            continue
        if raw.get("close") is None or raw.get("high") is None or raw.get("low") is None:
            continue
        bar = dict(raw)
        bar["_time"] = stamp
        usable.append(bar)
    usable.sort(key=lambda item: item["_time"])

    expected_range = int(opening_range_minutes / interval_minutes)
    range_bars = [bar for bar in usable if open_dt <= bar["_time"] < range_end]
    if local_now < range_end or len(range_bars) < expected_range:
        return {"status": "FORMING_RANGE", "exchange": _exchange(bars), "symbol": _symbol(bars),
                "bars_in_range": len(range_bars), "bars_required": expected_range,
                "opening_range_high": None, "opening_range_low": None, "trigger": None}
    range_high = max(float(bar["high"]) for bar in range_bars)
    range_low = min(float(bar["low"]) for bar in range_bars)
    for bar in usable:
        if bar["_time"] < range_end:
            continue
        if float(bar["close"]) > range_high:
            return {"status": "TRIGGERED", "exchange": bar.get("exchange"), "symbol": bar.get("symbol"),
                    "opening_range_high": range_high, "opening_range_low": range_low,
                    "trigger": {"time": bar["_time"].isoformat(), "close": float(bar["close"]),
                                "volume": bar.get("volume")}}
    return {"status": "NO_BREAKOUT", "exchange": _exchange(bars), "symbol": _symbol(bars),
            "opening_range_high": range_high, "opening_range_low": range_low, "trigger": None}


def _exchange(bars):
    values = {bar.get("exchange") for bar in bars if bar.get("exchange")}
    return next(iter(values)) if len(values) == 1 else None


def _symbol(bars):
    values = {bar.get("symbol") for bar in bars if bar.get("symbol")}
    return next(iter(values)) if len(values) == 1 else None

#!/usr/bin/env python3
"""Deterministic long-only opening-range breakout evaluator for India cash bars."""
import datetime
import math


class OrbError(ValueError):
    pass


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _finite_price(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OrbError("%s must be numeric" % label)
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise OrbError("%s must be a finite positive number" % label)
    return number


def evaluate_orb(bars, now, opening_range_minutes=15, interval_minutes=5):
    """Evaluate a completed-candle ORB setup; malformed/incomplete range data fails closed."""
    if not isinstance(now, datetime.datetime):
        raise OrbError("now must be a datetime")
    if now.tzinfo is None or now.utcoffset() is None:
        raise OrbError("now must be timezone-aware")
    if (isinstance(opening_range_minutes, bool) or not isinstance(opening_range_minutes, int)
            or isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int)
            or opening_range_minutes <= 0 or interval_minutes <= 0
            or opening_range_minutes % interval_minutes):
        raise OrbError("opening range must be a positive multiple of the bar interval")
    if not isinstance(bars, (list, tuple)):
        raise OrbError("bars must be a list or tuple")

    local_now = now.astimezone(IST)
    day = local_now.date()
    open_dt = datetime.datetime.combine(day, datetime.time(9, 15), IST)
    range_end = open_dt + datetime.timedelta(minutes=opening_range_minutes)
    bar_delta = datetime.timedelta(minutes=interval_minutes)
    session_end = datetime.datetime.combine(day, datetime.time(15, 30), IST)

    usable = []
    seen_times = set()
    identities = set()
    for index, raw in enumerate(bars):
        if not isinstance(raw, dict):
            raise OrbError("bar %s must be an object" % index)
        try:
            stamp = datetime.datetime.fromisoformat(raw["timestamp"])
        except (KeyError, TypeError, ValueError):
            raise OrbError("bar %s has an invalid timestamp" % index)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise OrbError("bar timestamps must include a timezone")
        stamp = stamp.astimezone(IST)
        if stamp.date() != day or stamp < open_dt or stamp >= session_end:
            continue
        # Upstox candle timestamps identify the start of each interval.
        if stamp.second or stamp.microsecond or (stamp - open_dt).total_seconds() % bar_delta.total_seconds():
            raise OrbError("bar timestamp is not aligned to the configured session interval")
        if stamp + bar_delta > min(local_now, session_end):
            continue

        exchange = raw.get("exchange")
        symbol = raw.get("symbol")
        if exchange or symbol:
            identities.add((exchange, symbol))
        if stamp in seen_times:
            raise OrbError("duplicate completed candle timestamp: %s" % stamp.isoformat())
        seen_times.add(stamp)

        high = _finite_price(raw.get("high"), "bar high")
        low = _finite_price(raw.get("low"), "bar low")
        close = _finite_price(raw.get("close"), "bar close")
        if high < low or close > high or close < low:
            raise OrbError("invalid OHLC relationship at %s" % stamp.isoformat())
        if raw.get("open") is not None:
            opening = _finite_price(raw["open"], "bar open")
            if opening > high or opening < low:
                raise OrbError("bar open is outside high/low at %s" % stamp.isoformat())
        if raw.get("volume") is not None:
            volume = raw["volume"]
            if isinstance(volume, bool) or not isinstance(volume, int) or volume < 0:
                raise OrbError("bar volume must be a non-negative integer")
        bar = dict(raw)
        bar["_time"] = stamp
        bar["_high"] = high
        bar["_low"] = low
        bar["_close"] = close
        usable.append(bar)

    if len(identities) > 1:
        raise OrbError("ORB input contains mixed instrument identities")
    usable.sort(key=lambda item: item["_time"])

    expected_range = int(opening_range_minutes / interval_minutes)
    expected_range_times = {
        open_dt + index * bar_delta for index in range(expected_range)
    }
    range_bars = [bar for bar in usable if open_dt <= bar["_time"] < range_end]
    if local_now < range_end:
        return {"status": "FORMING_RANGE", "exchange": _exchange(bars), "symbol": _symbol(bars),
                "bars_in_range": len(range_bars), "bars_required": expected_range,
                "opening_range_high": None, "opening_range_low": None, "trigger": None}
    actual_range_times = {bar["_time"] for bar in range_bars}
    missing = expected_range_times - actual_range_times
    if missing:
        missing_text = ", ".join(item.isoformat() for item in sorted(missing))
        raise OrbError("opening range is incomplete; missing candle(s): %s" % missing_text)

    range_high = max(bar["_high"] for bar in range_bars)
    range_low = min(bar["_low"] for bar in range_bars)
    for bar in usable:
        if bar["_time"] < range_end:
            continue
        if bar["_close"] > range_high:
            return {"status": "TRIGGERED", "exchange": bar.get("exchange"), "symbol": bar.get("symbol"),
                    "opening_range_high": range_high, "opening_range_low": range_low,
                    "trigger": {"time": bar["_time"].isoformat(), "close": bar["_close"],
                                "volume": bar.get("volume")}}
    return {"status": "NO_BREAKOUT", "exchange": _exchange(bars), "symbol": _symbol(bars),
            "opening_range_high": range_high, "opening_range_low": range_low, "trigger": None}


def _exchange(bars):
    values = {bar.get("exchange") for bar in bars if isinstance(bar, dict) and bar.get("exchange")}
    return next(iter(values)) if len(values) == 1 else None


def _symbol(bars):
    values = {bar.get("symbol") for bar in bars if isinstance(bar, dict) and bar.get("symbol")}
    return next(iter(values)) if len(values) == 1 else None

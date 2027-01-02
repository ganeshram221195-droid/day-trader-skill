#!/usr/bin/env python3
"""Deterministic historical ORB + session-VWAP backtester. Research only; no orders."""
import datetime
import importlib.util
import math
import pathlib
from collections import defaultdict

_calendar_spec = importlib.util.spec_from_file_location(
    "market_calendar", pathlib.Path(__file__).resolve().with_name("market_calendar.py")
)
market_calendar = importlib.util.module_from_spec(_calendar_spec)
_calendar_spec.loader.exec_module(market_calendar)


class BacktestError(ValueError):
    pass


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _stamp(bar):
    try:
        raw_timestamp = bar["timestamp"]
        if not isinstance(raw_timestamp, str):
            raise ValueError("timestamp must be a string")
        value = datetime.datetime.fromisoformat(raw_timestamp)
    except (KeyError, TypeError, ValueError):
        raise BacktestError("Every candle needs an ISO timestamp string")
    if value.tzinfo is None or value.utcoffset() is None:
        raise BacktestError("Candle timestamps must include a valid timezone offset")
    return value.astimezone(IST)


def _finite_positive(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BacktestError("%s must be a JSON number" % label)
    try:
        result = float(value)
    except (OverflowError, TypeError, ValueError):
        raise BacktestError("%s must be numeric" % label)
    if not math.isfinite(result) or result <= 0:
        raise BacktestError("%s must be positive and finite" % label)
    return result


def _floor_tick(value, tick):
    return round(math.floor((value + 1e-12) / tick) * tick, 10)


def _ceil_tick(value, tick):
    return round(math.ceil((value - 1e-12) / tick) * tick, 10)


def _metrics(trades, starting_capital):
    pnls = [float(item["net_pnl_inr"]) for item in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    equity = peak = 0.0
    max_drawdown = 0.0
    losing_streak = current_streak = 0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
        if pnl < 0:
            current_streak += 1
            losing_streak = max(losing_streak, current_streak)
        else:
            current_streak = 0
    count = len(trades)
    return {
        "trade_count": count,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": count - len(wins) - len(losses),
        "win_rate_pct": round(100 * len(wins) / count, 2) if count else 0.0,
        "gross_profit_inr": round(gross_profit, 2),
        "gross_loss_inr": round(gross_loss, 2),
        "net_pnl_inr": round(sum(pnls), 2),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else "INF"),
        "max_drawdown_inr": round(max_drawdown, 2),
        "average_net_pnl_inr": round(sum(pnls) / count, 2) if count else 0.0,
        "expectancy_inr": round(sum(pnls) / count, 2) if count else 0.0,
        "average_r": round(sum(float(t["net_r"]) for t in trades) / count, 4) if count else 0.0,
        "max_consecutive_losses": losing_streak,
        "ending_capital_inr": round(starting_capital + sum(pnls), 2),
    }



def _breakdown(trades, field, starting_capital=0.0):
    grouped = defaultdict(list)
    for trade in trades:
        grouped[str(trade[field])].append(trade)
    return {
        key: _metrics(sorted(items, key=lambda item: (item["date"], item["signal_time"])),
                      starting_capital)
        for key, items in sorted(grouped.items())
    }


def _has_contiguous_bars(bars, start, end, delta):
    """Require every configured candle timestamp from start through end."""
    expected = start
    for bar in bars:
        stamp = bar["_stamp"]
        if stamp < start or stamp > end:
            continue
        if stamp != expected:
            return False
        expected += delta
    return expected == end + delta


def _first_vwap_confirmed_trigger(session, range_high, range_end):
    """Return the first completed breakout candle also closing above session VWAP."""
    cumulative_pv = 0.0
    cumulative_volume = 0
    breakout_without_vwap = False
    zero_volume_seen = False
    for bar in session:
        volume = bar.get("volume", 0)
        if volume == 0:
            zero_volume_seen = True
        else:
            typical_price = (float(bar["high"]) + float(bar["low"]) + float(bar["close"])) / 3.0
            cumulative_pv += typical_price * volume
            cumulative_volume += volume
        if bar["_stamp"] < range_end:
            continue
        if float(bar["close"]) > range_high:
            if zero_volume_seen:
                return None, True, breakout_without_vwap, None
            if cumulative_volume <= 0:
                breakout_without_vwap = True
                continue
            session_vwap = cumulative_pv / cumulative_volume
            if float(bar["close"]) > session_vwap:
                return bar, False, breakout_without_vwap, session_vwap
            breakout_without_vwap = True
    return None, False, breakout_without_vwap, None


def _candidate_sort_key(group_key, session, opening_range_minutes, interval_minutes):
    """Order portfolio candidates by actual signal time, not symbol name."""
    exchange, symbol, day = group_key
    session = sorted(session, key=lambda x: x["_stamp"])
    start = datetime.datetime.combine(day, datetime.time(9, 15), IST)
    range_end = start + datetime.timedelta(minutes=opening_range_minutes)
    delta = datetime.timedelta(minutes=interval_minutes)
    range_bars = [b for b in session if start <= b["_stamp"] < range_end and b["_stamp"] + delta <= range_end]
    required = opening_range_minutes // interval_minutes
    if len(range_bars) != required:
        return (datetime.datetime.max.replace(tzinfo=IST), exchange, symbol, day)
    range_high = max(b["high"] for b in range_bars)
    later = [b for b in session if b["_stamp"] >= range_end and
             b["_stamp"] + delta <= datetime.datetime.combine(day, datetime.time(15, 30), IST)]
    trigger, zero_volume_before_signal, _, _ = _first_vwap_confirmed_trigger(
        session, range_high, range_end
    )
    if zero_volume_before_signal:
        trigger = None
    return (trigger["_stamp"] if trigger else datetime.datetime.max.replace(tzinfo=IST),
            exchange, symbol, day)


def run_backtest(bars, *, capital_inr, max_loss_per_trade_inr,
                 tick_size, estimated_round_trip_cost_inr=0.0,
                 slippage_per_share_inr=0.0, risk_reward=2.0,
                 max_position_value_inr=None, max_portfolio_exposure_inr=None,
                 max_trades_per_day=2, max_daily_loss_inr=None,
                 opening_range_minutes=15, interval_minutes=5,
                 session_calendar=None):
    """Replay completed OHLC bars; one ORB trade per symbol/day at most.

    A candle touching both stop and target is conservatively exited at stop.
    Entry is the next candle open after a confirmed breakout close. The entry
    candle is included in stop/target evaluation; same-candle ambiguity is
    resolved conservatively with stop-first handling.
    """
    capital = _finite_positive(capital_inr, "capital_inr")
    risk_budget = _finite_positive(max_loss_per_trade_inr, "max_loss_per_trade_inr")
    if isinstance(tick_size, dict):
        ticks = {}
        for key, value in tick_size.items():
            if not isinstance(key, str) or not key.strip():
                raise BacktestError("Tick-size mapping keys must be non-empty strings")
            normalized_key = key.strip().upper()
            if normalized_key in ticks:
                raise BacktestError("Tick-size mapping contains duplicate normalized keys")
            ticks[normalized_key] = _finite_positive(value, "tick_size[%s]" % key)
    else:
        ticks = {"*": _finite_positive(tick_size, "tick_size")}
    rr = _finite_positive(risk_reward, "risk_reward")
    raw_costs = (estimated_round_trip_cost_inr, slippage_per_share_inr)
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           for value in raw_costs):
        raise BacktestError("Costs and slippage must be JSON numbers")
    try:
        fixed_cost, slip = (float(value) for value in raw_costs)
    except (OverflowError, TypeError, ValueError):
        raise BacktestError("Costs and slippage must be finite and non-negative")
    if not math.isfinite(fixed_cost) or fixed_cost < 0 or not math.isfinite(slip) or slip < 0:
        raise BacktestError("Costs and slippage must be finite and non-negative")
    if (isinstance(max_trades_per_day, bool) or not isinstance(max_trades_per_day, int)
            or max_trades_per_day <= 0):
        raise BacktestError("max_trades_per_day must be a positive integer (JSON integer required)")
    if (isinstance(opening_range_minutes, bool) or not isinstance(opening_range_minutes, int)
            or isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int)
            or opening_range_minutes <= 0 or interval_minutes <= 0
            or opening_range_minutes % interval_minutes or 375 % interval_minutes):
        raise BacktestError("Opening range and interval must be positive integers; opening range must be a multiple of interval")
    daily_loss_cap = None if max_daily_loss_inr is None else _finite_positive(max_daily_loss_inr, "max_daily_loss_inr")
    position_cap = capital
    if max_position_value_inr is not None:
        position_cap = min(position_cap, _finite_positive(max_position_value_inr, "max_position_value_inr"))
    if max_portfolio_exposure_inr is not None:
        # This backtest deliberately permits only one open portfolio position at a time.
        position_cap = min(position_cap, _finite_positive(
            max_portfolio_exposure_inr, "max_portfolio_exposure_inr"))
    grouped = defaultdict(list)
    skipped = []
    calendar_skips = set()
    zero_volume_candle_count = 0
    for raw in bars:
        if not isinstance(raw, dict):
            raise BacktestError("Candles must be objects")
        stamp = _stamp(raw)
        try:
            raw_prices = [raw[k] for k in ("open", "high", "low", "close")]
        except (KeyError, TypeError):
            raise BacktestError("Candles require numeric OHLC and volume")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               for value in raw_prices):
            raise BacktestError("Candle OHLC values must be JSON numbers")
        try:
            values = [float(value) for value in raw_prices]
        except (OverflowError, TypeError, ValueError):
            raise BacktestError("Candle OHLC values must be finite JSON numbers")
        if "volume" not in raw:
            raise BacktestError("Candles require numeric OHLC and volume")
        volume = raw["volume"]
        if (not all(math.isfinite(value) and value > 0 for value in values)
                or isinstance(volume, bool) or not isinstance(volume, int) or volume < 0):
            raise BacktestError("Candle has invalid OHLCV values; volume must be a non-negative integer")
        o, h, l, c = values
        if h < max(o, l, c) or l > min(o, h, c):
            raise BacktestError("Candle has invalid OHLCV values")
        if volume == 0:
            zero_volume_candle_count += 1
        raw_exchange = raw.get("exchange")
        raw_symbol = raw.get("symbol")
        if not isinstance(raw_exchange, str) or not isinstance(raw_symbol, str):
            raise BacktestError("Each candle requires string NSE/BSE exchange and symbol fields")
        exchange = raw_exchange.strip().upper()
        symbol = raw_symbol.strip().upper()
        if exchange not in ("NSE", "BSE") or not symbol:
            raise BacktestError("Each candle requires NSE/BSE exchange and symbol")
        day = stamp.date()
        try:
            exclusion = market_calendar.exclusion_reason(session_calendar, exchange, day)
        except market_calendar.MarketCalendarError as exc:
            raise BacktestError(str(exc))
        if exclusion:
            identity = (exchange, symbol, day.isoformat(), exclusion)
            if identity not in calendar_skips:
                skipped.append({"exchange": exchange, "symbol": symbol,
                                "date": day.isoformat(), "reason": exclusion})
                calendar_skips.add(identity)
            continue
        if stamp.time() < datetime.time(9, 15) or stamp.time() >= datetime.time(15, 30):
            continue
        session_open = datetime.datetime.combine(day, datetime.time(9, 15), IST)
        offset_seconds = (stamp - session_open).total_seconds()
        interval_seconds = interval_minutes * 60
        if (stamp.second != 0 or stamp.microsecond != 0
                or offset_seconds % interval_seconds != 0):
            raise BacktestError(
                "Candle timestamp is not aligned to the configured %d-minute session grid: %s"
                % (interval_minutes, stamp.isoformat())
            )
        item = dict(raw)
        item["_stamp"] = stamp
        grouped[(exchange, symbol, day)].append(item)

    trades = []
    by_day_count = defaultdict(int)
    by_day_pnl = defaultdict(float)
    by_day_last_exit = {}
    ordered_groups = sorted(
        grouped.items(),
        key=lambda pair: _candidate_sort_key(pair[0], pair[1], opening_range_minutes, interval_minutes),
    )
    for (exchange, symbol, day), session in ordered_groups:
        session.sort(key=lambda x: x["_stamp"])
        stamps = [item["_stamp"] for item in session]
        if len(stamps) != len(set(stamps)):
            raise BacktestError("Duplicate candle timestamp for %s:%s on %s"
                                % (exchange, symbol, day.isoformat()))
        for item in session:
            raw_isin = item.get("isin")
            if raw_isin is not None and (not isinstance(raw_isin, str) or not raw_isin.strip()):
                raise BacktestError("Candle ISIN must be a non-empty string when supplied")
        isins = {item.get("isin", "").strip().upper() if item.get("isin") is not None else ""
                 for item in session}
        if len(isins) > 1:
            raise BacktestError("Conflicting ISIN identities for %s:%s on %s"
                                % (exchange, symbol, day.isoformat()))
        if len(isins) == 1 and next(iter(isins), ""):
            isin = next(iter(isins))
            tick = ticks.get("%s:%s" % (exchange, isin))
            if tick is None:
                # Retain the generic backtester interface for isolated fixtures;
                # the imported-price gate supplies only exchange+ISIN keys.
                tick = ticks.get("%s:%s" % (exchange, symbol), ticks.get(symbol, ticks.get("*")))
        else:
            tick = ticks.get("%s:%s" % (exchange, symbol), ticks.get(symbol, ticks.get("*")))
        if tick is None:
            raise BacktestError("Missing verified tick size for %s:%s" % (exchange, symbol))
        start = datetime.datetime.combine(day, datetime.time(9, 15), IST)
        range_end = start + datetime.timedelta(minutes=opening_range_minutes)
        delta = datetime.timedelta(minutes=interval_minutes)
        range_bars = [b for b in session if start <= b["_stamp"] < range_end and b["_stamp"] + delta <= range_end]
        required = opening_range_minutes // interval_minutes
        if len(range_bars) != required:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "INCOMPLETE_OPENING_RANGE"})
            continue
        if any(int(bar.get("volume", 0)) == 0 for bar in range_bars):
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "ZERO_VOLUME_CANDLE_UNVERIFIED",
                            "detail": "OPENING_RANGE"})
            continue
        highs = [b["high"] for b in range_bars]
        lows = [b["low"] for b in range_bars]
        range_high, range_low = max(highs), min(lows)
        later = [b for b in session if b["_stamp"] >= range_end and b["_stamp"] + delta <= datetime.datetime.combine(day, datetime.time(15, 30), IST)]
        trigger, zero_volume_before_signal, breakout_without_vwap, trigger_vwap = (
            _first_vwap_confirmed_trigger(session, range_high, range_end)
        )
        if zero_volume_before_signal:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "ZERO_VOLUME_CANDLE_UNVERIFIED",
                            "detail": "PRE_SIGNAL_OR_SIGNAL"})
            continue
        if trigger is None:
            # A no-trade conclusion is only valid when the post-opening-range
            # session data is contiguous through the final regular-session bar.
            # Otherwise a missing candle could contain the first breakout.
            session_close = datetime.datetime.combine(day, datetime.time(15, 30), IST)
            final_expected_bar = session_close - delta
            if not _has_contiguous_bars(later, range_end, final_expected_bar, delta):
                skipped.append({
                    "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                    "reason": "INCOMPLETE_INTRADAY_DATA",
                    "detail": "CANNOT_CONFIRM_NO_SIGNAL_WITH_INCOMPLETE_SESSION",
                })
                continue
            if breakout_without_vwap:
                skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                                "reason": "NO_VWAP_CONFIRMATION"})
            continue
        trigger_index = next(
            i for i, bar in enumerate(later) if bar["_stamp"] == trigger["_stamp"]
        )
        if trigger_index + 1 >= len(later):
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "NO_POST_SIGNAL_ENTRY_CANDLE"})
            continue
        entry_bar = later[trigger_index + 1]
        entry_time = entry_bar["_stamp"]
        previous_exit = by_day_last_exit.get(day)
        if previous_exit is not None and entry_time <= previous_exit:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "PORTFOLIO_POSITION_ALREADY_OPEN"})
            continue
        if daily_loss_cap is not None and max(0.0, -by_day_pnl[day]) >= daily_loss_cap:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "DAILY_LOSS_LIMIT"})
            continue
        if by_day_count[day] >= int(max_trades_per_day):
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "DAILY_TRADE_LIMIT"})
            continue
        entry = _ceil_tick(float(entry_bar["open"]), tick)
        stop = _floor_tick(float(range_low), tick)
        price_risk = entry - stop
        if stop <= 0 or price_risk <= 0 or entry <= stop or fixed_cost >= risk_budget:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "INVALID_OR_UNFUNDABLE_RISK"})
            continue
        qty = min(math.floor((risk_budget - fixed_cost) / (price_risk + 2 * slip)),
                  math.floor(position_cap / entry))
        if qty < 1:
            skipped.append({"exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                            "reason": "INSUFFICIENT_RISK_OR_CAPITAL"})
            continue
        planned_risk = price_risk * qty + fixed_cost + 2 * slip * qty
        # Reserve the next candidate's full planned loss against the daily
        # realized P&L before allowing another entry. This reduces avoidable
        # daily-cap breaches, although stop gaps and execution overruns can
        # still exceed the estimate.
        if (daily_loss_cap is not None
                and by_day_pnl[day] - planned_risk < -daily_loss_cap):
            skipped.append({
                "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                "reason": "DAILY_LOSS_LIMIT_RISK_RESERVE",
                "planned_risk_inr": round(planned_risk, 2),
                "realized_daily_pnl_inr": round(by_day_pnl[day], 2),
                "daily_loss_cap_inr": daily_loss_cap,
            })
            continue
        target = _ceil_tick(entry + rr * price_risk, tick)
        exit_price = float(later[-1]["close"])
        exit_reason = "SESSION_CLOSE"
        exit_bar = later[-1]
        ambiguous = False
        zero_volume_exit_bar = None
        for bar in later[trigger_index + 1:]:
            if int(bar.get("volume", 0)) == 0:
                zero_volume_exit_bar = bar
                break
            hit_stop = float(bar["low"]) <= stop
            hit_target = float(bar["high"]) >= target
            if hit_stop or hit_target:
                exit_bar = bar
                if hit_stop:
                    # A stop-market exit cannot assume the stop price after a
                    # gap through the stop; use the candle open as the adverse
                    # executable reference when it opens below the stop.
                    if float(bar["open"]) < stop:
                        exit_price, exit_reason = float(bar["open"]), "STOP_GAP"
                    else:
                        exit_price, exit_reason = stop, "STOP"
                    ambiguous = hit_target
                else:
                    if float(bar["open"]) > target:
                        exit_price, exit_reason = float(bar["open"]), "TARGET_GAP"
                    else:
                        exit_price, exit_reason = target, "TARGET"
                break
        if zero_volume_exit_bar is not None:
            skipped.append({
                "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                "reason": "ZERO_VOLUME_CANDLE_UNVERIFIED",
                "detail": "ENTRY_OR_HOLDING_PERIOD",
                "timestamp": zero_volume_exit_bar["_stamp"].isoformat(),
            })
            continue
        # A missing candle before the trigger or during the holding period can
        # hide an earlier breakout/exit. Session-close exits also require the
        # final regular-session candle rather than silently using stale data.
        continuity_end = exit_bar["_stamp"]
        complete_through_exit = _has_contiguous_bars(
            later, range_end, continuity_end, delta
        )
        session_close = datetime.datetime.combine(day, datetime.time(15, 30), IST)
        final_expected_bar = session_close - delta
        if (not complete_through_exit
                or (exit_reason == "SESSION_CLOSE" and continuity_end != final_expected_bar)):
            skipped.append({
                "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                "reason": "INCOMPLETE_INTRADAY_DATA",
                "detail": "MISSING_OR_MISALIGNED_CANDLE_OR_EARLY_SESSION_END",
            })
            continue
        gross = (exit_price - entry) * qty
        costs = fixed_cost + 2 * slip * qty
        net = gross - costs
        trades.append({
            "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
            "signal_time": trigger["_stamp"].isoformat(), "signal_vwap": round(trigger_vwap, 6),
            "entry_time": entry_time.isoformat(), "exit_time": exit_bar["_stamp"].isoformat(),
            "entry": entry, "stop_loss": stop, "target": target, "exit": round(exit_price, 4),
            "quantity": qty, "exit_reason": exit_reason, "same_candle_stop_target_ambiguous": ambiguous,
            "gross_pnl_inr": round(gross, 2), "estimated_costs_inr": round(costs, 2),
            "net_pnl_inr": round(net, 2), "planned_risk_inr": round(planned_risk, 2),
            "risk_budget_exceeded": net < -risk_budget,
            "risk_budget_excess_inr": round(max(0.0, -net - risk_budget), 2),
            "net_r": round(net / planned_risk, 4) if planned_risk else 0.0,
            "execution": "HISTORICAL_SIMULATION_ONLY",
        })
        by_day_count[day] += 1
        by_day_pnl[day] += net
        by_day_last_exit[day] = exit_bar["_stamp"]
    trades.sort(key=lambda x: (x["date"], x["signal_time"], x["exchange"], x["symbol"]))
    return {
        "strategy": "ORB", "signal_confirmation": "CLOSE_ABOVE_OPENING_RANGE_AND_SESSION_VWAP",
        "interval_minutes": interval_minutes,
        "opening_range_minutes": opening_range_minutes,
        "ambiguity_policy": "STOP_FIRST", "trades": trades, "skipped": skipped,
        "data_quality": {
            "zero_volume_candle_count": zero_volume_candle_count,
            "zero_volume_policy": "CANDIDATE_REJECTED_WHEN_ZERO_VOLUME_AFFECTS_SIGNAL_OR_EXECUTION",
            "missing_interval_policy": "REJECT_CANDIDATE",
        },
        "risk_controls": {
            "daily_loss_cap_inr": daily_loss_cap,
            "next_trade_planned_risk_reserved": daily_loss_cap is not None,
            "daily_loss_cap_is_guaranteed": False,
            "warning": "Planned-risk reservation does not cap losses from stop gaps, slippage, partial fills or execution-cost overruns.",
        },
        "metrics": _metrics(trades, capital),
        "breakdowns": {
            "by_symbol": _breakdown(trades, "symbol"),
            "by_day": _breakdown(trades, "date"),
        },
        "disclaimer": "Historical simulation only; estimates do not guarantee fills, costs, or future results.",
    }

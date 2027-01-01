#!/usr/bin/env python3
"""Evaluate recorded ORB signals against subsequent completed candles; research only."""
import argparse
import datetime
import json
import math
import os
import pathlib
import sys
import tempfile

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class OutcomeError(ValueError):
    pass


def _stamp(value, label):
    if not isinstance(value, str):
        raise OutcomeError("%s must be an ISO timestamp string" % label)
    try:
        stamp = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise OutcomeError("%s must be an ISO timestamp" % label)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise OutcomeError("%s must include a timezone" % label)
    return stamp.astimezone(IST)


def _number(value, label, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OutcomeError("%s must be a JSON number" % label)
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise OutcomeError("%s must be a finite JSON number" % label)
    if not math.isfinite(number) or (positive and number <= 0):
        raise OutcomeError("%s must be finite%s" % (
            label, " and positive" if positive else ""))
    return number


def _floor_tick(value, tick):
    try:
        result = round(math.floor((value + 1e-12) / tick) * tick, 10)
    except (OverflowError, ValueError):
        raise OutcomeError("Price cannot be represented at the configured tick size")
    if not math.isfinite(result):
        raise OutcomeError("Price cannot be represented at the configured tick size")
    return result


def _ceil_tick(value, tick):
    try:
        result = round(math.ceil((value - 1e-12) / tick) * tick, 10)
    except (OverflowError, ValueError):
        raise OutcomeError("Price cannot be represented at the configured tick size")
    if not math.isfinite(result):
        raise OutcomeError("Price cannot be represented at the configured tick size")
    return result


def _load_json(path, label):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OutcomeError("Cannot read %s: %s" % (label, exc))


def load_candle_dataset(path):
    payload = _load_json(path, "candle dataset")
    rows = payload.get("candles") if isinstance(payload, dict) else payload
    interval = payload.get("interval_minutes") if isinstance(payload, dict) else None
    if interval is not None:
        if isinstance(interval, bool) or not isinstance(interval, int) or interval <= 0 or 375 % interval != 0:
            raise OutcomeError("Dataset interval_minutes must be a positive divisor of the 375-minute regular session")
    if not isinstance(rows, list):
        raise OutcomeError("Candle dataset must be a JSON array or an object with a candles array")
    parsed = []
    seen_candles = set()
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise OutcomeError("Candle %s must be an object" % index)
        stamp = _stamp(raw.get("timestamp"), "Candle timestamp")
        session_start = datetime.datetime.combine(stamp.date(), datetime.time(9, 15), IST)
        session_end = datetime.datetime.combine(stamp.date(), datetime.time(15, 30), IST)
        offset_seconds = (stamp - session_start).total_seconds()
        if (stamp < session_start or stamp >= session_end
                or stamp.second != 0 or stamp.microsecond != 0
                or (interval is not None and offset_seconds % (interval * 60) != 0)):
            raise OutcomeError("Candle %s timestamp is outside the regular-session interval grid" % index)
        raw_exchange, raw_symbol, raw_isin = raw.get("exchange"), raw.get("symbol"), raw.get("isin")
        if not isinstance(raw_exchange, str) or not isinstance(raw_symbol, str):
            raise OutcomeError("Every candle requires string exchange and symbol fields")
        exchange = raw_exchange.upper()
        symbol = raw_symbol.upper()
        isin = raw_isin.strip().upper() if isinstance(raw_isin, str) else ""
        if exchange not in ("NSE", "BSE") or not symbol:
            raise OutcomeError("Every candle requires NSE/BSE exchange and symbol")
        if len(isin) != 12 or not isin.startswith("IN") or not isin.isalnum():
            raise OutcomeError("Every candle requires a valid Indian ISIN")
        identity = (exchange, isin, stamp)
        if identity in seen_candles:
            raise OutcomeError("Duplicate candle timestamp for %s:%s: %s" % (
                exchange, isin, stamp.isoformat()))
        seen_candles.add(identity)
        raw_prices = [raw.get(key) for key in ("open", "high", "low", "close")]
        volume = raw.get("volume", 0)
        if (any(isinstance(value, bool) or not isinstance(value, (int, float))
                for value in raw_prices)
                or isinstance(volume, bool) or not isinstance(volume, (int, float))):
            raise OutcomeError("Candle %s requires numeric OHLCV values" % index)
        try:
            o, h, low, close = [float(value) for value in raw_prices]
            volume_number = float(volume)
        except (OverflowError, ValueError):
            raise OutcomeError("Candle %s has non-finite or oversized OHLCV values" % index)
        if (not all(math.isfinite(x) and x > 0 for x in (o, h, low, close))
                or not math.isfinite(volume_number) or volume_number < 0
                or not volume_number.is_integer()
                or h < max(o, low, close) or low > min(o, h, close)):
            raise OutcomeError("Candle %s has invalid OHLCV values" % index)
        parsed.append({"timestamp": stamp, "exchange": exchange, "symbol": symbol,
                       "isin": isin, "open": o, "high": h, "low": low, "close": close})
    return parsed, interval


def load_candles(path):
    """Compatibility helper returning only parsed candle rows."""
    return load_candle_dataset(path)[0]


def load_journal(path):
    try:
        lines = pathlib.Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise OutcomeError("Cannot read signal journal: %s" % exc)
    records = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise OutcomeError("Invalid journal JSON on line %s: %s" % (number, exc))
        if not isinstance(item, dict):
            raise OutcomeError("Journal line %s must be an object" % number)
        records.append(item)
    return records


def evaluate_signal(signal, candles, tick_sizes, risk_reward=2.0, interval_minutes=None):
    status = str(signal.get("signal_status") or "").upper()
    base = {"dedupe_key": signal.get("dedupe_key"), "exchange": signal.get("exchange"),
            "symbol": signal.get("symbol"), "signal_status": status,
            "signal_candle_timestamp": signal.get("candle_timestamp")}
    if status != "TRIGGERED":
        return dict(base, outcome_status="NOT_TRIGGERED")
    exchange, symbol = str(signal.get("exchange") or "").upper(), str(signal.get("symbol") or "").upper()
    isin = str(signal.get("isin") or "").strip().upper()
    if exchange not in ("NSE", "BSE") or not symbol:
        return dict(base, outcome_status="CONFIG_REQUIRED", reason="INVALID_LISTING_IDENTITY")
    if len(isin) != 12 or not isin.startswith("IN") or not isin.isalnum():
        return dict(base, outcome_status="CONFIG_REQUIRED", reason="MISSING_OR_INVALID_STABLE_ISIN")
    base["isin"] = isin
    signal_time = _stamp(signal.get("candle_timestamp"), "Signal candle timestamp")
    session_start = datetime.datetime.combine(signal_time.date(), datetime.time(9, 15), IST)
    session_end = datetime.datetime.combine(signal_time.date(), datetime.time(15, 30), IST)
    if (signal_time < session_start or signal_time >= session_end
            or signal_time.second != 0 or signal_time.microsecond != 0
            or (interval_minutes is not None
                and (isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int)
                     or interval_minutes <= 0 or 375 % interval_minutes != 0
                     or (signal_time - session_start).total_seconds()
                     % (interval_minutes * 60) != 0))):
        return dict(base, outcome_status="INVALID_SIGNAL_TIMESTAMP",
                    reason="SIGNAL_CANDLE_OUTSIDE_SESSION_INTERVAL_GRID")
    trigger = signal.get("trigger") or {}
    if not isinstance(trigger, dict):
        raise OutcomeError("Triggered signal requires a trigger object")
    entry_close = _number(trigger.get("close"), "Trigger close", positive=True)
    range_low = _number(signal.get("opening_range_low"), "Opening range low", positive=True)
    tick = tick_sizes.get("%s:%s" % (exchange, isin))
    if tick is None:
        return dict(base, outcome_status="CONFIG_REQUIRED", reason="MISSING_VERIFIED_TICK_SIZE")
    tick = _number(tick, "Tick size", positive=True)
    entry = _ceil_tick(entry_close, tick)
    stop = _floor_tick(range_low, tick)
    if stop <= 0 or entry <= stop:
        return dict(base, outcome_status="INVALID_LEVELS", entry=entry, stop_loss=stop)
    target = _ceil_tick(entry + risk_reward * (entry - stop), tick)
    day = signal_time.date()
    later = []
    for raw_bar in candles:
        bar_time = raw_bar.get("timestamp")
        if not isinstance(bar_time, datetime.datetime):
            bar_time = _stamp(bar_time, "Candle timestamp")
        if (str(raw_bar.get("exchange") or "").upper() != exchange
                or str(raw_bar.get("isin") or "").strip().upper() != isin
                or str(raw_bar.get("symbol") or "").upper() != symbol
                or bar_time.date() != day or bar_time <= signal_time
                or not (datetime.time(9, 15) <= bar_time.time() < datetime.time(15, 30))):
            continue
        later.append(dict(raw_bar, timestamp=bar_time))
    later.sort(key=lambda bar: bar["timestamp"])
    if not later:
        return dict(base, outcome_status="NO_POST_SIGNAL_CANDLES", entry=entry,
                    stop_loss=stop, target=target)
    exit_bar = later[-1]
    exit_price, exit_reason, ambiguous = exit_bar["close"], "SESSION_CLOSE", False
    for bar in later:
        hit_stop, hit_target = bar["low"] <= stop, bar["high"] >= target
        if hit_stop or hit_target:
            exit_bar = bar
            if hit_stop:
                exit_price, exit_reason, ambiguous = stop, "STOP", hit_target
            else:
                exit_price, exit_reason = target, "TARGET"
            break
    if interval_minutes is not None:
        held_bars = [bar for bar in later
                     if bar["timestamp"] <= exit_bar["timestamp"]]
        expected_next = signal_time + datetime.timedelta(minutes=interval_minutes)
        for bar in held_bars:
            actual_time = bar["timestamp"]
            if actual_time != expected_next:
                return dict(base, outcome_status="INCOMPLETE_SESSION_DATA",
                            reason="MISSING_OR_MISALIGNED_INTRADAY_CANDLE",
                            expected_candle_timestamp=expected_next.isoformat(),
                            actual_candle_timestamp=actual_time.isoformat(),
                            entry=entry, stop_loss=stop, target=target,
                            candles_after_signal=len(later))
            expected_next = actual_time + datetime.timedelta(minutes=interval_minutes)
    if exit_reason == "SESSION_CLOSE" and interval_minutes is not None:
        expected_last_start = datetime.datetime.combine(
            day, datetime.time(15, 30), tzinfo=signal_time.tzinfo
        ) - datetime.timedelta(minutes=interval_minutes)
        if exit_bar["timestamp"] < expected_last_start:
            return dict(base, outcome_status="INCOMPLETE_SESSION_DATA",
                        reason="LAST_CANDLE_BEFORE_EXPECTED_SESSION_FINAL_BAR",
                        last_candle_timestamp=exit_bar["timestamp"].isoformat(),
                        expected_final_candle_timestamp=expected_last_start.isoformat(),
                        entry=entry, stop_loss=stop, target=target,
                        candles_after_signal=len(later))
    risk_per_share = entry - stop
    # Excursions are measured only through the exit candle; later prices were
    # not available while the hypothetical position was open.
    held_bars = [bar for bar in later if bar["timestamp"] <= exit_bar["timestamp"]]
    max_high = max(bar["high"] for bar in held_bars)
    min_low = min(bar["low"] for bar in held_bars)
    return dict(base, outcome_status="EVALUATED", entry_assumption="TRIGGER_CANDLE_CLOSE",
                entry=entry, stop_loss=stop, target=target, exit=round(exit_price, 4),
                exit_reason=exit_reason, exit_timestamp=exit_bar["timestamp"].isoformat(),
                same_candle_stop_target_ambiguous=ambiguous,
                max_favourable_excursion_per_share=round(max(0.0, max_high - entry), 4),
                max_adverse_excursion_per_share=round(max(0.0, entry - min_low), 4),
                realised_price_move_per_share=round(exit_price - entry, 4),
                realised_r=round((exit_price - entry) / risk_per_share, 4),
                candles_after_signal=len(later),
                ambiguity_policy="STOP_FIRST")


def evaluate_journal(journal, candles, tick_sizes, risk_reward=2.0, interval_minutes=None):
    outcomes = [evaluate_signal(item, candles, tick_sizes, risk_reward, interval_minutes) for item in journal]
    counts = {}
    for item in outcomes:
        key = item["outcome_status"]
        counts[key] = counts.get(key, 0) + 1
    evaluated = [item for item in outcomes if item["outcome_status"] == "EVALUATED"]
    returns_r = [item["realised_r"] for item in evaluated]
    wins = sum(value > 0 for value in returns_r)
    losses = sum(value < 0 for value in returns_r)
    total_r = sum(returns_r)
    aggregate = {
        "evaluated_trades": len(evaluated),
        "wins": wins,
        "losses": losses,
        "breakeven": len(returns_r) - wins - losses,
        "win_rate_pct": round(100.0 * wins / len(returns_r), 2) if returns_r else None,
        "average_realised_r": round(total_r / len(returns_r), 4) if returns_r else None,
        "total_realised_r": round(total_r, 4),
        "average_mfe_per_share": round(sum(item["max_favourable_excursion_per_share"] for item in evaluated) / len(evaluated), 4) if evaluated else None,
        "average_mae_per_share": round(sum(item["max_adverse_excursion_per_share"] for item in evaluated) / len(evaluated), 4) if evaluated else None,
        "stop_exits": sum(item["exit_reason"] == "STOP" for item in evaluated),
        "target_exits": sum(item["exit_reason"] == "TARGET" for item in evaluated),
        "session_close_exits": sum(item["exit_reason"] == "SESSION_CLOSE" for item in evaluated),
        "ambiguous_stop_target": sum(item["same_candle_stop_target_ambiguous"] for item in evaluated),
    }
    return {"strategy": "ORB", "research_only": True, "live_trading_enabled": False,
            "entry_assumption": "Trigger candle close rounded up to verified tick",
            "exit_policy": "First subsequent completed candle touching stop or target; stop first if both touched; otherwise final session candle close",
            "risk_reward": risk_reward, "summary": counts, "evaluated_count": len(evaluated),
            "performance": aggregate,
            "outcomes": outcomes,
            "warning": "Hypothetical candle-based outcomes, not executable fills. No fees, slippage, liquidity or intrabar path are inferred."}



def _write_json_atomic(path, payload):
    """Write a complete JSON report atomically in the destination directory."""
    target = pathlib.Path(path)
    serialized = json.dumps(payload, indent=2, allow_nan=False) + "\n"
    temporary_path = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_path = tempfile.mkstemp(
            prefix=".%s." % target.name, suffix=".tmp", dir=str(target.parent)
        )
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        # Publish atomically without replacing an earlier evidence report.
        os.link(temporary_path, target)
        os.unlink(temporary_path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate saved ORB signals using subsequent candles")
    parser.add_argument("--journal", default="trader-india/signal_journal.jsonl")
    parser.add_argument("--candles", required=True, help="JSON array of completed OHLCV candles")
    parser.add_argument("--config", default="trader-india/india_config.json")
    parser.add_argument("--risk-reward", type=float, default=2.0)
    parser.add_argument("--out", default="reports/orb-signal-outcomes.json")
    args = parser.parse_args(argv)
    try:
        if not math.isfinite(args.risk_reward) or args.risk_reward <= 0:
            raise OutcomeError("risk-reward must be positive and finite")
        target = pathlib.Path(args.out)
        protected_inputs = (args.journal, args.candles, args.config)
        if target.resolve() in {pathlib.Path(item).resolve() for item in protected_inputs}:
            raise OutcomeError("Output path must not overwrite an input file")
        if target.exists() or target.is_symlink():
            raise OutcomeError("Output path already exists; refusing to overwrite outcome report")
        config = _load_json(args.config, "config")
        if not isinstance(config, dict):
            raise OutcomeError("Config must be a JSON object")
        if config.get("paper") is not True or config.get("live_trading_enabled") is not False:
            raise OutcomeError("Outcome evaluation requires paper=true and live_trading_enabled=false")
        tick_sizes = config.get("instrument_tick_sizes", {})
        if not isinstance(tick_sizes, dict):
            raise OutcomeError("instrument_tick_sizes must be an object")
        candles, interval_minutes = load_candle_dataset(args.candles)
        result = evaluate_journal(load_journal(args.journal), candles,
                                  tick_sizes, args.risk_reward, interval_minutes)
        _write_json_atomic(target, result)
        print(json.dumps({"out": str(target), "summary": result["summary"]}, indent=2))
        return 0
    except (OSError, ValueError, OutcomeError) as exc:
        print("evaluate_signal_outcomes.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

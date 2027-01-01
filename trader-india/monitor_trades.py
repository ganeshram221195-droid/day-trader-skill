#!/usr/bin/env python3
"""Read-only monitor for manually opened paper trades. Never sends orders."""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
spec = importlib.util.spec_from_file_location("upstox_data", HERE / "upstox_data.py")
upstox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstox)
_ledger_spec = importlib.util.spec_from_file_location("paper_ledger", HERE / "paper_ledger.py")
paper_ledger = importlib.util.module_from_spec(_ledger_spec)
_ledger_spec.loader.exec_module(paper_ledger)


class MonitorError(ValueError):
    pass


def _price_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MonitorError("%s must be a JSON number" % label)
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise MonitorError("%s must be a finite JSON number" % label)
    if not math.isfinite(number):
        raise MonitorError("%s must be finite" % label)
    return number


def evaluate_trade(trade, candle):
    """Report price-level touches; never infer which level traded first."""
    if not isinstance(trade, dict) or not isinstance(candle, dict):
        raise MonitorError("Trade and candle must be objects")
    try:
        stop = _price_number(trade["stop_loss"], "Trade stop-loss")
        target = _price_number(trade["target"], "Trade target")
        low = _price_number(candle["low"], "Candle low")
        high = _price_number(candle["high"], "Candle high")
        stamp = datetime.datetime.fromisoformat(candle["timestamp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise MonitorError("Trade or candle is missing valid stop, target, OHLC or timestamp: %s" % exc)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise MonitorError("Candle timestamp must include a timezone")
    if not (0 < stop < target and 0 < low <= high):
        raise MonitorError("Invalid long-trade stop/target or candle range")
    stop_touched = low <= stop
    target_touched = high >= target
    if stop_touched and target_touched:
        status = "BOTH_LEVELS_TOUCHED_AMBIGUOUS"
    elif stop_touched:
        status = "STOP_TOUCHED"
    elif target_touched:
        status = "TARGET_TOUCHED"
    else:
        status = "IN_RANGE"
    return {
        "trade_id": trade.get("trade_id"),
        "exchange": trade.get("exchange"),
        "symbol": trade.get("symbol"),
        "isin": trade.get("isin"),
        "status": status,
        "candle_timestamp": stamp.isoformat(),
        "candle_low": low,
        "candle_high": high,
        "stop_loss": stop,
        "target": target,
        "action_required": status != "IN_RANGE",
        "execution": "MANUAL_ONLY",
    }


def monitor_open_trades(ledger, registry, interval=1, now=None):
    if isinstance(interval, bool) or not isinstance(interval, int) or interval not in (1, 2, 3, 5, 10, 15):
        raise MonitorError("Interval must be one of 1, 2, 3, 5, 10 or 15 minutes")
    try:
        paper_ledger.validate_ledger_document(ledger)
    except paper_ledger.PaperLedgerError as exc:
        raise MonitorError(str(exc))
    if any(trade.get("status") not in ("OPEN", "CLOSED") for trade in ledger["trades"]):
        raise MonitorError("Paper ledger contains an unsupported trade status")
    if not isinstance(registry, list):
        raise MonitorError("Instrument registry must be a JSON array")
    index = {}
    by_isin = {}
    for row in registry:
        if not isinstance(row, dict):
            raise MonitorError("Instrument registry contains a malformed row")
        exchange = str(row.get("exchange", "")).upper()
        symbol = str(row.get("symbol", "")).strip().upper()
        if not symbol:
            raise MonitorError("Instrument registry row is missing its symbol")
        if exchange not in ("NSE", "BSE"):
            raise MonitorError("Instrument registry row has an unsupported exchange")
        if row.get("instrument_key_verified") is not True:
            raise MonitorError("Instrument key is not explicitly verified for %s:%s" % (exchange, symbol))
        try:
            key = upstox._instrument_key(row.get("instrument_key"), exchange)
        except upstox.UpstoxDataError as exc:
            raise MonitorError("Invalid verified instrument key for %s:%s: %s" % (exchange, symbol, exc))
        isin = key.split("|", 1)[1].upper()
        if len(isin) != 12 or not isin.startswith("IN") or not isin.isalnum():
            raise MonitorError("Verified instrument key does not contain a valid Indian ISIN for %s:%s" % (exchange, symbol))
        declared_isin = row.get("isin")
        if declared_isin is not None and (
                not isinstance(declared_isin, str)
                or declared_isin.strip().upper() != isin):
            raise MonitorError("Registry ISIN does not match verified instrument key for %s:%s" % (exchange, symbol))
        identity = (exchange, symbol)
        if identity in index:
            raise MonitorError("Duplicate instrument registry identity: %s:%s" % identity)
        index[identity] = dict(row, instrument_key=key, exchange=exchange,
                               symbol=symbol, isin=isin)
        isin_identity = (exchange, isin)
        if isin_identity in by_isin:
            raise MonitorError("Duplicate instrument registry ISIN: %s:%s" % isin_identity)
        by_isin[isin_identity] = index[identity]
    current_time = now if now is not None else datetime.datetime.now(IST)
    if (not isinstance(current_time, datetime.datetime)
            or current_time.tzinfo is None or current_time.utcoffset() is None):
        raise MonitorError("Monitor current time must include a timezone-aware datetime")
    now_ist = current_time.astimezone(IST)
    alerts, errors = [], []
    for trade in ledger.get("trades", []):
        if trade.get("status") != "OPEN":
            continue
        identity = (str(trade.get("exchange", "")).upper(), str(trade.get("symbol", "")).upper())
        raw_isin = trade.get("isin")
        if raw_isin is not None:
            if (not isinstance(raw_isin, str) or len(raw_isin.strip()) != 12
                    or not raw_isin.strip().upper().startswith("IN")
                    or not raw_isin.strip().isalnum()):
                errors.append({"trade_id": trade.get("trade_id"),
                               "error": "Paper trade has an invalid ISIN identity"})
                continue
            row = by_isin.get((identity[0], raw_isin.strip().upper()))
        else:
            # Legacy paper-ledger rows without ISIN retain symbol-based lookup.
            row = index.get(identity)
        if not row:
            errors.append({"trade_id": trade.get("trade_id"), "error": "No verified instrument mapping for %s:%s" % identity})
            continue
        try:
            bars = upstox.fetch_intraday_candles(row["instrument_key"], identity[0], interval)
            session_bars = []
            for bar in bars:
                stamp = datetime.datetime.fromisoformat(bar["timestamp"])
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    raise MonitorError("Candle timestamp must include a timezone")
                local = stamp.astimezone(IST)
                if local.date() == now_ist.date() and datetime.time(9, 15) <= local.time().replace(tzinfo=None) < datetime.time(15, 30):
                    session_bars.append(bar)
            if not session_bars:
                raise MonitorError("No current-session candles available")
            seen_timestamps = set()
            for bar in session_bars:
                try:
                    stamp = datetime.datetime.fromisoformat(bar["timestamp"])
                except (KeyError, TypeError, ValueError):
                    raise MonitorError("Current-session candle has an invalid timestamp")
                normalized_stamp = stamp.astimezone(datetime.timezone.utc)
                if normalized_stamp in seen_timestamps:
                    raise MonitorError("Duplicate current-session candle timestamp")
                seen_timestamps.add(normalized_stamp)
            # Walk candles chronologically. A later recovery must not hide an
            # earlier stop/target touch. If both levels trade in one candle,
            # the available OHLC data cannot establish which happened first.
            opened_at_raw = trade.get("opened_at")
            if not opened_at_raw:
                raise MonitorError(
                    "Trade has no recorded opened_at timestamp; re-log the manual entry before monitoring"
                )
            try:
                opened_at = datetime.datetime.fromisoformat(opened_at_raw)
            except (TypeError, ValueError):
                raise MonitorError("Trade opened_at timestamp is invalid")
            if opened_at.tzinfo is None or opened_at.utcoffset() is None:
                raise MonitorError("Trade opened_at timestamp must include a timezone")
            if opened_at.astimezone(IST).date() != now_ist.date():
                raise MonitorError(
                    "Trade entry is from a different trading day; reconcile or close it manually before monitoring"
                )
            # Candle timestamps identify the interval start. Include a candle
            # that overlaps the manual entry time: dropping it would miss a
            # stop/target touch that happened after entry. OHLC cannot tell
            # whether a touch in that partially pre-entry candle happened
            # before or after the fill, so surface it as ambiguous.
            eligible_bars = []
            for bar in session_bars:
                bar_start = datetime.datetime.fromisoformat(bar["timestamp"])
                bar_end = bar_start + datetime.timedelta(minutes=interval)
                if bar_end > opened_at:
                    eligible_bars.append((bar, bar_start, bar_end))
            if not eligible_bars:
                raise MonitorError("No candles overlap or follow the recorded trade entry time")
            ordered_bars = sorted(eligible_bars, key=lambda item: item[1])
            session_start = datetime.datetime.combine(
                now_ist.date(), datetime.time(9, 15), IST
            )
            elapsed = (opened_at.astimezone(IST) - session_start).total_seconds()
            if elapsed < 0 or elapsed >= 375 * 60:
                raise MonitorError("Trade entry time is outside the regular cash-market session")
            expected_first_start = session_start + datetime.timedelta(
                seconds=(int(elapsed) // (interval * 60)) * interval * 60
            )
            if ordered_bars[0][1] != expected_first_start:
                raise MonitorError(
                    "Missing entry-overlap candle; cannot safely monitor price touches"
                )
            delta = datetime.timedelta(minutes=interval)
            for previous, current in zip(ordered_bars, ordered_bars[1:]):
                if current[1] - previous[1] != delta:
                    raise MonitorError(
                        "Missing candle during open-trade monitoring; cannot rule out an earlier stop/target touch"
                    )
            latest_bar_start = ordered_bars[-1][1].astimezone(IST)
            latest_bar_end = latest_bar_start + delta
            if latest_bar_start > now_ist:
                raise MonitorError("Latest market candle is timestamped in the future")
            market_close = datetime.datetime.combine(
                now_ist.date(), datetime.time(15, 30), IST
            )
            if now_ist < market_close and now_ist - latest_bar_end > datetime.timedelta(minutes=2):
                raise MonitorError(
                    "Market data is stale; latest candle ended more than 2 minutes ago"
                )
            if now_ist >= market_close and latest_bar_end < market_close:
                raise MonitorError(
                    "Completed-session market data is incomplete; latest candle does not end at 15:30"
                )
            first_touch = None
            for bar, bar_start, bar_end in ordered_bars:
                candidate = evaluate_trade(trade, bar)
                overlaps_entry = bar_start < opened_at < bar_end
                if overlaps_entry and candidate["action_required"]:
                    candidate["possible_touch_status"] = candidate["status"]
                    candidate["status"] = "ENTRY_CANDLE_TOUCH_AMBIGUOUS"
                    candidate["note"] = (
                        "The candle overlaps the manual entry time; OHLC data cannot establish "
                        "whether the stop/target touch occurred before or after the fill."
                    )
                    first_touch = candidate
                    break
                if candidate["action_required"]:
                    first_touch = candidate
                    break
            if first_touch is not None:
                alerts.append(first_touch)
            else:
                alerts.append(evaluate_trade(trade, ordered_bars[-1][0]))
        except (upstox.UpstoxDataError, MonitorError) as exc:
            errors.append({"trade_id": trade.get("trade_id"), "error": str(exc)})
    return {
        "provider": "upstox_read_only",
        "checked_at": now_ist.isoformat(),
        "alerts": alerts,
        "errors": errors,
        "note": "Price-level alerts only. A candle touching both stop and target is ambiguous. Verify live prices and manage any exit manually; no orders are placed.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Monitor open manual paper trades using read-only Upstox candles")
    parser.add_argument("--ledger", default=str(HERE / "paper_ledger.json"))
    parser.add_argument("--registry", default=str(HERE / "instruments.nifty50.json"))
    parser.add_argument("--interval", type=int, choices=(1, 2, 3, 5, 10, 15), default=1)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        ledger = json.loads(pathlib.Path(args.ledger).read_text(encoding="utf-8"))
        registry = json.loads(pathlib.Path(args.registry).read_text(encoding="utf-8"))
        if not isinstance(ledger, dict) or not isinstance(ledger.get("trades"), list):
            raise MonitorError("Ledger must contain a trades array")
        if not isinstance(registry, list):
            raise MonitorError("Instrument registry must be a JSON array")
        report = monitor_open_trades(ledger, registry, args.interval)
        rendered = json.dumps(report, indent=2)
        if args.out:
            target = pathlib.Path(args.out)
            inputs = (pathlib.Path(args.ledger), pathlib.Path(args.registry))
            if any(target.resolve() == source.resolve() for source in inputs):
                raise MonitorError("Output path must differ from ledger and registry inputs")
            if target.exists() or target.is_symlink():
                raise MonitorError("Output path already exists; refusing to overwrite monitor report")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        print(rendered)
        return 1 if report["errors"] else 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print("monitor_trades.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

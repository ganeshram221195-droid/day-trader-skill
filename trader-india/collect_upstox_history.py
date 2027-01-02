#!/usr/bin/env python3
"""Collect private, read-only Upstox historical candles for verified instruments."""
import argparse
import datetime
import importlib.util
import json
import math
import os
import pathlib
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("upstox_data", HERE / "upstox_data.py")
upstox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstox)


def month_chunks(start, end):
    """Yield inclusive calendar-month chunks."""
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            next_month = datetime.date(cursor.year + 1, 1, 1)
        else:
            next_month = datetime.date(cursor.year, cursor.month + 1, 1)
        chunk_end = min(end, next_month - datetime.timedelta(days=1))
        yield cursor, chunk_end
        cursor = chunk_end + datetime.timedelta(days=1)


def load_inputs(registry_path, config_path, exchange="NSE", limit=None):
    try:
        registry = json.loads(pathlib.Path(registry_path).read_text(encoding="utf-8"))
        config = json.loads(pathlib.Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise upstox.UpstoxDataError("Cannot read registry/config JSON: %s" % exc)
    if not isinstance(exchange, str):
        raise upstox.UpstoxDataError("Exchange must be NSE or BSE")
    exchange = exchange.strip().upper()
    if exchange not in ("NSE", "BSE"):
        raise upstox.UpstoxDataError("Exchange must be NSE or BSE")
    if not isinstance(config, dict) or config.get("paper") is not True or config.get("live_trading_enabled") is not False:
        raise upstox.UpstoxDataError("Collection requires paper=true and live_trading_enabled=false")
    if not isinstance(registry, list):
        raise upstox.UpstoxDataError("Instrument registry must be a JSON array")
    rows, seen, seen_isins = [], set(), set()
    exchange_rows = []
    for row in registry:
        if not isinstance(row, dict):
            raise upstox.UpstoxDataError("Every instrument registry entry must be an object")
        row_exchange = row.get("exchange")
        if not isinstance(row_exchange, str):
            raise upstox.UpstoxDataError("Registry exchange must be a string")
        if row_exchange.strip().upper() == exchange:
            exchange_rows.append(row)
    if not exchange_rows:
        raise upstox.UpstoxDataError("Registry contains no %s instruments" % exchange)
    for row in exchange_rows:
        symbol_value = row.get("symbol")
        if not isinstance(symbol_value, str):
            raise upstox.UpstoxDataError("Registry symbol must be a string")
        symbol = symbol_value.strip().upper()
        if not symbol:
            raise upstox.UpstoxDataError("%s registry row is missing its symbol" % exchange)
        if symbol in seen:
            raise upstox.UpstoxDataError("Duplicate registry symbol: %s" % symbol)
        seen.add(symbol)
        if row.get("instrument_key_verified") is not True:
            raise upstox.UpstoxDataError("Unverified instrument key for %s:%s" % (exchange, symbol))
        key = upstox._instrument_key(row.get("instrument_key"), exchange)
        isin_value = row.get("isin")
        if isin_value is not None and (
                not isinstance(isin_value, str) or not isin_value.strip()):
            raise upstox.UpstoxDataError("Registry ISIN must be a non-empty string when supplied")
        key_isin = key.split("|", 1)[1].strip().upper()
        if len(key_isin) != 12 or not key_isin.startswith("IN") or not key_isin.isalnum():
            raise upstox.UpstoxDataError("Verified instrument key must contain a valid Indian ISIN")
        isin = isin_value.strip().upper() if isin_value is not None else key_isin
        if len(isin) != 12 or not isin.startswith("IN") or not isin.isalnum():
            raise upstox.UpstoxDataError("Registry ISIN must be a 12-character Indian ISIN")
        if isin != key_isin:
            raise upstox.UpstoxDataError("Registry ISIN does not match verified instrument key")
        isin_identity = (exchange, isin)
        if isin_identity in seen_isins:
            raise upstox.UpstoxDataError(
                "Duplicate registry exchange and ISIN: %s:%s" % isin_identity
            )
        seen_isins.add(isin_identity)
        rows.append({"exchange": exchange, "symbol": symbol, "instrument_key": key, "isin": isin})
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise upstox.UpstoxDataError("Symbol limit must be a positive integer")
        rows = rows[:limit]
    return rows, config


def collect(rows, start, end, interval=5, pause_seconds=0.25):
    if (not isinstance(start, datetime.date) or isinstance(start, datetime.datetime)
            or not isinstance(end, datetime.date) or isinstance(end, datetime.datetime)
            or end < start):
        raise upstox.UpstoxDataError("Collection dates must be valid ordered date values")
    if (isinstance(interval, bool) or not isinstance(interval, int)
            or interval not in (1, 2, 3, 5, 10, 15) or 375 % interval != 0):
        raise upstox.UpstoxDataError(
            "Interval must divide the 375-minute regular session and be one of 1, 2, 3, 5, 10 or 15 minutes"
        )
    if (isinstance(pause_seconds, bool) or not isinstance(pause_seconds, (int, float))
            or not math.isfinite(pause_seconds) or pause_seconds < 0):
        raise upstox.UpstoxDataError("Pause seconds must be a finite non-negative number")
    if not isinstance(rows, list) or not rows:
        raise upstox.UpstoxDataError("Collector requires a non-empty instrument list")
    identities = set()
    for row in rows:
        if (not isinstance(row, dict) or not all(isinstance(row.get(key), str) and row[key].strip()
                for key in ("exchange", "symbol", "instrument_key", "isin"))):
            raise upstox.UpstoxDataError(
                "Every collector instrument must have string exchange, symbol, instrument_key and ISIN"
            )
        normalized_exchange = row["exchange"].strip().upper()
        normalized_symbol = row["symbol"].strip().upper()
        normalized_isin = row["isin"].strip().upper()
        normalized_key = upstox._instrument_key(row["instrument_key"], normalized_exchange)
        if normalized_exchange not in ("NSE", "BSE"):
            raise upstox.UpstoxDataError("Collector instrument exchange must be NSE or BSE")
        if (len(normalized_isin) != 12 or not normalized_isin.startswith("IN")
                or not normalized_isin.isalnum()
                or normalized_key.split("|", 1)[1].strip().upper() != normalized_isin):
            raise upstox.UpstoxDataError(
                "Collector instrument ISIN must be valid and match its verified instrument key"
            )
        identity = (normalized_exchange, normalized_isin)
        if identity in identities:
            raise upstox.UpstoxDataError("Duplicate collector exchange and ISIN: %s:%s" % identity)
        identities.add(identity)
        if (row["exchange"] != normalized_exchange or row["symbol"] != normalized_symbol
                or row["isin"] != normalized_isin or row["instrument_key"] != normalized_key):
            raise upstox.UpstoxDataError("Collector instrument identity fields must be canonical")
    candles, errors, seen = [], [], set()
    for row in rows:
        for chunk_start, chunk_end in month_chunks(start, end):
            try:
                fetched = upstox.fetch_historical_candles(
                    row["instrument_key"], row["exchange"],
                    chunk_start.isoformat(), chunk_end.isoformat(), interval
                )
                if not fetched:
                    raise upstox.UpstoxDataError(
                        "Provider returned no candles for %s in requested date chunk %s to %s"
                        % (row["symbol"], chunk_start.isoformat(), chunk_end.isoformat())
                    )
                for candle in fetched:
                    item = dict(candle)
                    # Never overwrite a conflicting provider identity silently.
                    provider_exchange = item.get("exchange")
                    if provider_exchange is not None and (
                            not isinstance(provider_exchange, str)
                            or provider_exchange.strip().upper() != row["exchange"]):
                        raise upstox.UpstoxDataError("Provider exchange identity mismatch for %s" % row["symbol"])
                    provider_key = item.get("instrument_key")
                    if provider_key is not None and (
                            not isinstance(provider_key, str)
                            or provider_key.strip() != row["instrument_key"]):
                        raise upstox.UpstoxDataError("Provider instrument key mismatch for %s" % row["symbol"])
                    provider_isin = item.get("isin")
                    if provider_isin is not None and (
                            not isinstance(provider_isin, str)
                            or not row.get("isin")
                            or provider_isin.strip().upper() != row["isin"]):
                        raise upstox.UpstoxDataError("Provider ISIN mismatch for %s" % row["symbol"])
                    item["symbol"] = row["symbol"]
                    item["exchange"] = row["exchange"]
                    # Preserve the verified registry identity on every candle so
                    # downstream audits can match historical observations to ISIN.
                    item["instrument_key"] = row["instrument_key"]
                    if row.get("isin"):
                        item["isin"] = row["isin"]
                    try:
                        stamp = datetime.datetime.fromisoformat(item["timestamp"])
                    except (KeyError, TypeError, ValueError):
                        raise upstox.UpstoxDataError("Invalid candle timestamp for %s" % row["symbol"])
                    if stamp.tzinfo is None or stamp.utcoffset() is None:
                        raise upstox.UpstoxDataError("Naive candle timestamp for %s" % row["symbol"])
                    local_stamp = stamp.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
                    local_day = local_stamp.date()
                    if local_day < chunk_start or local_day > chunk_end:
                        raise upstox.UpstoxDataError("Candle timestamp outside requested date chunk for %s" % row["symbol"])
                    session_start = datetime.datetime.combine(
                        local_day, datetime.time(9, 15), local_stamp.tzinfo
                    )
                    session_end = datetime.datetime.combine(
                        local_day, datetime.time(15, 30), local_stamp.tzinfo
                    )
                    offset_seconds = (local_stamp - session_start).total_seconds()
                    if (local_stamp < session_start or local_stamp >= session_end
                            or local_stamp.second != 0 or local_stamp.microsecond != 0
                            or offset_seconds % (interval * 60) != 0):
                        raise upstox.UpstoxDataError(
                            "Candle timestamp outside the regular-session interval grid for %s"
                            % row["symbol"]
                        )
                    raw_values = [item[k] for k in ("open", "high", "low", "close")]
                    if any(isinstance(value, bool) or not isinstance(value, (int, float))
                           for value in raw_values):
                        raise upstox.UpstoxDataError("OHLC values must be numeric for %s" % row["symbol"])
                    values = [float(value) for value in raw_values]
                    raw_volume = item["volume"]
                    if isinstance(raw_volume, bool) or not isinstance(raw_volume, int):
                        raise upstox.UpstoxDataError("Volume must be a non-negative integer for %s" % row["symbol"])
                    volume = raw_volume
                    if (not all(math.isfinite(v) and v > 0 for v in values) or volume < 0 or
                            values[1] < max(values[0], values[2], values[3]) or
                            values[2] > min(values[0], values[1], values[3])):
                        raise upstox.UpstoxDataError("Invalid OHLCV values for %s" % row["symbol"])
                    item["timestamp"] = stamp.isoformat()
                    identity = (row["exchange"], row["isin"],
                                stamp.astimezone(datetime.timezone.utc).isoformat())
                    if identity in seen:
                        raise upstox.UpstoxDataError(
                            "Duplicate candle timestamp for %s at %s" %
                            (row["symbol"], stamp.isoformat())
                        )
                    seen.add(identity)
                    item["_sort_timestamp"] = stamp.astimezone(datetime.timezone.utc)
                    candles.append(item)
            except (upstox.UpstoxDataError, KeyError, TypeError, ValueError, OverflowError) as exc:
                errors.append({"exchange": row["exchange"], "symbol": row["symbol"],
                               "from": chunk_start.isoformat(), "to": chunk_end.isoformat(),
                               "error": str(exc)})
            if pause_seconds:
                time.sleep(pause_seconds)
    candles.sort(key=lambda item: (item["_sort_timestamp"], item["exchange"], item["symbol"]))
    for item in candles:
        del item["_sort_timestamp"]
    return candles, errors


def write_report_atomic(destination, report):
    """Write a complete JSON report atomically, preserving any old file on failure."""
    destination = pathlib.Path(destination)
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".%s." % destination.name, suffix=".tmp", dir=str(destination.parent)
    )
    try:
        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        descriptor = None  # Ownership transfers only after fdopen succeeds.
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        # Hard-link publication is atomic and fails if destination already exists.
        # The temporary file is in the destination directory, so it is on the same
        # filesystem. Never replace a previously collected research dataset.
        os.link(temporary_name, destination)
        os.unlink(temporary_name)
    except Exception:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def build_report(rows, candles, start, end, interval):
    return {
        "schema_version": 1,
        "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
        "provider": "Upstox historical candles",
        "exchange": rows[0]["exchange"],
        "interval_minutes": interval,
        "date_range": {"from": start.isoformat(), "to": end.isoformat()},
        "requested_instruments": [
            {"exchange": row["exchange"], "symbol": row["symbol"], "isin": row.get("isin", "")}
            for row in rows
        ],
        "symbols_requested": len(rows),
        "candles_collected": len(candles),
        "record_count": len(candles),
        "candles": candles,
        "data_quality": {
            "price_adjustment_status": "UNKNOWN",
            "corporate_actions_modeled": False,
            "universe_source": "SUPPLIED_REGISTRY_SNAPSHOT",
            "historical_universe_membership_reconstructed": False,
            "survivorship_bias_possible": True,
            "duplicate_timestamps_policy": "REJECT",
            "session_calendar_policy": "NOT_APPLIED_BY_COLLECTOR",
            "special_or_shortened_sessions_modeled": False,
            "exchange_holiday_calendar_verified": False,
            "zero_volume_candle_policy": "PRESERVED_UNVERIFIED",
            "zero_volume_candle_count": sum(1 for candle in candles if int(candle.get("volume", 0)) == 0),
        },
        "paper": True,
        "live_trading_enabled": False,
        "execution": "READ_ONLY_HISTORICAL_DATA",
        "warning": "Private research dataset. Retrieval must complete for every requested symbol and month; this file is not a guaranteed complete exchange record or a real-time feed. Do not redistribute provider data.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect private Upstox historical candles (read-only)")
    parser.add_argument("--registry", default=str(HERE / "instruments.nifty50.json"))
    parser.add_argument("--config", default=str(HERE / "india_config.json"))
    parser.add_argument("--exchange", choices=("NSE", "BSE"), default="NSE")
    parser.add_argument("--from-date", required=True)
    parser.add_argument("--to-date", required=True)
    parser.add_argument("--interval", type=int, choices=(1, 2, 3, 5, 10, 15), default=5)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--pause-seconds", type=float, default=0.25)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        start, end = datetime.date.fromisoformat(args.from_date), datetime.date.fromisoformat(args.to_date)
        if end < start or args.pause_seconds < 0:
            raise upstox.UpstoxDataError("Invalid date range or pause")
        destination = pathlib.Path(args.out)
        protected_paths = {
            pathlib.Path(args.registry).resolve(),
            pathlib.Path(args.config).resolve(),
        }
        if destination.resolve() in protected_paths:
            raise upstox.UpstoxDataError(
                "Output path must not overwrite the instrument registry or configuration"
            )
        if destination.exists() or destination.is_symlink():
            raise upstox.UpstoxDataError(
                "Output path already exists; choose a new path to preserve prior datasets"
            )
        rows, _ = load_inputs(args.registry, args.config, args.exchange, args.limit)
        candles, errors = collect(rows, start, end, args.interval, args.pause_seconds)
        if errors:
            raise upstox.UpstoxDataError(
                "Collection incomplete (%s failed symbol/month requests); refusing to save partial data" % len(errors)
            )
        report = build_report(rows, candles, start, end, args.interval)
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_report_atomic(destination, report)
        print(json.dumps({"status": "success", "symbols": len(rows),
                          "candles": len(candles), "output": str(destination)}, indent=2))
        return 0
    except (upstox.UpstoxDataError, OSError, ValueError) as exc:
        print("collect_upstox_history.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Read-only, month-chunked Upstox V3 history downloader for private research.

Requires a verified instrument manifest and UPSTOX_ANALYTICS_TOKEN in the
environment. This tool calls historical market-data GET endpoints only.
"""
import argparse
import datetime
import hashlib
import json
import math
import pathlib
import sys
import time
from urllib.parse import urlsplit

import upstox_data


API_DOC = "https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/"
USAGE_POLICY = "https://upstox.com/developer/api-documentation/api-usage-policy/"
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")


class HistoricalFetchError(ValueError):
    pass


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()

def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key: %s" % key)
        result[key] = value
    return result


def _validate_manifest_bytes(manifest, manifest_bytes):
    try:
        source_manifest = json.loads(
            manifest_bytes.decode("utf-8"), object_pairs_hook=_unique_json_object
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise HistoricalFetchError("manifest_bytes must contain valid UTF-8 JSON without duplicate keys: %s" % exc)
    if not isinstance(source_manifest, dict):
        raise HistoricalFetchError("manifest_bytes must contain a JSON object")
    supplied_manifest = dict(manifest) if isinstance(manifest, dict) else manifest
    if isinstance(supplied_manifest, dict):
        # manifest_file is runtime output metadata added by the CLI after reading
        # the original file; it is not part of the hashed source document.
        supplied_manifest.pop("manifest_file", None)
    if source_manifest != supplied_manifest:
        raise HistoricalFetchError("Manifest object must match the original manifest_bytes content")


def _date(value, label):
    if not isinstance(value, str):
        raise HistoricalFetchError("%s must be a YYYY-MM-DD string" % label)
    try:
        parsed = datetime.date.fromisoformat(value)
    except ValueError:
        raise HistoricalFetchError("%s must use YYYY-MM-DD" % label)
    if parsed.isoformat() != value:
        raise HistoricalFetchError("%s must use YYYY-MM-DD" % label)
    return parsed


def _month_chunks(start, end):
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            next_month = datetime.date(cursor.year + 1, 1, 1)
        else:
            next_month = datetime.date(cursor.year, cursor.month + 1, 1)
        chunk_end = min(end, next_month - datetime.timedelta(days=1))
        yield cursor, chunk_end
        cursor = chunk_end + datetime.timedelta(days=1)


def _valid_https_url(value):
    if not isinstance(value, str) or not value or "\\" in value or any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in value):
        return False
    try:
        parsed = urlsplit(value)
        # Accessing .port also rejects malformed or out-of-range port values.
        parsed.port
        return (parsed.scheme.lower() == "https" and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None)
    except ValueError:
        return False

def _validate_manifest(manifest, exchange, start, end):
    if (not isinstance(manifest, dict) or isinstance(manifest.get("schema_version"), bool)
            or not isinstance(manifest.get("schema_version"), int)
            or manifest.get("schema_version") != 1):
        raise HistoricalFetchError("Instrument manifest must use schema_version 1")
    if manifest.get("exchange") != exchange:
        raise HistoricalFetchError("Manifest exchange must match requested exchange")
    entries = manifest.get("instruments")
    if not isinstance(entries, list) or not entries:
        raise HistoricalFetchError("Manifest must contain a non-empty instruments list")
    normalized = []
    seen = set()
    for number, item in enumerate(entries, 1):
        if not isinstance(item, dict):
            raise HistoricalFetchError("Manifest instrument %d must be an object" % number)
        if item.get("verified") is not True:
            raise HistoricalFetchError("Manifest instrument %d is not explicitly verified" % number)
        raw_symbol = item.get("symbol")
        raw_isin = item.get("isin")
        raw_key = item.get("instrument_key")
        raw_source = item.get("source_url")
        if not all(isinstance(value, str) for value in (raw_symbol, raw_isin, raw_key, raw_source)):
            raise HistoricalFetchError("Manifest instrument %d identity fields must be strings" % number)
        symbol = raw_symbol.strip().upper()
        isin = raw_isin.strip().upper()
        key = raw_key.strip()
        source = raw_source.strip()
        if not symbol or len(isin) != 12 or not isin.startswith("IN"):
            raise HistoricalFetchError("Manifest instrument %d requires symbol and 12-character Indian ISIN" % number)
        if not _valid_https_url(source):
            raise HistoricalFetchError("Manifest instrument %d requires a valid HTTPS identity evidence URL" % number)
        try:
            upstox_data._instrument_key(key, exchange)
        except upstox_data.UpstoxDataError as exc:
            raise HistoricalFetchError("Manifest instrument %d: %s" % (number, exc))
        if key.split("|", 1)[1] != isin:
            raise HistoricalFetchError("Manifest instrument %d instrument_key suffix must match its ISIN" % number)
        effective_from = _date(item.get("effective_from"), "instrument %d effective_from" % number)
        effective_to = _date(item.get("effective_to"), "instrument %d effective_to" % number)
        if effective_to < effective_from:
            raise HistoricalFetchError("Manifest instrument %d has inverted identity dates" % number)
        clipped_start = max(start, effective_from)
        clipped_end = min(end, effective_to)
        if clipped_start <= clipped_end:
            identity = (exchange, symbol, isin, key, clipped_start, clipped_end)
            if identity in seen:
                raise HistoricalFetchError("Duplicate instrument identity/date range in manifest")
            seen.add(identity)
            normalized.append({
                "symbol": symbol, "isin": isin, "instrument_key": key,
                "source_url": source, "effective_from": effective_from,
                "effective_to": effective_to, "fetch_from": clipped_start,
                "fetch_to": clipped_end,
            })
    if not normalized:
        raise HistoricalFetchError("No verified manifest identity overlaps the requested date range")
    normalized.sort(key=lambda item: (item["symbol"], item["isin"], item["fetch_from"]))
    for index, item in enumerate(normalized):
        for other in normalized[index + 1:]:
            if item["symbol"] == other["symbol"] and item["fetch_from"] <= other["fetch_to"] and other["fetch_from"] <= item["fetch_to"]:
                raise HistoricalFetchError("Overlapping effective-dated manifest entries for symbol %s" % item["symbol"])
    return normalized


def _validated_candle_values(row):
    values = {}
    for field in ("open", "high", "low", "close"):
        value = row.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise HistoricalFetchError("Provider candle %s must be a numeric value" % field)
        try:
            finite = math.isfinite(value)
        except (OverflowError, TypeError):
            finite = False
        if not finite or value <= 0:
            raise HistoricalFetchError("Provider candle %s must be finite and positive" % field)
        values[field] = value
    if values["high"] < max(values["open"], values["low"], values["close"]):
        raise HistoricalFetchError("Provider candle high is below an OHLC value")
    if values["low"] > min(values["open"], values["high"], values["close"]):
        raise HistoricalFetchError("Provider candle low is above an OHLC value")

    volume = row.get("volume")
    if isinstance(volume, bool) or not isinstance(volume, (int, float)):
        raise HistoricalFetchError("Provider candle volume must be numeric")
    try:
        finite_volume = math.isfinite(volume)
    except (OverflowError, TypeError):
        finite_volume = False
    if not finite_volume or volume < 0 or not float(volume).is_integer():
        raise HistoricalFetchError("Provider candle volume must be a finite non-negative integer")
    values["volume"] = int(volume)
    return values


def fetch_dataset(manifest, manifest_bytes, exchange, from_date, to_date,
                  interval=5, token=None, sleep_seconds=1.0,
                  fetcher=None, sleeper=None):
    start, end = _date(from_date, "from_date"), _date(to_date, "to_date")
    if start < datetime.date(2022, 1, 1):
        raise HistoricalFetchError("Upstox minute history is documented only from January 2022")
    if end < start:
        raise HistoricalFetchError("to_date must be on or after from_date")
    if isinstance(interval, bool) or not isinstance(interval, int) or interval not in (1, 2, 3, 5, 10, 15):
        raise HistoricalFetchError("Supported Upstox minute intervals: 1, 2, 3, 5, 10, 15")
    if isinstance(sleep_seconds, bool) or not isinstance(sleep_seconds, (int, float)):
        raise HistoricalFetchError("sleep_seconds must be a finite number")
    delay = float(sleep_seconds)
    if not __import__("math").isfinite(delay) or delay < 0 or delay > 60:
        raise HistoricalFetchError("sleep_seconds must be between 0 and 60")

    if not isinstance(manifest_bytes, bytes):
        raise HistoricalFetchError("manifest_bytes must contain the original manifest bytes")
    _validate_manifest_bytes(manifest, manifest_bytes)
    instruments = _validate_manifest(manifest, exchange, start, end)
    fetcher = fetcher or upstox_data.fetch_historical_candles
    sleeper = sleeper or time.sleep
    candles = []
    seen = set()
    request_count = 0
    for instrument in instruments:
        chunks = list(_month_chunks(instrument["fetch_from"], instrument["fetch_to"]))
        for chunk_index, (chunk_start, chunk_end) in enumerate(chunks):
            try:
                rows = fetcher(
                    instrument["instrument_key"], exchange,
                    chunk_start.isoformat(), chunk_end.isoformat(),
                    interval=interval, token=token,
                )
            except upstox_data.UpstoxDataError as exc:
                raise HistoricalFetchError(
                    "Upstox fetch failed for %s %s..%s: %s" %
                    (instrument["symbol"], chunk_start, chunk_end, exc)
                )
            request_count += 1
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise HistoricalFetchError("Provider response must be a list of candle objects")
            if not rows:
                raise HistoricalFetchError(
                    "Upstox returned no candles for %s in requested date chunk %s..%s" %
                    (instrument["symbol"], chunk_start, chunk_end)
                )
            for row in rows:
                timestamp_value = row.get("timestamp")
                if not isinstance(timestamp_value, str):
                    raise HistoricalFetchError("Provider candle timestamp must be a string")
                try:
                    stamp = datetime.datetime.fromisoformat(timestamp_value)
                except ValueError:
                    raise HistoricalFetchError("Provider candle timestamp must be ISO-8601")
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    raise HistoricalFetchError("Upstox candle timestamp has no timezone offset")
                local_stamp = stamp.astimezone(IST)
                local_day = local_stamp.date()
                if local_day < chunk_start or local_day > chunk_end:
                    raise HistoricalFetchError("Provider returned candle outside requested chunk")
                session_start = datetime.datetime.combine(local_day, datetime.time(9, 15), IST)
                session_end = datetime.datetime.combine(local_day, datetime.time(15, 30), IST)
                offset_seconds = (local_stamp - session_start).total_seconds()
                if (local_stamp < session_start or local_stamp >= session_end
                        or local_stamp.second != 0 or local_stamp.microsecond != 0
                        or offset_seconds % (interval * 60) != 0):
                    raise HistoricalFetchError(
                        "Provider candle timestamp is outside the regular-session interval grid"
                    )
                values = _validated_candle_values(row)
                identity = (exchange, instrument["isin"], stamp.astimezone(datetime.timezone.utc).isoformat())
                if identity in seen:
                    raise HistoricalFetchError("Duplicate candle returned across chunks or identities")
                seen.add(identity)
                candles.append({
                    "timestamp": stamp.isoformat(), "exchange": exchange,
                    "symbol": instrument["symbol"], "isin": instrument["isin"],
                    "instrument_key": instrument["instrument_key"],
                    **values,
                })
            if delay and (chunk_index < len(chunks) - 1 or instrument is not instruments[-1]):
                sleeper(delay)

    if not candles:
        raise HistoricalFetchError("Upstox returned no candles for the requested verified identities")
    candles.sort(key=lambda row: (row["exchange"], row["isin"], datetime.datetime.fromisoformat(row["timestamp"]).astimezone(datetime.timezone.utc)))
    return {
        "schema_version": 1,
        "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
        "provider": "Upstox Historical Candle Data V3",
        "interval_minutes": interval,
        "timezone_policy": "SOURCE_TIMESTAMP_OFFSET_PRESERVED",
        "price_adjustment_status": "UNKNOWN",
        "rights_status": "PRIVATE_USE_ONLY",
        "source": {
            "source_url": API_DOC,
            "usage_policy_url": USAGE_POLICY,
            "manifest_sha256": _sha256_bytes(manifest_bytes),
            "manifest_file": manifest.get("manifest_file", "instrument-manifest.json"),
            "retrieval": {
                "from_date": start.isoformat(), "to_date": end.isoformat(),
                "chunk_policy": "ONE_CALENDAR_MONTH_PER_REQUEST",
                "request_count": request_count,
                "minimum_request_delay_seconds": delay,
            },
        },
        "record_count": len(candles),
        "identity_policy": "VERIFIED_MANIFEST_EXCHANGE_SYMBOL_ISIN_AND_INSTRUMENT_KEY",
        "candles": candles,
        "paper": True,
        "live_trading_enabled": False,
        "limitations": [
            "Upstox API usage policy restricts stored market data to the account holder's own private use; no display to or redistribution for other users.",
            "Minute history availability is documented from January 2022; inactive/delisted cash-equity instrument coverage is not guaranteed.",
            "Provider price adjustment treatment is UNKNOWN and must be independently verified before backtesting.",
            "Manifest identity assertions are operator-supplied and are not independently certified by this downloader.",
            "Successful retrieval does not prove complete sessions, missing-bar semantics, or price-history survivorship completeness.",
            "No corporate-action adjustment, gap repair, order placement, modification, or cancellation is performed.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="Verified instrument identity manifest JSON")
    parser.add_argument("--exchange", choices=("NSE", "BSE"), required=True)
    parser.add_argument("--from-date", required=True)
    parser.add_argument("--to-date", required=True)
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--sleep-seconds", type=float, default=1.0,
                        help="Delay between requests; default 1s stays below documented rate ceilings")
    parser.add_argument("--confirm-private-use", action="store_true",
                        help="Confirm this dataset is only for your own private use")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if not args.confirm_private_use:
        parser.error("Upstox data policy requires private-use-only handling; pass --confirm-private-use")
    try:
        manifest_path = pathlib.Path(args.manifest)
        output = pathlib.Path(args.out)
        if output.resolve() == manifest_path.resolve():
            raise HistoricalFetchError("output path must differ from manifest input")
        if output.exists() or output.is_symlink():
            raise HistoricalFetchError("output path already exists; refusing to overwrite historical prices")
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        manifest["manifest_file"] = manifest_path.name
        result = fetch_dataset(
            manifest, manifest_bytes, args.exchange, args.from_date, args.to_date,
            interval=args.interval, sleep_seconds=args.sleep_seconds,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        # Preserve collected price history; exclusive creation prevents replacement.
        with output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
        print(json.dumps({
            "status": "success", "records": result["record_count"],
            "requests": result["source"]["retrieval"]["request_count"],
            "price_adjustment_status": "UNKNOWN",
            "private_use_only": True, "paper": True,
            "live_trading_enabled": False, "output": str(output),
        }, indent=2))
        return 0
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print("fetch_upstox_historical_prices.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

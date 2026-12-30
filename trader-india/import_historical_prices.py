#!/usr/bin/env python3
"""Normalize vendor CSV price history into a provenance-bearing OHLCV JSON file.

This tool is local-only. It does not fetch prices, infer identities, repair bars,
or determine whether vendor licensing permits a particular use.
"""
import argparse
import csv
import datetime
import hashlib
import json
import math
import pathlib
import sys
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation


class PriceImportError(ValueError):
    pass


_REQUIRED = ("timestamp", "exchange", "symbol", "isin", "open", "high",
             "low", "close", "volume")
_ALIASES = {
    "timestamp": {"timestamp", "datetime", "date_time", "time"},
    "exchange": {"exchange", "exch"},
    "symbol": {"symbol", "ticker", "tradingsymbol", "trading_symbol"},
    "isin": {"isin", "security_isin"},
    "instrument_key": {"instrument_key", "instrumentkey", "security_id"},
    "open": {"open", "o"},
    "high": {"high", "h"},
    "low": {"low", "l"},
    "close": {"close", "c"},
    "volume": {"volume", "vol", "v"},
}


def _header_key(value):
    return str(value or "").strip().lower().replace(" ", "_").replace("-", "_")


def _mapping(headers):
    normalized = {}
    for original in headers:
        key = _header_key(original)
        for canonical, aliases in _ALIASES.items():
            if key in aliases:
                if canonical in normalized:
                    raise PriceImportError("CSV has multiple columns mapping to %s" % canonical)
                normalized[canonical] = original
    missing = [name for name in _REQUIRED if name not in normalized]
    if missing:
        raise PriceImportError("CSV missing required columns: %s" % ", ".join(missing))
    return normalized


def _decimal(value, field, row_number):
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError):
        raise PriceImportError("Row %d has invalid %s" % (row_number, field))
    if not result.is_finite():
        raise PriceImportError("Row %d has non-finite %s" % (row_number, field))
    return result


def _timestamp(value, row_number):
    if not isinstance(value, str):
        raise PriceImportError("Row %d timestamp must be a string" % row_number)
    try:
        stamp = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise PriceImportError("Row %d timestamp must be ISO-8601" % row_number)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise PriceImportError("Row %d timestamp must include an explicit timezone offset" % row_number)
    return stamp


def _sha256(path):
    digest = hashlib.sha256()
    with pathlib.Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def import_csv(input_path, provider, interval_minutes, adjustment_status,
               rights_status, source_url=None):
    path = pathlib.Path(input_path)
    if not path.is_file():
        raise PriceImportError("Input CSV does not exist")
    if not isinstance(provider, str) or not provider.strip():
        raise PriceImportError("provider is required")
    if (isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int)
            or interval_minutes <= 0 or 375 % interval_minutes != 0):
        raise PriceImportError(
            "interval_minutes must be a positive integer divisor of the 375-minute regular session"
        )
    allowed_adjustment = {"UNKNOWN", "UNADJUSTED_VERIFIED", "ADJUSTED_VERIFIED"}
    if not isinstance(adjustment_status, str) or adjustment_status not in allowed_adjustment:
        raise PriceImportError("adjustment_status must be one of %s" % sorted(allowed_adjustment))
    allowed_rights = {"UNKNOWN", "LICENSED_FOR_RESEARCH", "PUBLIC_DATA", "RESTRICTED", "PRIVATE_USE_ONLY"}
    if not isinstance(rights_status, str) or rights_status not in allowed_rights:
        raise PriceImportError("rights_status must be one of %s" % sorted(allowed_rights))
    if source_url is not None:
        if not isinstance(source_url, str) or not source_url or any(ch.isspace() or ord(ch) < 32 for ch in source_url):
            raise PriceImportError("source_url must be a valid HTTPS URL")
        if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch == "\\" for ch in source_url):
            raise PriceImportError("source_url must be a valid HTTPS URL")
        try:
            parsed_source = urlsplit(source_url)
            parsed_source.port  # Reject malformed and out-of-range ports.
            valid_source = (
                parsed_source.scheme.lower() == "https"
                and bool(parsed_source.hostname)
                and parsed_source.username is None
                and parsed_source.password is None
            )
        except ValueError:
            valid_source = False
        if not valid_source:
            raise PriceImportError("source_url must be a valid HTTPS URL")

    candles = []
    seen = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise PriceImportError("CSV must have a header row")
        if any(header is None or not str(header).strip() for header in reader.fieldnames):
            raise PriceImportError("CSV header names must be non-empty strings")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise PriceImportError("CSV contains duplicate header names")
        columns = _mapping(reader.fieldnames)
        for row_number, raw in enumerate(reader, 2):
            if None in raw or any(value is None for value in raw.values()):
                raise PriceImportError("Row %d has a different number of fields than the CSV header" % row_number)
            def value(name):
                return raw.get(columns[name]) if name in columns else None
            stamp = _timestamp(value("timestamp"), row_number)
            exchange = str(value("exchange") or "").strip().upper()
            if exchange not in ("NSE", "BSE"):
                raise PriceImportError("Row %d exchange must be NSE or BSE" % row_number)
            symbol = str(value("symbol") or "").strip().upper()
            isin = str(value("isin") or "").strip().upper()
            if not symbol or not isin:
                raise PriceImportError("Row %d requires non-empty symbol and ISIN" % row_number)
            if len(isin) != 12 or not isin.startswith("IN"):
                raise PriceImportError("Row %d ISIN must be a 12-character Indian ISIN" % row_number)
            instrument_key = str(value("instrument_key") or "").strip() or None
            if instrument_key:
                prefix = "NSE_EQ|" if exchange == "NSE" else "BSE_EQ|"
                if (not instrument_key.startswith(prefix) or any(ch.isspace() for ch in instrument_key)
                        or instrument_key.split("|", 1)[1] != isin):
                    raise PriceImportError("Row %d instrument_key has wrong exchange prefix or whitespace" % row_number)
            prices = {name: _decimal(value(name), name, row_number)
                      for name in ("open", "high", "low", "close")}
            volume_decimal = _decimal(value("volume"), "volume", row_number)
            if volume_decimal < 0 or volume_decimal != volume_decimal.to_integral_value():
                raise PriceImportError("Row %d volume must be a non-negative integer" % row_number)
            o, h, low, close = (prices[name] for name in ("open", "high", "low", "close"))
            if min(o, h, low, close) <= 0 or h < max(o, low, close) or low > min(o, h, close):
                raise PriceImportError("Row %d has invalid OHLC relationships" % row_number)
            duplicate_key = (exchange, isin, stamp.astimezone(datetime.timezone.utc).isoformat())
            if duplicate_key in seen:
                raise PriceImportError("Duplicate candle for %s/%s at %s" % duplicate_key)
            seen.add(duplicate_key)
            try:
                numeric_prices = {name: float(number) for name, number in prices.items()}
            except (OverflowError, ValueError):
                raise PriceImportError("Row %d OHLC values exceed supported finite numeric range" % row_number)
            if any(not math.isfinite(number) or number <= 0 for number in numeric_prices.values()):
                raise PriceImportError("Row %d OHLC values exceed supported finite numeric range" % row_number)
            candle = {
                "timestamp": stamp.isoformat(), "exchange": exchange,
                "symbol": symbol, "isin": isin,
                "open": numeric_prices["open"], "high": numeric_prices["high"],
                "low": numeric_prices["low"], "close": numeric_prices["close"],
                "volume": int(volume_decimal),
            }
            if instrument_key:
                candle["instrument_key"] = instrument_key
            candles.append(candle)

    if not candles:
        raise PriceImportError("CSV contains no candle rows")
    candles.sort(key=lambda row: (
        row["exchange"], row["isin"],
        datetime.datetime.fromisoformat(row["timestamp"]).astimezone(datetime.timezone.utc),
    ))
    return {
        "schema_version": 1,
        "dataset_type": "HISTORICAL_CASH_EQUITY_OHLCV",
        "provider": provider.strip(),
        "interval_minutes": interval_minutes,
        "timezone_policy": "SOURCE_TIMESTAMP_OFFSET_PRESERVED",
        "price_adjustment_status": adjustment_status,
        "rights_status": rights_status,
        "source": {
            "file_name": path.name,
            "sha256": _sha256(path),
            "source_url": source_url,
        },
        "record_count": len(candles),
        "identity_policy": "EXCHANGE_SYMBOL_ISIN_REQUIRED; SYMBOL_REUSE_ALLOWED_WITH_EFFECTIVE_DATED_VALIDATION; INSTRUMENT_KEY_OPTIONAL",
        "candles": candles,
        "paper": True,
        "live_trading_enabled": False,
        "limitations": [
            "Import does not verify source authenticity or data licensing.",
            "Import does not establish complete session or interval coverage.",
            "Import does not adjust prices or infer corporate actions.",
            "A reused symbol may carry different ISINs; downstream point-in-time validation must reconcile each row to effective-dated identity evidence.",
            "Historical instrument keys are preserved as supplied but are not independently verified by this importer."
        ]
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Normalize a vendor historical OHLCV CSV to the project JSON schema")
    parser.add_argument("--input", required=True, help="Vendor CSV file")
    parser.add_argument("--provider", required=True, help="Vendor/provider name")
    parser.add_argument("--interval", required=True, type=int, help="Candle interval in minutes")
    parser.add_argument("--adjustment-status", required=True,
                        choices=("UNKNOWN", "UNADJUSTED_VERIFIED", "ADJUSTED_VERIFIED"))
    parser.add_argument("--rights-status", required=True,
                        choices=("UNKNOWN", "LICENSED_FOR_RESEARCH", "PUBLIC_DATA", "RESTRICTED", "PRIVATE_USE_ONLY"))
    parser.add_argument("--source-url", help="HTTPS source/product URL")
    parser.add_argument("--out", required=True, help="Output canonical JSON")
    args = parser.parse_args(argv)
    try:
        input_path = pathlib.Path(args.input).resolve()
        destination = pathlib.Path(args.out).resolve()
        if input_path == destination:
            raise PriceImportError("Output path must not overwrite the source CSV")
        if destination.exists():
            raise PriceImportError("Output path already exists; refusing to overwrite existing data")
        result = import_csv(args.input, args.provider, args.interval,
                            args.adjustment_status, args.rights_status, args.source_url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
        print(json.dumps({
            "status": "success", "records": result["record_count"],
            "provider": result["provider"], "sha256": result["source"]["sha256"],
            "output": str(destination),
            "price_adjustment_status": result["price_adjustment_status"],
            "rights_status": result["rights_status"],
        }, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print("import_historical_prices.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

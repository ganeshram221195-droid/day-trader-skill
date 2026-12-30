#!/usr/bin/env python3
"""Fail-closed identity and effective-membership validation for imported prices.

This is a local-only gate. It does not certify source authenticity, session
completeness, corporate-action treatment, or survivorship-bias absence.
"""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    "point_in_time_universe", HERE / "point_in_time_universe.py"
)
universe_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(universe_module)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _is_finite_number(value):
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


class PriceIdentityError(ValueError):
    pass


def validate_price_dataset(universe_document, dataset):
    if (not isinstance(dataset, dict) or isinstance(dataset.get("schema_version"), bool)
            or not isinstance(dataset.get("schema_version"), int)
            or dataset.get("schema_version") != 1):
        raise PriceIdentityError("Price dataset must use schema_version 1")
    if dataset.get("dataset_type") != "HISTORICAL_CASH_EQUITY_OHLCV":
        raise PriceIdentityError("Input is not a normalized historical cash-equity dataset")
    provider = dataset.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider.strip()):
        raise PriceIdentityError("dataset provider must be a non-empty string when supplied")
    candles = dataset.get("candles")
    if not isinstance(candles, list) or not candles:
        raise PriceIdentityError("Price dataset must contain a non-empty candles array")
    record_count = dataset.get("record_count")
    if record_count is not None and (
            isinstance(record_count, bool) or not isinstance(record_count, int)
            or record_count != len(candles)):
        raise PriceIdentityError("dataset record_count must match the candles array length")
    interval = dataset.get("interval_minutes")
    if (isinstance(interval, bool) or not isinstance(interval, int)
            or interval <= 0 or 375 % interval != 0):
        raise PriceIdentityError(
            "interval_minutes must be a positive integer divisor of the 375-minute regular session"
        )
    exchange_values = {
        row["exchange"].strip().upper()
        for row in candles
        if isinstance(row, dict) and isinstance(row.get("exchange"), str)
        and row["exchange"].strip()
    }
    if not exchange_values:
        declared_exchange = universe_document.get("exchange") if isinstance(universe_document, dict) else None
        if isinstance(declared_exchange, str) and declared_exchange.strip():
            exchange_values = {declared_exchange.strip().upper()}
    if len(exchange_values) != 1 or not exchange_values.issubset({"NSE", "BSE"}):
        raise PriceIdentityError("Dataset must contain candles for exactly one supported exchange")
    exchange = next(iter(exchange_values))
    try:
        validated = universe_module.validate_universe(universe_document, exchange=exchange)
    except universe_module.UniverseError as exc:
        raise PriceIdentityError(str(exc))

    by_symbol = {}
    for member in validated["memberships"]:
        by_symbol.setdefault(member["symbol"], []).append(member)

    accepted = []
    issues = []
    seen = set()
    for index, candle in enumerate(candles):
        row_number = index + 1
        if not isinstance(candle, dict):
            issues.append({"row": row_number, "reason": "CANDLE_NOT_OBJECT"})
            continue
        try:
            timestamp_value = candle.get("timestamp")
            if not isinstance(timestamp_value, str):
                raise ValueError("timestamp must be a string")
            stamp = datetime.datetime.fromisoformat(
                timestamp_value.replace("Z", "+00:00")
            )
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("timezone missing")
        except ValueError:
            issues.append({"row": row_number, "reason": "INVALID_OR_NAIVE_TIMESTAMP"})
            continue
        local_stamp = stamp.astimezone(IST)
        local_day = local_stamp.date()
        session_start = datetime.datetime.combine(local_day, datetime.time(9, 15), IST)
        session_end = datetime.datetime.combine(local_day, datetime.time(15, 30), IST)
        offset_seconds = (local_stamp - session_start).total_seconds()
        if (local_stamp < session_start or local_stamp >= session_end
                or local_stamp.second != 0 or local_stamp.microsecond != 0
                or offset_seconds % (interval * 60) != 0):
            issues.append({"row": row_number, "reason": "INVALID_SESSION_GRID"})
            continue
        price_values = [candle.get(field) for field in ("open", "high", "low", "close")]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not _is_finite_number(value) or value <= 0 for value in price_values):
            issues.append({"row": row_number, "reason": "INVALID_OHLC_VALUE"})
            continue
        open_price, high_price, low_price, close_price = price_values
        if high_price < max(open_price, low_price, close_price) or low_price > min(open_price, high_price, close_price):
            issues.append({"row": row_number, "reason": "INVALID_OHLC_RELATIONSHIP"})
            continue
        volume = candle.get("volume")
        if isinstance(volume, bool) or not isinstance(volume, int) or volume < 0:
            issues.append({"row": row_number, "reason": "INVALID_VOLUME"})
            continue
        raw_exchange = candle.get("exchange")
        raw_symbol = candle.get("symbol")
        raw_isin = candle.get("isin")
        if not all(isinstance(value, str) for value in (raw_exchange, raw_symbol, raw_isin)):
            issues.append({"row": row_number, "reason": "MISSING_OR_WRONG_EXCHANGE_SYMBOL_ISIN"})
            continue
        row_exchange = raw_exchange.strip().upper()
        symbol = raw_symbol.strip().upper()
        isin = raw_isin.strip().upper()
        if row_exchange != exchange or not symbol or not isin:
            issues.append({"row": row_number, "reason": "MISSING_OR_WRONG_EXCHANGE_SYMBOL_ISIN"})
            continue
        candidates = [member for member in by_symbol.get(symbol, [])
                      if member["effective_from"] <= local_day <= member["effective_to"]]
        if not candidates:
            known_symbol = bool(by_symbol.get(symbol))
            issues.append({
                "row": row_number,
                "reason": "OUTSIDE_MEMBERSHIP_INTERVAL" if known_symbol else "SYMBOL_NOT_IN_ARCHIVE",
                "exchange": exchange, "symbol": symbol, "isin": isin,
                "local_date": local_day.isoformat(),
            })
            continue
        if len(candidates) != 1:
            issues.append({"row": row_number, "reason": "AMBIGUOUS_ACTIVE_MEMBERSHIP",
                           "exchange": exchange, "symbol": symbol})
            continue
        member = candidates[0]
        if isin != member["isin"]:
            issues.append({
                "row": row_number, "reason": "ISIN_MISMATCH",
                "exchange": exchange, "symbol": symbol,
                "dataset_isin": isin, "archive_isin": member["isin"],
            })
            continue
        raw_key = candle.get("instrument_key")
        if raw_key is not None and not isinstance(raw_key, str):
            issues.append({"row": row_number, "reason": "INVALID_INSTRUMENT_KEY_TYPE"})
            continue
        key = raw_key.strip() if raw_key is not None else None
        if key and member["instrument_key_verified"] and key != member["instrument_key"]:
            issues.append({
                "row": row_number, "reason": "INSTRUMENT_KEY_MISMATCH",
                "exchange": exchange, "symbol": symbol,
                "dataset_instrument_key": key,
                "archive_instrument_key": member["instrument_key"],
            })
            continue
        expected_key_prefix = "NSE_EQ|" if exchange == "NSE" else "BSE_EQ|"
        if raw_key is not None and (
                not key or any(character.isspace() for character in key)
                or not key.startswith(expected_key_prefix)
                or key.count("|") != 1 or key.split("|", 1)[1] != isin):
            issues.append({
                "row": row_number, "reason": "MALFORMED_OR_ISIN_MISMATCHED_INSTRUMENT_KEY",
                "exchange": exchange, "symbol": symbol,
            })
            continue
        duplicate = (exchange, isin, stamp.astimezone(datetime.timezone.utc).isoformat(), interval)
        if duplicate in seen:
            issues.append({"row": row_number, "reason": "DUPLICATE_IDENTITY_TIMESTAMP"})
            continue
        seen.add(duplicate)
        accepted.append(dict(candle))

    report = {
        "schema_version": 1,
        "validation_type": "POINT_IN_TIME_PRICE_IDENTITY_GATE",
        "provider": provider if provider is not None else "unknown",
        "universe_name": validated["universe_name"],
        "exchange": exchange,
        "interval_minutes": interval,
        "input_candle_count": len(candles),
        "accepted_candle_count": len(accepted),
        "rejected_candle_count": len(issues),
        "identity_validation_passed": not issues and len(accepted) == len(candles),
        "price_history_completeness_verified": False,
        "survivorship_bias_possible": True,
        "backtest_ready": False,
        "issues": issues,
        "paper": True,
        "live_trading_enabled": False,
        "limitations": [
            "A clean identity gate does not prove complete trading sessions or continuous intervals.",
            "A clean identity gate does not prove source authenticity or licensing.",
            "A clean identity gate does not establish corporate-action adjustment treatment.",
            "Price-history completeness and survivorship bias remain unverified."
        ]
    }
    output_dataset = None
    if report["identity_validation_passed"]:
        output_dataset = dict(dataset)
        output_dataset["candles"] = accepted
        output_dataset["identity_validation"] = {
            "status": "PASSED",
            "universe_name": validated["universe_name"],
            "exchange": exchange,
            "price_history_completeness_verified": False,
            "survivorship_bias_possible": True,
        }
    return report, output_dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate imported price identities against a point-in-time universe")
    parser.add_argument("--universe", required=True, help="Verified point-in-time membership JSON")
    parser.add_argument("--input", required=True, help="Normalized historical price JSON")
    parser.add_argument("--out", required=True, help="Validated dataset output; written only when every row passes")
    parser.add_argument("--report", required=True, help="Validation report JSON")
    args = parser.parse_args(argv)
    try:
        universe_path = pathlib.Path(args.universe).resolve()
        input_path = pathlib.Path(args.input).resolve()
        destination = pathlib.Path(args.out).resolve()
        report_path = pathlib.Path(args.report).resolve()
        if len({universe_path, input_path, destination, report_path}) != 4:
            raise PriceIdentityError("Input, output dataset, and report paths must be distinct")
        if destination.exists() or report_path.exists():
            raise PriceIdentityError("Output or report path already exists; refusing to overwrite existing data")
        universe = json.loads(universe_path.read_text(encoding="utf-8"))
        dataset = json.loads(input_path.read_text(encoding="utf-8"))
        report, output = validate_price_dataset(universe, dataset)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with report_path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
        if output is None:
            destination = pathlib.Path(args.out)
            if destination.exists():
                raise PriceIdentityError("Validation failed; refusing to overwrite an existing output dataset")
            print(json.dumps({"status": "rejected", "report": str(report_path),
                              "rejected_candles": report["rejected_candle_count"]}, indent=2))
            return 2
        destination = pathlib.Path(args.out)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(output, indent=2, allow_nan=False) + "\n")
        print(json.dumps({"status": "success", "accepted_candles": report["accepted_candle_count"],
                          "report": str(report_path), "output": str(destination),
                          "backtest_ready": False}, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print("validate_historical_price_identity.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

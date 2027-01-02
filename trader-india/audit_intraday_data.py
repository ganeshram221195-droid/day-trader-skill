"""Audit collected intraday candles without imputing missing market data."""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys
from collections import defaultdict

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("market_calendar", HERE / "market_calendar.py")
market_calendar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(market_calendar)

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class DataAuditError(ValueError):
    pass


def _is_finite_number(value):
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def audit_report(dataset, interval_minutes, calendar_document=None):
    if not isinstance(dataset, dict) or not isinstance(dataset.get("candles"), list):
        raise DataAuditError("Input must be a collected dataset object with a candles array")
    if (isinstance(interval_minutes, bool) or not isinstance(interval_minutes, int)
            or interval_minutes <= 0 or 375 % interval_minutes != 0):
        raise DataAuditError("interval_minutes must be a positive integer divisor of the 375-minute regular session")
    declared_interval = dataset.get("interval_minutes")
    if declared_interval is not None:
        if (isinstance(declared_interval, bool)
                or not isinstance(declared_interval, int) or declared_interval <= 0):
            raise DataAuditError(
                "dataset interval_minutes must be a positive JSON integer when supplied"
            )
        if declared_interval != interval_minutes:
            raise DataAuditError(
                "Audit interval does not match dataset interval_minutes"
            )
    provider = dataset.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider.strip()):
        raise DataAuditError("dataset provider must be a non-empty string when supplied")
    calendar = None
    if calendar_document is not None:
        try:
            calendar = market_calendar.validate_calendar(calendar_document)
        except market_calendar.MarketCalendarError as exc:
            raise DataAuditError(str(exc))
    # A structurally valid calendar is not an authoritative calendar. Until
    # its source and full-year completeness are independently verified, never
    # use its holiday/special-session entries to suppress possible missing
    # sessions. Keep the document validated for diagnostics, but apply only
    # the conservative weekend rule below.
    calendar_exclusions = None
    grouped = defaultdict(list)
    for raw in dataset["candles"]:
        if not isinstance(raw, dict):
            raise DataAuditError("Every candle must be an object")
        try:
            timestamp_value = raw["timestamp"]
            if not isinstance(timestamp_value, str):
                raise ValueError("timestamp must be a string")
            stamp = datetime.datetime.fromisoformat(
                timestamp_value.replace("Z", "+00:00")
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise DataAuditError("Every candle needs an ISO timestamp")
        prices = [raw.get(field) for field in ("open", "high", "low", "close")]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not _is_finite_number(value) or value <= 0 for value in prices):
            raise DataAuditError("Candle OHLC values must be positive finite numbers")
        open_price, high_price, low_price, close_price = prices
        if high_price < max(open_price, low_price, close_price) or low_price > min(open_price, high_price, close_price):
            raise DataAuditError("Candle OHLC relationship is invalid")
        volume = raw.get("volume")
        if isinstance(volume, bool) or not isinstance(volume, int):
            raise DataAuditError("Candle volume must be a non-negative integer")
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise DataAuditError("Candle timestamps must include a timezone")
        if volume < 0:
            raise DataAuditError("Candle volume must be a non-negative integer")
        raw_exchange = raw.get("exchange")
        raw_symbol = raw.get("symbol")
        raw_isin = raw.get("isin")
        if not isinstance(raw_exchange, str) or not isinstance(raw_symbol, str):
            raise DataAuditError("Every candle needs string exchange and symbol fields")
        if raw_isin is not None and not isinstance(raw_isin, str):
            raise DataAuditError("Candle ISIN must be a string when supplied")
        exchange = raw_exchange.strip().upper()
        symbol = raw_symbol.strip().upper()
        if exchange not in ("NSE", "BSE") or not symbol:
            raise DataAuditError("Every candle needs NSE/BSE exchange and symbol")
        isin = raw_isin.strip().upper() if raw_isin is not None else ""
        local_stamp = stamp.astimezone(IST)
        # A ticker can be reused by a different security. Keep those
        # histories separate whenever an ISIN is supplied; legacy datasets
        # without ISIN remain grouped by symbol.
        grouped[(exchange, symbol, isin, local_stamp.date())].append((local_stamp, volume))

    sessions = []
    for (exchange, symbol, isin, day), records in sorted(grouped.items()):
        try:
            exclusion = market_calendar.exclusion_reason(calendar_exclusions, exchange, day)
        except market_calendar.MarketCalendarError as exc:
            raise DataAuditError(str(exc))
        if exclusion:
            continue
        observed = {}
        for stamp, volume in records:
            if stamp.time() < datetime.time(9, 15) or stamp.time() >= datetime.time(15, 30):
                raise DataAuditError(
                    "Candle timestamp outside the regular 09:15-15:30 IST session: %s"
                    % stamp.isoformat()
                )
            seconds = (stamp - datetime.datetime.combine(day, datetime.time(9, 15), IST)).total_seconds()
            if seconds < 0 or seconds % (interval_minutes * 60) != 0:
                raise DataAuditError("Misaligned candle timestamp: %s" % stamp.isoformat())
            if stamp in observed:
                raise DataAuditError("Duplicate candle timestamp: %s" % stamp.isoformat())
            observed[stamp] = volume
        if not observed:
            continue
        session_start = datetime.datetime.combine(day, datetime.time(9, 15), IST)
        session_end = datetime.datetime.combine(day, datetime.time(15, 30), IST)
        expected = []
        stamp = session_start
        delta = datetime.timedelta(minutes=interval_minutes)
        while stamp + delta <= session_end:
            expected.append(stamp)
            stamp += delta
        missing = [stamp.isoformat() for stamp in expected if stamp not in observed]
        zero_volume = [stamp.isoformat() for stamp, volume in observed.items() if volume == 0]
        session_report = {
            "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
            "expected_intervals": len(expected), "observed_intervals": len(observed),
            "missing_interval_count": len(missing), "missing_timestamps": missing,
            "zero_volume_count": len(zero_volume), "zero_volume_timestamps": sorted(zero_volume),
        }
        if isin:
            session_report["isin"] = isin
        sessions.append(session_report)
    # The collector records every requested instrument and the requested date
    # range. Use that metadata to surface dates with no candles at all; grouping
    # only observed candles would otherwise hide completely absent sessions.
    date_range = dataset.get("date_range")
    requested = dataset.get("requested_instruments")
    if date_range is not None or requested is not None:
        if not isinstance(date_range, dict) or not isinstance(requested, list):
            raise DataAuditError("date_range and requested_instruments must be supplied together")
        try:
            start_raw, end_raw = date_range["from"], date_range["to"]
            if not isinstance(start_raw, str) or not isinstance(end_raw, str):
                raise ValueError("dates must be strings")
            start_day = datetime.date.fromisoformat(start_raw)
            end_day = datetime.date.fromisoformat(end_raw)
            if start_day.isoformat() != start_raw or end_day.isoformat() != end_raw or end_day < start_day:
                raise ValueError("invalid date range")
        except (KeyError, TypeError, ValueError):
            raise DataAuditError("date_range must contain canonical from/to dates")
        normalized_requested = []
        seen_requested = set()
        for item in requested:
            if not isinstance(item, dict):
                raise DataAuditError("requested_instruments entries must be objects")
            exchange, symbol, isin = item.get("exchange"), item.get("symbol"), item.get("isin", "")
            if (not isinstance(exchange, str) or exchange.strip().upper() not in ("NSE", "BSE")
                    or not isinstance(symbol, str) or not symbol.strip()
                    or not isinstance(isin, str)):
                raise DataAuditError("requested instrument identity fields are invalid")
            identity = (exchange.strip().upper(), symbol.strip().upper(), isin.strip().upper())
            if identity in seen_requested:
                raise DataAuditError("duplicate requested instrument identity")
            seen_requested.add(identity)
            normalized_requested.append(identity)
        requested_set = set(normalized_requested)
        for number, raw in enumerate(dataset["candles"], 1):
            stamp = datetime.datetime.fromisoformat(
                raw["timestamp"].replace("Z", "+00:00")
            ).astimezone(IST)
            if not start_day <= stamp.date() <= end_day:
                raise DataAuditError(
                    "Candle %d falls outside dataset date_range metadata" % number
                )
            identity = (
                raw["exchange"].strip().upper(),
                raw["symbol"].strip().upper(),
                raw.get("isin", "").strip().upper() if raw.get("isin") is not None else "",
            )
            if identity not in requested_set:
                raise DataAuditError(
                    "Candle %d identity is absent from requested_instruments metadata" % number
                )
        observed_keys = {
            (item["exchange"], item["symbol"], item.get("isin", ""), item["date"])
            for item in sessions
        }
        for exchange, symbol, isin in normalized_requested:
            day = start_day
            while day <= end_day:
                try:
                    exclusion = market_calendar.exclusion_reason(calendar_exclusions, exchange, day)
                except market_calendar.MarketCalendarError as exc:
                    raise DataAuditError(str(exc))
                key = (exchange, symbol, isin, day.isoformat())
                if exclusion is None and key not in observed_keys:
                    session_start = datetime.datetime.combine(day, datetime.time(9, 15), IST)
                    expected = [
                        (session_start + datetime.timedelta(minutes=interval_minutes * index)).isoformat()
                        for index in range(375 // interval_minutes)
                    ]
                    missing_sessions = {
                        "exchange": exchange, "symbol": symbol, "date": day.isoformat(),
                        "expected_intervals": len(expected), "observed_intervals": 0,
                        "missing_interval_count": len(expected), "missing_timestamps": expected,
                        "zero_volume_count": 0, "zero_volume_timestamps": [],
                        "session_status": "NO_CANDLES_OBSERVED_POSSIBLE_CLOSED_DAY_OR_DATA_GAP",
                    }
                    if isin:
                        missing_sessions["isin"] = isin
                    sessions.append(missing_sessions)
                day += datetime.timedelta(days=1)
        sessions.sort(key=lambda item: (item["date"], item["exchange"], item["symbol"], item.get("isin", "")))
    else:
        date_range = None

    return {
        "schema_version": 1,
        "provider": provider if provider is not None else "unknown",
        "interval_minutes": interval_minutes,
        "calendar_policy": (
            "PROVIDED_CALENDAR_VALIDATED_BUT_NOT_USED_SOURCE_UNVERIFIED"
            if calendar else "WEEKENDS_ONLY_NO_HOLIDAY_VERIFICATION"
        ),
        "calendar_exclusions_applied": False,
        "calendar_source_authority_verified": False,
        "calendar_completeness_verified": False,
        "session_completeness_verified": False,
        "backtest_ready": False,
        "date_range": date_range,
        "session_calendar_basis": (
            "WEEKDAY_HEURISTIC_ONLY_UNVERIFIED_CALENDAR_NOT_USED"
            if calendar else "WEEKDAY_HEURISTIC_NO_HOLIDAY_VERIFICATION"
        ),
        "session_count_audited": len(sessions),
        "sessions_with_missing_intervals": sum(1 for item in sessions if item["missing_interval_count"]),
        "sessions_with_zero_volume": sum(1 for item in sessions if item["zero_volume_count"]),
        "sessions_with_no_candles_observed": sum(
            1 for item in sessions if item.get("session_status") == "NO_CANDLES_OBSERVED_POSSIBLE_CLOSED_DAY_OR_DATA_GAP"
        ),
        "sessions": sessions,
        "interpretation": "Missing timestamps are observation gaps, not proof of no trading, suspension, or provider failure. Dates with no candles are potential missing sessions only: without an independently verified exchange calendar they may also be holidays or other non-trading days. Zero-volume candles are preserved and flagged; neither condition is imputed or assigned a cause.",
        "paper": True, "live_trading_enabled": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit collected Upstox intraday candle continuity")
    parser.add_argument("--input", required=True, help="Collected historical dataset JSON")
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--calendar", help="Optional validated Upstox market calendar JSON")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        dataset = json.loads(pathlib.Path(args.input).read_text(encoding="utf-8"))
        calendar = json.loads(pathlib.Path(args.calendar).read_text(encoding="utf-8")) if args.calendar else None
        result = audit_report(dataset, args.interval, calendar)
        destination = pathlib.Path(args.out)
        inputs = [pathlib.Path(args.input)]
        if args.calendar:
            inputs.append(pathlib.Path(args.calendar))
        if any(destination.resolve() == source.resolve() for source in inputs):
            raise ValueError("output path must differ from input and calendar paths")
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Audit reports are evidence artifacts; never replace an earlier report.
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
        print(json.dumps({
            "status": "success", "sessions_audited": result["session_count_audited"],
            "sessions_with_missing_intervals": result["sessions_with_missing_intervals"],
            "sessions_with_zero_volume": result["sessions_with_zero_volume"],
            "output": str(destination),
        }, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print("audit_intraday_data.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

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
    provider = dataset.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider.strip()):
        raise DataAuditError("dataset provider must be a non-empty string when supplied")
    calendar = None
    if calendar_document is not None:
        try:
            calendar = market_calendar.validate_calendar(calendar_document)
        except market_calendar.MarketCalendarError as exc:
            raise DataAuditError(str(exc))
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
            exclusion = market_calendar.exclusion_reason(calendar, exchange, day)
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
    return {
        "schema_version": 1,
        "provider": provider if provider is not None else "unknown",
        "interval_minutes": interval_minutes,
        "calendar_policy": (
            "PROVIDED_CALENDAR_SCHEMA_VALIDATED_SOURCE_UNVERIFIED"
            if calendar else "WEEKENDS_ONLY_NO_HOLIDAY_VERIFICATION"
        ),
        "session_count_audited": len(sessions),
        "sessions_with_missing_intervals": sum(1 for item in sessions if item["missing_interval_count"]),
        "sessions_with_zero_volume": sum(1 for item in sessions if item["zero_volume_count"]),
        "sessions": sessions,
        "interpretation": "A missing timestamp is an observation gap, not proof of no trading, suspension, or provider failure. Zero-volume candles are preserved and flagged; neither condition is imputed or assigned a cause.",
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
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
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

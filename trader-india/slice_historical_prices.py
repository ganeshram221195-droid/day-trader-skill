#!/usr/bin/env python3
"""Create a date-bounded view of an imported OHLCV dataset.

The slice preserves source provenance but deliberately drops the identity
validation marker. Validate each slice against its point-in-time universe
before backtesting it.
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import sys


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")


def _parse_timestamp(value):
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(text)


class PriceSliceError(ValueError):
    pass


def slice_dataset(dataset, source_bytes, from_date, to_date):
    if not isinstance(dataset, dict) or dataset.get("schema_version") != 1:
        raise PriceSliceError("Input must be a schema-version-1 imported price dataset")
    if dataset.get("dataset_type") != "HISTORICAL_CASH_EQUITY_OHLCV":
        raise PriceSliceError("Input is not a historical cash-equity OHLCV dataset")
    if "slice_provenance" in dataset:
        raise PriceSliceError("Nested slicing is not supported; slice the original imported dataset")
    try:
        start = datetime.date.fromisoformat(str(from_date))
        end = datetime.date.fromisoformat(str(to_date))
    except ValueError:
        raise PriceSliceError("from_date and to_date must use YYYY-MM-DD")
    if start.isoformat() != str(from_date) or end.isoformat() != str(to_date) or end < start:
        raise PriceSliceError("Date range must be valid YYYY-MM-DD dates with to_date >= from_date")

    candles = dataset.get("candles")
    if not isinstance(candles, list) or not candles:
        raise PriceSliceError("Input dataset must contain a non-empty candles array")

    selected = []
    for number, candle in enumerate(candles, 1):
        if not isinstance(candle, dict):
            raise PriceSliceError("Candle %d must be an object" % number)
        raw = candle.get("timestamp")
        try:
            stamp = _parse_timestamp(raw)
        except (TypeError, ValueError):
            raise PriceSliceError("Candle %d timestamp must be ISO-8601 with an explicit timezone" % number)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise PriceSliceError("Candle %d timestamp must include a timezone offset" % number)
        local_day = stamp.astimezone(IST).date()
        if start <= local_day <= end:
            selected.append(candle)

    if not selected:
        raise PriceSliceError("No candles fall within the requested IST date range")

    selected.sort(key=lambda candle: _parse_timestamp(candle["timestamp"]).astimezone(IST))
    result = {key: value for key, value in dataset.items()
              if key not in ("candles", "identity_validation", "slice_provenance")}
    result["candles"] = selected
    result["slice_provenance"] = {
        "source_dataset_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "from_date_ist": start.isoformat(),
        "to_date_ist": end.isoformat(),
        "timestamp_date_policy": "CONVERT_TO_IST_THEN_COMPARE_LOCAL_CALENDAR_DATE",
        "input_candle_count": len(candles),
        "output_candle_count": len(selected),
        "identity_validation_marker_removed": True,
        "revalidate_identity_before_backtest": True,
        "paper": True,
        "live_trading_enabled": False,
    }
    result["paper"] = True
    result["live_trading_enabled"] = False
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Imported historical price JSON")
    parser.add_argument("--from-date", required=True, help="Inclusive IST local date YYYY-MM-DD")
    parser.add_argument("--to-date", required=True, help="Inclusive IST local date YYYY-MM-DD")
    parser.add_argument("--out", required=True, help="Output date-bounded JSON")
    args = parser.parse_args(argv)
    try:
        source_path = pathlib.Path(args.input)
        source_bytes = source_path.read_bytes()
        dataset = json.loads(source_bytes.decode("utf-8"))
        result = slice_dataset(dataset, source_bytes, args.from_date, args.to_date)
        output = pathlib.Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Preserve existing datasets and refuse source/output collisions.
        with output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, PriceSliceError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps({
        "status": "success",
        "candles": result["slice_provenance"]["output_candle_count"],
        "from_date_ist": args.from_date,
        "to_date_ist": args.to_date,
        "identity_validation_required": True,
        "paper": True,
        "live_trading_enabled": False,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

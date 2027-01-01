#!/usr/bin/env python3
"""Export Upstox's current-year NSE/BSE holidays and special-session timings."""
import argparse
import datetime
import importlib.util
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("upstox_data", HERE / "upstox_data.py")
upstox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstox)

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _clock(epoch_ms):
    if isinstance(epoch_ms, bool) or not isinstance(epoch_ms, int):
        raise upstox.UpstoxDataError(
            "Upstox market timing timestamp must be integer milliseconds"
        )
    try:
        value = datetime.datetime.fromtimestamp(epoch_ms / 1000, IST)
    except (TypeError, ValueError, OverflowError, OSError):
        raise upstox.UpstoxDataError("Upstox returned an invalid market timing timestamp")
    return value.strftime("%H:%M")


def build_calendar(holiday_rows, timing_fetcher=None, year=None):
    if not isinstance(holiday_rows, list):
        raise upstox.UpstoxDataError("Holiday data must be a list")
    if year is None:
        year = datetime.datetime.now(IST).date().year
    elif isinstance(year, bool) or not isinstance(year, int):
        raise upstox.UpstoxDataError("Calendar year must be an integer")
    if year < 2000 or year > 2200:
        raise upstox.UpstoxDataError("Calendar year must be a valid four-digit year")
    timing_cache = {}
    seen_dates = set()
    result = {
        "schema_version": 1,
        "provider": "Upstox Market Holidays and Timings API",
        "provider_scope": "CURRENT_YEAR_ONLY_PER_UPSTOX_API_DOCUMENTATION",
        "source_authority_verified": False,
        "calendar_completeness_verified": False,
        "year": year, "exchanges": {
                  exchange: {"closed_dates": [], "special_sessions": []}
                  for exchange in ("NSE", "BSE")}}
    for item in holiday_rows:
        if not isinstance(item, dict):
            raise upstox.UpstoxDataError("Malformed holiday row")
        try:
            raw_date = item["date"]
            if not isinstance(raw_date, str):
                raise ValueError("date must be a string")
            day = datetime.date.fromisoformat(raw_date)
            if day.isoformat() != raw_date:
                raise ValueError("date must use canonical YYYY-MM-DD")
        except (KeyError, TypeError, ValueError):
            raise upstox.UpstoxDataError("Holiday row has an invalid canonical YYYY-MM-DD date")
        if day.year != year:
            continue
        if day.isoformat() in seen_dates:
            raise upstox.UpstoxDataError(
                "Holiday calendar contains a duplicate date: %s" % day.isoformat()
            )
        seen_dates.add(day.isoformat())
        closed = item.get("closed_exchanges", [])
        opened = item.get("open_exchanges", [])
        if not isinstance(closed, list) or not isinstance(opened, list):
            raise upstox.UpstoxDataError("Holiday exchange lists are malformed")
        if any(not isinstance(exchange, str) or exchange not in ("NSE", "BSE")
               for exchange in closed):
            raise upstox.UpstoxDataError("Holiday closed_exchanges contains an unsupported exchange")
        if len(set(closed)) != len(closed):
            raise upstox.UpstoxDataError("Holiday closed_exchanges contains a duplicate exchange")
        opened_exchanges = []
        for row in opened:
            if not isinstance(row, dict) or row.get("exchange") not in ("NSE", "BSE"):
                raise upstox.UpstoxDataError("Holiday open_exchanges contains a malformed exchange row")
            opened_exchanges.append(row["exchange"])
        if len(set(opened_exchanges)) != len(opened_exchanges):
            raise upstox.UpstoxDataError("Holiday open_exchanges contains a duplicate exchange")
        if set(closed) & set(opened_exchanges):
            raise upstox.UpstoxDataError("An exchange cannot be both closed and open on the same date")
        for exchange in ("NSE", "BSE"):
            data = result["exchanges"][exchange]
            if exchange in closed:
                data["closed_dates"].append(day.isoformat())
            open_row = next((row for row in opened
                             if isinstance(row, dict) and row.get("exchange") == exchange), None)
            is_special = (str(item.get("holiday_type", "")).upper() == "SPECIAL_TIMING"
                          or open_row is not None)
            if is_special and exchange not in closed:
                if day.isoformat() not in timing_cache:
                    timing_cache[day.isoformat()] = (
                        timing_fetcher(day.isoformat()) if timing_fetcher else [])
                timings = timing_cache[day.isoformat()]
                if not isinstance(timings, list):
                    raise upstox.UpstoxDataError(
                        "Market timing response must be a list"
                    )
                if any(
                    not isinstance(row, dict)
                    or row.get("exchange") not in ("NSE", "BSE")
                    for row in timings
                ):
                    raise upstox.UpstoxDataError(
                        "Market timing response contains a malformed exchange row"
                    )
                timing_exchanges = [row["exchange"] for row in timings]
                if len(timing_exchanges) != len(set(timing_exchanges)):
                    raise upstox.UpstoxDataError(
                        "Market timing response contains a duplicate exchange"
                    )
                timing = next((row for row in timings
                               if isinstance(row, dict) and row.get("exchange") == exchange), None)
                if timing is None and open_row is not None:
                    timing = open_row
                # If a special-timing date is not explicitly closed, missing
                # exchange timing must not make it look like a normal session.
                # Preserve it as an excluded special date even when exact hours
                # are unavailable; the calendar remains explicitly unverified.
                start = (_clock(timing["start_time"])
                         if timing is not None and timing.get("start_time") is not None else None)
                end = (_clock(timing["end_time"])
                       if timing is not None and timing.get("end_time") is not None else None)
                if start is not None and end is not None and start >= end:
                    raise upstox.UpstoxDataError(
                        "Upstox market timing start must be earlier than end"
                    )
                description = str(item.get("description") or "Special timing")
                if start is None or end is None:
                    description += " (timing unverified or incomplete; excluded)"
                    # Keep the exported document valid: the calendar schema
                    # requires session boundaries to be either both present or
                    # both absent. Partial provider timing is not actionable.
                    start = None
                    end = None
                data["special_sessions"].append({
                    "date": day.isoformat(), "description": description,
                    "start_time": start, "end_time": end,
                })
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Export read-only Upstox exchange calendar")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        holidays = upstox.fetch_market_holidays()
        special_dates = {
            str(row.get("date")) for row in holidays
            if isinstance(row, dict) and
            (str(row.get("holiday_type", "")).upper() == "SPECIAL_TIMING"
             or row.get("open_exchanges"))
        }
        def timings(day):
            return upstox.fetch_market_timings(day)
        # Fetch exact exchange timings only for special/special-timing dates.
        document = build_calendar(
            holidays,
            timing_fetcher=lambda day: timings(day) if day in special_dates else [],
        )
        destination = pathlib.Path(args.out)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Never silently replace a previously collected exchange calendar.
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(document, indent=2) + "\n")
        print(json.dumps({"status": "success", "year": document["year"],
                          "nse_holidays": len(document["exchanges"]["NSE"]["closed_dates"]),
                          "bse_holidays": len(document["exchanges"]["BSE"]["closed_dates"]),
                          "nse_special_sessions": len(document["exchanges"]["NSE"]["special_sessions"]),
                          "bse_special_sessions": len(document["exchanges"]["BSE"]["special_sessions"]),
                          "output": str(destination)}, indent=2))
        return 0
    except (upstox.UpstoxDataError, OSError, ValueError) as exc:
        print("fetch_market_calendar.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Validated exchange calendar helpers for conservative historical research."""
import datetime

EXCHANGES = ("NSE", "BSE")


class MarketCalendarError(ValueError):
    pass


def _date(value, label):
    if not isinstance(value, str):
        raise MarketCalendarError("%s must be a YYYY-MM-DD string" % label)
    try:
        parsed = datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise MarketCalendarError("%s must be YYYY-MM-DD" % label)
    if parsed.isoformat() != value:
        raise MarketCalendarError("%s must be YYYY-MM-DD" % label)
    return parsed.isoformat()


def validate_calendar(document):
    if (not isinstance(document, dict) or isinstance(document.get("schema_version"), bool)
            or not isinstance(document.get("schema_version"), int)
            or document.get("schema_version") != 1):
        raise MarketCalendarError("Unsupported market calendar schema")
    year = document.get("year")
    if isinstance(year, bool) or not isinstance(year, int) or year < 2000 or year > 2200:
        raise MarketCalendarError("Calendar year must be a valid four-digit year")
    exchanges = document.get("exchanges")
    if not isinstance(exchanges, dict):
        raise MarketCalendarError("Calendar exchanges must be an object")
    normalized = {}
    for exchange in EXCHANGES:
        raw = exchanges.get(exchange)
        if not isinstance(raw, dict):
            raise MarketCalendarError("Calendar is missing %s data" % exchange)
        if "closed_dates" not in raw or "special_sessions" not in raw:
            raise MarketCalendarError(
                "Calendar must explicitly provide closed_dates and special_sessions for %s"
                % exchange
            )
        closed = raw["closed_dates"]
        special = raw["special_sessions"]
        if not isinstance(closed, list) or not isinstance(special, list):
            raise MarketCalendarError("Calendar date collections must be arrays")
        closed_dates = [_date(item, "%s closed date" % exchange) for item in closed]
        special_sessions = []
        for item in special:
            if not isinstance(item, dict):
                raise MarketCalendarError("Special sessions must be objects")
            day = _date(item.get("date"), "%s special-session date" % exchange)
            start, end = item.get("start_time"), item.get("end_time")
            parsed_times = {}
            for value, label in ((start, "start_time"), (end, "end_time")):
                if value is not None:
                    if not isinstance(value, str):
                        raise MarketCalendarError("Special-session %s must be a time string" % label)
                    try:
                        parsed = datetime.time.fromisoformat(value)
                    except ValueError:
                        raise MarketCalendarError("Special-session %s must be HH:MM[:SS]" % label)
                    if (parsed.tzinfo is not None
                            or value not in (parsed.isoformat(timespec="minutes"),
                                             parsed.isoformat(timespec="seconds"))):
                        raise MarketCalendarError("Special-session %s must be canonical HH:MM[:SS] without a timezone" % label)
                    parsed_times[label] = parsed
            if ("start_time" in parsed_times) != ("end_time" in parsed_times):
                raise MarketCalendarError(
                    "Special-session start_time and end_time must be provided together"
                )
            if ("start_time" in parsed_times and "end_time" in parsed_times
                    and parsed_times["start_time"] >= parsed_times["end_time"]):
                raise MarketCalendarError("Special-session end_time must follow start_time")
            description = item.get("description")
            if description is not None and not isinstance(description, str):
                raise MarketCalendarError("Special-session description must be a string")
            special_sessions.append({
                "date": day, "description": description or "Special session",
                "start_time": start, "end_time": end,
            })
        if len(set(closed_dates)) != len(closed_dates):
            raise MarketCalendarError("Duplicate closed date for %s" % exchange)
        special_dates = [item["date"] for item in special_sessions]
        if len(set(special_dates)) != len(special_dates):
            raise MarketCalendarError("Duplicate special-session date for %s" % exchange)
        if set(closed_dates) & set(special_dates):
            raise MarketCalendarError("A date cannot be both closed and a special session")
        if any(datetime.date.fromisoformat(day).year != year for day in closed_dates + special_dates):
            raise MarketCalendarError("Every calendar date must belong to calendar year %s" % year)
        normalized[exchange] = {
            "closed_dates": set(closed_dates),
            "special_sessions": {item["date"]: item for item in special_sessions},
        }
    return {"year": year, "exchanges": normalized}


def exclusion_reason(calendar, exchange, day):
    """Return a skip reason for dates that are not standard full sessions."""
    if isinstance(day, datetime.datetime):
        raise MarketCalendarError("Session date must be a date or YYYY-MM-DD string, not datetime")
    if isinstance(day, datetime.date):
        date_value = day.isoformat()
    else:
        date_value = _date(day, "Session date")
    if not isinstance(exchange, str) or exchange not in EXCHANGES:
        raise MarketCalendarError("Exchange must be NSE or BSE")
    if calendar is None:
        parsed = datetime.date.fromisoformat(date_value)
        return "NON_TRADING_WEEKEND" if parsed.weekday() >= 5 else None
    if exchange not in calendar["exchanges"]:
        raise MarketCalendarError("No calendar data for %s" % exchange)
    if datetime.date.fromisoformat(date_value).year != calendar["year"]:
        raise MarketCalendarError("Calendar does not cover %s" % date_value)
    data = calendar["exchanges"][exchange]
    if date_value in data["closed_dates"]:
        return "MARKET_HOLIDAY"
    if date_value in data["special_sessions"]:
        return "SPECIAL_SESSION_EXCLUDED"
    if datetime.date.fromisoformat(date_value).weekday() >= 5:
        return "NON_TRADING_WEEKEND"
    return None

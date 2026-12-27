#!/usr/bin/env python3
"""India/NSE market conventions. No broker integration or order placement."""
import datetime
import re

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), name="IST")
NSE_OPEN = datetime.time(9, 15)
NSE_CLOSE = datetime.time(15, 30)
DEFAULT_TIMEZONE = "Asia/Kolkata"
_SYMBOL = re.compile(r"^[A-Z0-9&-]{1,20}$")

class MarketConfigError(ValueError):
    pass

def normalize_symbol(symbol):
    value = str(symbol or "").strip().upper()
    if value.endswith(".NS"):
        value = value[:-3]
    if not _SYMBOL.fullmatch(value):
        raise MarketConfigError("Invalid NSE symbol: %r" % symbol)
    return value

def yahoo_symbol(symbol):
    return normalize_symbol(symbol) + ".NS"

def as_ist(value):
    if not isinstance(value, datetime.datetime):
        raise TypeError("value must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=IST)
    return value.astimezone(IST)

def market_session(value):
    if isinstance(value, datetime.datetime):
        day = as_ist(value).date()
    elif isinstance(value, datetime.date):
        day = value
    else:
        raise TypeError("value must be a date or datetime")
    return {"date": day.isoformat(), "timezone": DEFAULT_TIMEZONE,
            "open": NSE_OPEN.strftime("%H:%M"), "close": NSE_CLOSE.strftime("%H:%M"),
            "weekday": day.weekday(), "weekend": day.weekday() >= 5}

def is_regular_session_time(value):
    local = as_ist(value)
    return local.weekday() < 5 and NSE_OPEN <= local.time().replace(tzinfo=None) < NSE_CLOSE

def load_holidays(config):
    raw = config.get("nse_holidays", [])
    if not isinstance(raw, list):
        raise MarketConfigError("nse_holidays must be a list of YYYY-MM-DD strings")
    holidays = set()
    for item in raw:
        try:
            holidays.add(datetime.date.fromisoformat(str(item)).isoformat())
        except ValueError:
            raise MarketConfigError("Invalid NSE holiday date: %r" % item)
    return holidays

def is_trading_day(value, holidays=()):
    day = value.date() if isinstance(value, datetime.datetime) else value
    if not isinstance(day, datetime.date):
        raise TypeError("value must be a date or datetime")
    return day.weekday() < 5 and day.isoformat() not in {str(item) for item in holidays}

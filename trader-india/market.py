#!/usr/bin/env python3
"""India cash-market conventions for selectable NSE and BSE support.

This module maps provider symbols only. It does not place orders or assert that
an unofficial data provider is exchange-authoritative.
"""
import datetime
import re

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), name="IST")
MARKET_OPEN = datetime.time(9, 15)
MARKET_CLOSE = datetime.time(15, 30)
DEFAULT_TIMEZONE = "Asia/Kolkata"
SUPPORTED_EXCHANGES = ("NSE", "BSE", "BOTH")
_SUFFIXES = {"NSE": ".NS", "BSE": ".BO"}
_SYMBOL = re.compile(r"^[A-Z0-9&-]{1,20}$")


class MarketConfigError(ValueError):
    pass


def normalize_exchange(exchange):
    value = str(exchange or "").strip().upper()
    if value not in SUPPORTED_EXCHANGES:
        raise MarketConfigError("Exchange must be NSE, BSE, or BOTH")
    return value


def normalize_symbol(symbol, exchange="NSE"):
    exchange = normalize_exchange(exchange)
    if exchange == "BOTH":
        raise MarketConfigError("Choose NSE or BSE to normalize an individual listing")
    value = str(symbol or "").strip().upper()
    suffix = _SUFFIXES[exchange]
    other_suffix = _SUFFIXES["BSE" if exchange == "NSE" else "NSE"]
    if value.endswith(other_suffix):
        raise MarketConfigError("Symbol suffix does not match selected exchange %s" % exchange)
    if value.endswith(suffix):
        value = value[:-len(suffix)]
    if not _SYMBOL.fullmatch(value):
        raise MarketConfigError("Invalid %s symbol: %r" % (exchange, symbol))
    return value


def yahoo_symbol(symbol, exchange="NSE"):
    exchange = normalize_exchange(exchange)
    if exchange == "BOTH":
        raise MarketConfigError("BOTH is a scan selection, not a listing suffix")
    return normalize_symbol(symbol, exchange) + _SUFFIXES[exchange]


def selected_exchanges(selection):
    """Expand the UI/config selection into the exchanges to scan."""
    selection = normalize_exchange(selection)
    return ("NSE", "BSE") if selection == "BOTH" else (selection,)


def as_ist(value):
    if not isinstance(value, datetime.datetime):
        raise TypeError("value must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=IST)
    return value.astimezone(IST)


def market_session(value, exchange="NSE"):
    exchange = normalize_exchange(exchange)
    if exchange == "BOTH":
        raise MarketConfigError("Request a session for NSE or BSE individually")
    if isinstance(value, datetime.datetime):
        day = as_ist(value).date()
    elif isinstance(value, datetime.date):
        day = value
    else:
        raise TypeError("value must be a date or datetime")
    return {"exchange": exchange, "date": day.isoformat(), "timezone": DEFAULT_TIMEZONE,
            "open": MARKET_OPEN.strftime("%H:%M"), "close": MARKET_CLOSE.strftime("%H:%M"),
            "weekday": day.weekday(), "weekend": day.weekday() >= 5}


def is_regular_session_time(value, exchange="NSE"):
    exchange = normalize_exchange(exchange)
    if exchange == "BOTH":
        raise MarketConfigError("Check session time for NSE or BSE individually")
    local = as_ist(value)
    return local.weekday() < 5 and MARKET_OPEN <= local.time().replace(tzinfo=None) < MARKET_CLOSE


def load_holidays(config, exchange="NSE"):
    exchange = normalize_exchange(exchange)
    if exchange == "BOTH":
        raise MarketConfigError("Load holidays for NSE or BSE individually")
    if not isinstance(config, dict):
        raise MarketConfigError("Holiday configuration must be a JSON object")
    key = exchange.lower() + "_holidays"
    raw = config.get(key, [])
    if not isinstance(raw, list):
        raise MarketConfigError("%s must be a list of YYYY-MM-DD strings" % key)
    holidays = set()
    for item in raw:
        if not isinstance(item, str):
            raise MarketConfigError("Invalid %s holiday date: %r" % (exchange, item))
        try:
            parsed = datetime.date.fromisoformat(item)
        except ValueError:
            raise MarketConfigError("Invalid %s holiday date: %r" % (exchange, item))
        if parsed.isoformat() != item:
            raise MarketConfigError("Invalid %s holiday date: %r; expected YYYY-MM-DD" % (exchange, item))
        holidays.add(item)
    return holidays


def is_trading_day(value, holidays=()):
    day = value.date() if isinstance(value, datetime.datetime) else value
    if not isinstance(day, datetime.date):
        raise TypeError("value must be a date or datetime")
    return day.weekday() < 5 and day.isoformat() not in {str(item) for item in holidays}

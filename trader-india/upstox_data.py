#!/usr/bin/env python3
"""Read-only Upstox market-data adapter for Indian cash equities.

Uses the free Analytics Token. This module deliberately contains no order
placement, modification, cancellation, or account endpoints.
"""
import datetime
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request


BASE_URL = "https://api.upstox.com"
DEFAULT_TIMEOUT = 20
_ALLOWED_INTERVALS = {1, 2, 3, 5, 10, 15}
_SEGMENTS = {"NSE": "NSE_EQ", "BSE": "BSE_EQ"}


class UpstoxDataError(RuntimeError):
    """Raised when Upstox data cannot be safely retrieved or parsed."""


def _instrument_key(value, exchange):
    if not isinstance(exchange, str) or not isinstance(value, str):
        raise UpstoxDataError("Exchange and instrument key must be strings")
    exchange = exchange.strip().upper()
    if exchange not in _SEGMENTS:
        raise UpstoxDataError("Exchange must be NSE or BSE")
    key = value.strip()
    expected = _SEGMENTS[exchange] + "|"
    if not key.startswith(expected) or len(key) <= len(expected):
        raise UpstoxDataError(
            "Instrument key must be a verified %s cash-equity key (%s...)" %
            (exchange, expected)
        )
    if any(ch.isspace() for ch in key):
        raise UpstoxDataError("Instrument key must not contain whitespace")
    return key


def _token(token=None):
    if token is not None and not isinstance(token, str):
        raise UpstoxDataError("Upstox token must be a string")
    value = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "") if token is None else token
    if not isinstance(value, str) or not value.strip():
        raise UpstoxDataError(
            "Set UPSTOX_ANALYTICS_TOKEN in the environment; never commit the token"
        )
    return value.strip()


def _strict_date(value, label):
    if not isinstance(value, str):
        raise UpstoxDataError("%s must use YYYY-MM-DD" % label)
    try:
        parsed = datetime.date.fromisoformat(value)
    except ValueError:
        raise UpstoxDataError("%s must use YYYY-MM-DD" % label)
    if parsed.isoformat() != value:
        raise UpstoxDataError("%s must use YYYY-MM-DD" % label)
    return parsed


def _strict_interval(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise UpstoxDataError("Interval must be an integer number of minutes")
    if value not in _ALLOWED_INTERVALS:
        raise UpstoxDataError("Unsupported intraday interval")
    return value


def _request_json(path, token=None, timeout=DEFAULT_TIMEOUT):
    try:
        valid_timeout = (
            not isinstance(timeout, bool)
            and isinstance(timeout, (int, float))
            and math.isfinite(timeout)
            and timeout > 0
        )
    except (OverflowError, TypeError):
        valid_timeout = False
    if not valid_timeout:
        raise UpstoxDataError("Timeout must be a finite positive number of seconds")
    url = BASE_URL + path
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": "Bearer " + _token(token),
            "User-Agent": "day-trader-skill-india/0.1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise UpstoxDataError(
                "Upstox authentication/permission failed (HTTP %s); check the Analytics Token" %
                exc.code
            )
        if exc.code == 429:
            raise UpstoxDataError("Upstox rate limit reached (HTTP 429); retry later")
        raise UpstoxDataError("Upstox request failed (HTTP %s)" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpstoxDataError("Upstox network request failed: %s" % exc)
    try:
        document = json.loads(payload)
    except ValueError:
        raise UpstoxDataError("Upstox returned invalid JSON")
    if not isinstance(document, dict):
        raise UpstoxDataError("Upstox response JSON root must be an object")
    if document.get("status") != "success":
        raise UpstoxDataError("Upstox response status was not success")
    data = document.get("data")
    if not isinstance(data, (dict, list)):
        raise UpstoxDataError("Upstox response data must be an object or list")
    return data


def _parse_candles(data, exchange, instrument_key):
    if not isinstance(data, dict):
        raise UpstoxDataError("Upstox candle response data must be an object")
    candles = data.get("candles")
    if not isinstance(candles, list):
        raise UpstoxDataError("Upstox response did not contain a candles list")
    result = []
    for row in candles:
        if not isinstance(row, list) or len(row) < 6:
            raise UpstoxDataError("Upstox returned a malformed candle")
        if not isinstance(row[0], str):
            raise UpstoxDataError("Upstox candle timestamp must be a string")
        raw_prices = row[1:5]
        raw_volume = row[5]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               for value in raw_prices):
            raise UpstoxDataError("Upstox OHLC values must be JSON numbers")
        if isinstance(raw_volume, bool) or not isinstance(raw_volume, (int, float)):
            raise UpstoxDataError("Upstox volume must be a JSON number")
        try:
            stamp = datetime.datetime.fromisoformat(row[0])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("timestamp has no timezone")
            values = [float(value) for value in raw_prices]
        except (TypeError, ValueError, OverflowError):
            raise UpstoxDataError("Upstox returned invalid candle values")
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise UpstoxDataError("Upstox returned non-finite/non-positive OHLC or invalid volume")
        if isinstance(raw_volume, int):
            if raw_volume < 0:
                raise UpstoxDataError("Upstox returned non-finite/non-positive OHLC or invalid volume")
            volume = raw_volume
        else:
            try:
                volume_number = float(raw_volume)
            except (TypeError, ValueError, OverflowError):
                raise UpstoxDataError("Upstox returned invalid candle values")
            if (not math.isfinite(volume_number) or volume_number < 0
                    or not volume_number.is_integer()):
                raise UpstoxDataError("Upstox returned non-finite/non-positive OHLC or invalid volume")
            volume = int(volume_number)
        open_price, high, low, close = values
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            raise UpstoxDataError("Upstox returned inconsistent OHLC values")
        result.append({
            "timestamp": stamp.isoformat(),
            "_sort_timestamp": stamp.astimezone(datetime.timezone.utc),
            "exchange": exchange,
            "instrument_key": instrument_key,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        })
    result.sort(key=lambda item: item["_sort_timestamp"])
    for item in result:
        del item["_sort_timestamp"]
    return result


def fetch_market_holidays(token=None, timeout=DEFAULT_TIMEOUT):
    """Fetch Upstox's current-year exchange holiday and special-timing calendar."""
    data = _request_json("/v2/market/holidays", token=token, timeout=timeout)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise UpstoxDataError("Upstox market holidays response was malformed")
    return data


def fetch_market_timings(day, token=None, timeout=DEFAULT_TIMEOUT):
    """Fetch date-specific exchange timings; timestamps are Unix milliseconds."""
    parsed = _strict_date(day, "Market timing date")
    data = _request_json("/v2/market/timings/%s" % parsed.isoformat(),
                         token=token, timeout=timeout)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise UpstoxDataError("Upstox market timings response was malformed")
    return data


def fetch_historical_candles(instrument_key, exchange, from_date, to_date,
                             interval=5, token=None, timeout=DEFAULT_TIMEOUT):
    """Fetch historical minute candles; Upstox limits 1-15m requests to one month."""
    key = _instrument_key(instrument_key, exchange)
    start = _strict_date(from_date, "from_date")
    end = _strict_date(to_date, "to_date")
    if end < start:
        raise UpstoxDataError("to_date must be on or after from_date")
    if (end - start).days > 31:
        raise UpstoxDataError(
            "Upstox limits 1-15 minute historical requests to one month; split the date range"
        )
    interval = _strict_interval(interval)
    encoded_key = urllib.parse.quote(key, safe="")
    path = "/v3/historical-candle/%s/minutes/%s/%s/%s" % (
        encoded_key, interval, end.isoformat(), start.isoformat()
    )
    data = _request_json(path, token=token, timeout=timeout)
    return _parse_candles(data, exchange.strip().upper(), key)


def fetch_intraday_candles(instrument_key, exchange, interval=5,
                           token=None, timeout=DEFAULT_TIMEOUT):
    """Fetch current-session candles for one NSE_EQ or BSE_EQ instrument."""
    key = _instrument_key(instrument_key, exchange)
    interval = _strict_interval(interval)
    encoded_key = urllib.parse.quote(key, safe="")
    path = "/v3/historical-candle/intraday/%s/minutes/%s" % (encoded_key, interval)
    data = _request_json(path, token=token, timeout=timeout)
    return _parse_candles(data, str(exchange).upper(), key)

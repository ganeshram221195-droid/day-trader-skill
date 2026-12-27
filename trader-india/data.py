#!/usr/bin/env python3
"""Exchange-aware India cash-equity market data adapter.

Uses Yahoo Finance's unofficial chart endpoint for development and paper
research only. Instruments must carry an explicitly verified provider_symbol;
the adapter never guesses BSE scrip mappings.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from market import normalize_exchange, normalize_symbol
from market import as_ist, is_regular_session_time

YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
USER_AGENT = "Mozilla/5.0 (compatible; day-trader-skill-india/0.1)"


class DataError(RuntimeError):
    pass


def validate_instrument(instrument):
    if not isinstance(instrument, dict):
        raise DataError("Instrument must be an object")
    exchange = normalize_exchange(instrument.get("exchange"))
    if exchange == "BOTH":
        raise DataError("An instrument must belong to NSE or BSE, not BOTH")
    symbol = normalize_symbol(instrument.get("symbol"), exchange)
    provider_symbol = str(instrument.get("provider_symbol") or "").strip().upper()
    if not provider_symbol:
        raise DataError("Missing verified provider_symbol for %s:%s" % (exchange, symbol))
    if len(provider_symbol) > 40 or any(ch.isspace() for ch in provider_symbol):
        raise DataError("Invalid provider_symbol")
    return {
        "exchange": exchange,
        "symbol": symbol,
        "provider_symbol": provider_symbol,
        "isin": str(instrument.get("isin") or "").strip().upper() or None,
        "company_id": str(instrument.get("company_id") or "").strip() or None,
        "name": str(instrument.get("name") or symbol).strip(),
    }


def parse_chart(document, instrument):
    """Parse Yahoo chart JSON and return timestamped OHLCV bars in IST."""
    try:
        doc = json.loads(document) if isinstance(document, str) else document
        chart = doc["chart"]
        result = chart["result"][0]
        timestamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except (ValueError, KeyError, TypeError, IndexError):
        raise DataError("Unexpected or empty chart response for %s" % instrument["provider_symbol"])

    bars = []
    columns = ("open", "high", "low", "close", "volume")
    for index, timestamp in enumerate(timestamps):
        values = {}
        for column in columns:
            series = quote.get(column) or []
            values[column] = series[index] if index < len(series) else None
        if values["close"] is None:
            continue
        utc = datetime.datetime.fromtimestamp(int(timestamp), datetime.timezone.utc)
        local = as_ist(utc)
        bars.append({
            "timestamp": local.isoformat(),
            "exchange": instrument["exchange"],
            "symbol": instrument["symbol"],
            "provider_symbol": instrument["provider_symbol"],
            "open": values["open"],
            "high": values["high"],
            "low": values["low"],
            "close": values["close"],
            "volume": values["volume"],
        })
    return bars


def fetch_bars(instrument, interval="5m", period="5d", timeout=20):
    """Fetch bars for one explicitly mapped listing; never merges exchanges."""
    item = validate_instrument(instrument)
    allowed_intervals = {"1m", "2m", "5m", "15m", "30m", "60m", "1d"}
    if interval not in allowed_intervals:
        raise DataError("Unsupported interval: %s" % interval)
    if not period or any(ch not in "0123456789abcdefghijklmnopqrstuvwxyz" for ch in period.lower()):
        raise DataError("Invalid period")
    query = urllib.parse.urlencode({"interval": interval, "range": period, "events": "div,splits"})
    url = YAHOO_CHART + urllib.parse.quote(item["provider_symbol"], safe="") + "?" + query
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DataError("Market-data request failed for %s: %s" % (item["provider_symbol"], exc))
    try:
        document = json.loads(payload)
    except ValueError:
        raise DataError("Market-data provider returned invalid JSON")
    chart_error = (document.get("chart") or {}).get("error")
    if chart_error:
        raise DataError("Provider error for %s: %s" % (item["provider_symbol"], chart_error.get("description", "unknown error")))
    return parse_chart(document, item)


def filter_regular_session(bars):
    """Return only bars whose timestamps fall inside the regular IST session."""
    result = []
    for bar in bars:
        stamp = datetime.datetime.fromisoformat(bar["timestamp"])
        if is_regular_session_time(stamp, bar["exchange"]):
            result.append(bar)
    return result


def group_listings_by_company(instruments):
    """Group cross-listed instruments by verified ISIN/company ID, never by ticker."""
    groups = {}
    for raw in instruments:
        item = validate_instrument(raw)
        key = item["isin"] or item["company_id"]
        if not key:
            key = "%s:%s" % (item["exchange"], item["symbol"])
        groups.setdefault(key, []).append(item)
    return groups

#!/usr/bin/env python3
"""Build a normalized India cash-equity instrument registry from local CSV masters.

No network scraping, inferred ticker conversion, or automatic order eligibility.
The caller supplies official exchange files and an optional explicit provider map.
"""
import argparse
import csv
import json
import os
import re
import sys

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
ALIASES = {
    "nse": {
        "symbol": ("SYMBOL", "TRADING SYMBOL"),
        "name": ("NAME OF COMPANY", "COMPANY NAME", "SECURITY"),
        "series": ("SERIES",),
        "isin": ("ISIN NUMBER", "ISIN", "ISIN CODE"),
    },
    "bse": {
        "symbol": ("SCRIP CODE", "SC_CODE", "SCRIPCODE", "INSTRUMENT CODE", "TRADING SYMBOL"),
        "name": ("SCRIP NAME", "SC_NAME", "NAME", "SECURITY NAME"),
        "series": ("SECURITY TYPE FLAG", "SECURITY TYPE", "SERIES", "GROUP NAME"),
        "isin": ("ISIN CODE", "ISIN", "ISIN NUMBER"),
    },
}


class UniverseError(ValueError):
    pass


def _key(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").strip().upper())


def _field(row, aliases):
    normalized = {_key(k): v for k, v in row.items()}
    for alias in aliases:
        value = normalized.get(_key(alias))
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _read_rows(path):
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            sample = handle.read(4096)
            handle.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
            except csv.Error:
                dialect = csv.excel
            return list(csv.DictReader(handle, dialect=dialect))
    except OSError as exc:
        raise UniverseError("Cannot read exchange master %s: %s" % (path, exc))


def load_provider_map(path):
    if not path:
        return {}
    rows = _read_rows(path)
    mapping = {}
    for row in rows:
        exchange = str(row.get("exchange") or "").strip().upper()
        symbol = str(row.get("symbol") or "").strip().upper()
        provider = str(row.get("provider_symbol") or "").strip().upper()
        instrument_key = str(row.get("instrument_key") or "").strip()
        if exchange not in ("NSE", "BSE") or not symbol or not (provider or instrument_key):
            raise UniverseError("Provider map rows require exchange, symbol and provider_symbol or instrument_key")
        if instrument_key and not instrument_key.startswith("NSE_EQ|" if exchange == "NSE" else "BSE_EQ|"):
            raise UniverseError("instrument_key segment does not match exchange")
        key = (exchange, symbol)
        if key in mapping:
            raise UniverseError("Duplicate provider mapping for %s:%s" % key)
        mapping[key] = {"provider_symbol": provider, "instrument_key": instrument_key}
    return mapping


def load_exchange_master(path, exchange, provider_map=None, include_trade_to_trade=False):
    exchange = str(exchange).strip().lower()
    if exchange not in ("nse", "bse"):
        raise UniverseError("Exchange must be NSE or BSE")
    provider_map = provider_map or {}
    output, seen = [], set()
    for row in _read_rows(path):
        symbol = _field(row, ALIASES[exchange]["symbol"]).strip().upper()
        name = _field(row, ALIASES[exchange]["name"])
        series = _field(row, ALIASES[exchange]["series"]).strip().upper()
        isin = _field(row, ALIASES[exchange]["isin"]).strip().upper()
        if not symbol or not name or not ISIN_RE.fullmatch(isin):
            continue
        if exchange == "nse":
            if series != "EQ" and not (include_trade_to_trade and series == "BE"):
                continue
        else:
            if series and series not in ("EQ", "A", "B", "T", "XT", "X", "Z", "P", "M", "MT"):
                continue
        key = (exchange, symbol)
        if key in seen:
            continue
        seen.add(key)
        output.append({
            "exchange": exchange.upper(),
            "symbol": symbol,
            "name": name,
            "isin": isin,
            "company_id": isin,
            "series": series,
            "provider_symbol": (provider_map.get((exchange.upper(), symbol)) or {}).get("provider_symbol", ""),
            "provider_symbol_verified": bool((provider_map.get((exchange.upper(), symbol)) or {}).get("provider_symbol")),
            "instrument_key": (provider_map.get((exchange.upper(), symbol)) or {}).get("instrument_key", ""),
            "instrument_key_verified": bool((provider_map.get((exchange.upper(), symbol)) or {}).get("instrument_key")),
        })
    return output


def build_registry(nse_csv=None, bse_csv=None, provider_map_csv=None, include_trade_to_trade=False):
    provider_map = load_provider_map(provider_map_csv)
    rows = []
    if nse_csv:
        rows.extend(load_exchange_master(nse_csv, "NSE", provider_map, include_trade_to_trade))
    if bse_csv:
        rows.extend(load_exchange_master(bse_csv, "BSE", provider_map, include_trade_to_trade))
    rows.sort(key=lambda item: (item["exchange"], item["symbol"]))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Normalize NSE/BSE cash equity masters into a registry")
    parser.add_argument("--nse-csv")
    parser.add_argument("--bse-csv")
    parser.add_argument("--provider-map-csv")
    parser.add_argument("--include-trade-to-trade", action="store_true")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if not args.nse_csv and not args.bse_csv:
        parser.error("supply --nse-csv and/or --bse-csv")
    try:
        output = os.path.abspath(args.out)
        inputs = [value for value in (args.nse_csv, args.bse_csv, args.provider_map_csv) if value]
        resolved_output = os.path.realpath(output)
        for source in inputs:
            if resolved_output == os.path.realpath(source):
                raise UniverseError("Output path must not overwrite an input file")
        if os.path.lexists(output):
            raise UniverseError("Refusing to overwrite an existing output file")
        rows = build_registry(args.nse_csv, args.bse_csv, args.provider_map_csv, args.include_trade_to_trade)
        with open(output, "x", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2, allow_nan=False)
            handle.write("\n")
        mapped = sum(1 for row in rows if row["provider_symbol_verified"])
        print("Wrote %d listings (%d with explicit provider mappings) to %s" % (len(rows), mapped, args.out))
        return 0
    except UniverseError as exc:
        print("universe.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

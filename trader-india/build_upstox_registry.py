#!/usr/bin/env python3
"""Build a Nifty 50 Upstox registry from official constituent and BOD files.

Downloads only public reference files. Does not use account credentials or call
broker order APIs. Review the output before using it in any paper workflow.
"""
import argparse
import csv
import decimal
import gzip
import json
import pathlib
import urllib.request

NIFTY50_CSV_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv"
UPSTOX_NSE_BOD_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


class RegistryBuildError(ValueError):
    pass


def download(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 day-trader-skill-india"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except Exception as exc:
        raise RegistryBuildError("Could not download %s: %s" % (url, exc))


def parse_constituents(csv_bytes):
    try:
        text = csv_bytes.decode("utf-8-sig")
        rows = list(csv.DictReader(text.splitlines()))
    except Exception as exc:
        raise RegistryBuildError("NSE constituent CSV could not be parsed: %s" % exc)
    symbols = set()
    for row in rows:
        symbol = str(row.get("Symbol") or row.get("SYMBOL") or "").strip().upper()
        series = str(row.get("Series") or row.get("SERIES") or "EQ").strip().upper()
        if symbol and series == "EQ":
            symbols.add(symbol)
    if len(symbols) != 50:
        raise RegistryBuildError("Expected exactly 50 Nifty 50 EQ constituents; received %d. Check the official CSV format/content." % len(symbols))
    return symbols, rows


def parse_upstox_bod(gzip_bytes):
    try:
        raw = gzip.decompress(gzip_bytes)
        rows = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise RegistryBuildError("Upstox NSE BOD JSON could not be decoded: %s" % exc)
    if not isinstance(rows, list):
        raise RegistryBuildError("Upstox BOD file must contain a JSON array")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("segment") != "NSE_EQ" or row.get("exchange") != "NSE" or row.get("instrument_type") != "EQ":
            continue
        raw_symbol = row.get("trading_symbol")
        raw_key = row.get("instrument_key")
        raw_isin = row.get("isin")
        raw_tick = row.get("tick_size")
        if not all(isinstance(value, str) for value in (raw_symbol, raw_key, raw_isin)):
            raise RegistryBuildError("Upstox BOD identity fields must be strings")
        symbol = raw_symbol.strip().upper()
        key = raw_key.strip()
        isin = raw_isin.strip().upper()
        try:
            tick = decimal.Decimal(str(raw_tick))
        except (decimal.InvalidOperation, ValueError):
            raise RegistryBuildError("Invalid Upstox tick size for %s" % (symbol or "<blank>"))
        if not symbol or not isin or not key.startswith("NSE_EQ|") or len(key) <= len("NSE_EQ|"):
            raise RegistryBuildError("Malformed Upstox NSE EQ identity record")
        if any(ch.isspace() for ch in key):
            raise RegistryBuildError("Upstox instrument key contains whitespace for %s" % symbol)
        if not tick.is_finite() or tick <= 0:
            raise RegistryBuildError("Upstox tick size must be finite and positive for %s" % symbol)
        if symbol in result:
            raise RegistryBuildError("Duplicate Upstox NSE EQ trading symbol: " + symbol)
        result[symbol] = row
    return result



def parse_nse_mii_security_master(gzip_bytes):
    """Parse a downloaded NSE CM MII security CSV by its named fields.

    TickSz is retained as an exchange-native decimal. This parser deliberately
    does not convert it to INR until the MII file's unit convention is
    independently confirmed for the downloaded format.
    """
    try:
        raw = gzip.decompress(gzip_bytes)
        text = raw.decode("utf-8-sig")
    except Exception as exc:
        raise RegistryBuildError("NSE MII security file could not be decompressed/decoded: %s" % exc)

    try:
        header = text.splitlines()[0] if text.splitlines() else ""
        delimiter = "|" if header.count("|") > header.count(",") else ","
        reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
        if not reader.fieldnames:
            raise RegistryBuildError("NSE MII security file has no named header")
        fields = {str(name or "").strip().lstrip("\ufeff").lower(): name for name in reader.fieldnames}
        def field(*names):
            for name in names:
                if name.lower() in fields:
                    return fields[name.lower()]
            raise RegistryBuildError("NSE MII security file is missing required column: " + "/".join(names))

        symbol_col = field("TckrSymb", "Symbol")
        isin_col = field("ISIN", "ISIN No.", "ISINNumber")
        tick_col = field("TickSz", "TickSize", "Tick Size")
        series_col = fields.get("sctysrs") or fields.get("series")
        result = {}
        for row in reader:
            symbol = str(row.get(symbol_col) or "").strip().upper()
            isin = str(row.get(isin_col) or "").strip().upper()
            raw_tick = str(row.get(tick_col) or "").strip()
            series = str(row.get(series_col) or "EQ").strip().upper() if series_col else "EQ"
            if not symbol or not isin or series != "EQ":
                continue
            try:
                tick = decimal.Decimal(raw_tick)
            except decimal.InvalidOperation:
                raise RegistryBuildError("Invalid NSE MII tick size for %s: %r" % (symbol, raw_tick))
            if not tick.is_finite() or tick <= 0:
                raise RegistryBuildError("Non-positive NSE MII tick size for %s" % symbol)
            if isin in result:
                raise RegistryBuildError("Duplicate ISIN in NSE MII security file: " + isin)
            result[isin] = {
                "symbol": symbol,
                "isin": isin,
                "series": series,
                "tick_size_native": float(tick),
            }
    except RegistryBuildError:
        raise
    except Exception as exc:
        raise RegistryBuildError("NSE MII security CSV could not be parsed: %s" % exc)

    if not result:
        raise RegistryBuildError("NSE MII security file contained no usable EQ records")
    return result


def build_registry(constituent_bytes, bod_bytes, mii_security_bytes=None):
    symbols, constituent_rows = parse_constituents(constituent_bytes)
    instruments = parse_upstox_bod(bod_bytes)
    mii_by_isin = parse_nse_mii_security_master(mii_security_bytes) if mii_security_bytes else {}
    missing = sorted(symbols - set(instruments))
    if missing:
        raise RegistryBuildError("Missing Upstox EQ instrument records for: " + ", ".join(missing))
    names = {}
    isins = {}
    for row in constituent_rows:
        symbol = str(row.get("Symbol") or row.get("SYMBOL") or "").strip().upper()
        names[symbol] = str(row.get("Company Name") or row.get("CompanyName") or symbol).strip()
        isins[symbol] = str(row.get("ISIN Code") or row.get("ISIN") or "").strip().upper()
    output = []
    for symbol in sorted(symbols):
        instrument = instruments[symbol]
        isin = str(instrument["isin"]).upper()
        if isins.get(symbol) and isins[symbol] != isin:
            raise RegistryBuildError("ISIN mismatch for %s between NSE constituent and Upstox BOD files" % symbol)
        row = {
            "exchange": "NSE",
            "symbol": symbol,
            "name": str(instrument.get("name") or names.get(symbol) or symbol),
            "isin": isin,
            "company_id": isin,
            "series": "EQ",
            "instrument_key": instrument["instrument_key"],
            "instrument_key_verified": True,
            "tick_size_native": float(instrument["tick_size"]),
            "tick_size_unit": "UPSTOX_NATIVE_UNIT_UNVERIFIED",
            "tick_size_verified": False,
            "source": "NSE Nifty 50 constituent CSV + Upstox NSE BOD JSON",
        }
        if mii_by_isin:
            mii = mii_by_isin.get(isin)
            if not mii:
                raise RegistryBuildError("Missing NSE MII security record for %s (%s)" % (symbol, isin))
            if mii["symbol"] != symbol:
                raise RegistryBuildError("Symbol mismatch for %s between NSE constituent and MII security files" % symbol)
            row["nse_mii_tick_size_native"] = mii["tick_size_native"]
            row["nse_mii_tick_size_unit"] = "NSE_MII_UNIT_UNVERIFIED"
            row["tick_size_verified"] = False
            row["tick_size_source"] = "NSE CM MII Security File TickSz"
        output.append(row)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build verified Nifty 50 Upstox instrument registry")
    parser.add_argument("--constituents-csv", help="Local NSE Nifty 50 constituents CSV; downloads official file if omitted")
    parser.add_argument("--upstox-bod-gz", help="Local Upstox NSE BOD JSON.GZ; downloads official file if omitted")
    parser.add_argument("--nse-mii-security-gz", help="Optional dated NSE CM MII Security File (.csv.gz); tick-size unit remains unverified")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        out = pathlib.Path(args.out)
        input_paths = [
            pathlib.Path(value) for value in
            (args.constituents_csv, args.upstox_bod_gz, args.nse_mii_security_gz)
            if value
        ]
        if any(out.resolve() == source.resolve() for source in input_paths):
            raise RegistryBuildError("output path must differ from all input paths")
        if out.exists() or out.is_symlink():
            raise RegistryBuildError("output path already exists; refusing to overwrite registry")
        constituents = pathlib.Path(args.constituents_csv).read_bytes() if args.constituents_csv else download(NIFTY50_CSV_URL)
        bod = pathlib.Path(args.upstox_bod_gz).read_bytes() if args.upstox_bod_gz else download(UPSTOX_NSE_BOD_URL)
        mii = pathlib.Path(args.nse_mii_security_gz).read_bytes() if args.nse_mii_security_gz else None
        rows = build_registry(constituents, bod, mii)
        out.parent.mkdir(parents=True, exist_ok=True)
        # Registry files are evidence inputs to downstream workflows; preserve prior versions.
        with out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(rows, indent=2) + "\n")
        print("Wrote %d verified NSE Nifty 50 listings to %s" % (len(rows), out))
        return 0
    except (OSError, RegistryBuildError) as exc:
        parser.exit(1, "build_upstox_registry.py: %s\n" % exc)


if __name__ == "__main__":
    raise SystemExit(main())

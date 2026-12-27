#!/usr/bin/env python3
"""Read-only Upstox scanner for verified NSE/BSE instrument keys."""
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
market_spec = importlib.util.spec_from_file_location("india_market", HERE / "market.py")
market = importlib.util.module_from_spec(market_spec)
market_spec.loader.exec_module(market)
orb_spec = importlib.util.spec_from_file_location("india_orb", HERE / "orb.py")
orb = importlib.util.module_from_spec(orb_spec)
orb_spec.loader.exec_module(orb)


def load_registry_from_rows(rows, exchanges):
    if not isinstance(rows, list):
        raise upstox.UpstoxDataError("Instrument registry must be a JSON array")
    checked, seen = [], set()
    for row in rows:
        if row.get("exchange") not in exchanges or not row.get("instrument_key"):
            continue
        exchange = str(row["exchange"]).upper()
        key = upstox._instrument_key(row["instrument_key"], exchange)
        identity = (exchange, str(row.get("symbol") or "").upper())
        if identity in seen:
            raise upstox.UpstoxDataError("Duplicate listing in registry: %s:%s" % identity)
        seen.add(identity)
        checked.append({
            "exchange": exchange,
            "symbol": identity[1],
            "name": str(row.get("name") or identity[1]),
            "instrument_key": key,
        })
    if not checked:
        raise upstox.UpstoxDataError("No verified Upstox instrument keys found for selected exchanges")
    return checked


def load_registry(path, exchanges):
    try:
        with open(path, encoding="utf-8") as handle:
            rows = json.load(handle)
    except (OSError, ValueError) as exc:
        raise upstox.UpstoxDataError("Cannot read instrument registry: %s" % exc)
    return load_registry_from_rows(rows, exchanges)


def run_scan(rows, interval=5, strategy="data", from_date=None, to_date=None, limit=None, now=None):
    if strategy == "orb" and interval != 5:
        raise upstox.UpstoxDataError("India ORB requires 5-minute candles")
    if bool(from_date) != bool(to_date):
        raise upstox.UpstoxDataError("Provide both --from-date and --to-date for historical scans")
    if limit:
        rows = rows[:limit]
    results, errors = [], []
    for row in rows:
        try:
            if from_date:
                bars = upstox.fetch_historical_candles(
                    row["instrument_key"], row["exchange"], from_date, to_date, interval
                )
            else:
                bars = upstox.fetch_intraday_candles(
                    row["instrument_key"], row["exchange"], interval
                )
            bars = [
                bar for bar in bars
                if market.is_regular_session_time(
                    datetime.datetime.fromisoformat(bar["timestamp"]), row["exchange"]
                )
            ]
            result = {
                "exchange": row["exchange"],
                "symbol": row["symbol"],
                "name": row["name"],
                "instrument_key": row["instrument_key"],
                "bar_count": len(bars),
                "latest_bar": bars[-1] if bars else None,
                "status": "DATA_OK" if bars else "NO_REGULAR_SESSION_BARS",
            }
            if strategy == "orb":
                result["signal_check"] = orb.evaluate_orb(
                    bars, now or datetime.datetime.now(datetime.timezone.utc), 15, 5
                )
                result["status"] = result["signal_check"]["status"]
            results.append(result)
        except (upstox.UpstoxDataError, orb.OrbError) as exc:
            errors.append({"exchange": row["exchange"], "symbol": row["symbol"], "error": str(exc)})
    return {
        "provider": "upstox",
        "exchange_selection": ",".join(sorted({row["exchange"] for row in rows})),
        "interval_minutes": interval,
        "strategy": strategy,
        "paper": True,
        "live_trading_enabled": False,
        "results": results,
        "errors": errors,
        "note": "Read-only market data. ORB output is a research candidate, not a trade instruction. No orders are placed.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only Upstox NSE/BSE scanner")
    parser.add_argument("--registry", default=str(HERE / "instruments.example.json"))
    parser.add_argument("--exchange", choices=("NSE", "BSE", "BOTH"), default="BOTH")
    parser.add_argument("--interval", type=int, choices=(1, 2, 3, 5, 10, 15), default=5)
    parser.add_argument("--strategy", choices=("data", "orb"), default="data")
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        exchanges = market.selected_exchanges(args.exchange)
        rows = load_registry(args.registry, exchanges)
        report = run_scan(rows, args.interval, args.strategy, args.from_date,
                          args.to_date, args.limit)
        rendered = json.dumps(report, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        print(rendered)
        return 0 if report["results"] and not report["errors"] else 1
    except upstox.UpstoxDataError as exc:
        print("scan_upstox.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

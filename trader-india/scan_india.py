#!/usr/bin/env python3
"""Selectable NSE/BSE paper-research scanner using the India data adapter.

This is a data-ingestion smoke scanner, not a buy/sell signal generator.
"""
import argparse
import datetime
import importlib.util
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("india_data", HERE / "data.py")
data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data)
sys.path.insert(0, str(HERE))
from market import normalize_exchange, selected_exchanges

orb_spec = importlib.util.spec_from_file_location("india_orb", HERE / "orb.py")
orb = importlib.util.module_from_spec(orb_spec)
orb_spec.loader.exec_module(orb)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        raise data.DataError("Cannot read %s: %s" % (path, exc))


def load_registry(path):
    rows = load_json(path)
    if not isinstance(rows, list):
        raise data.DataError("Instrument registry must be a JSON array")
    # Registry generation may include listings without a verified data-provider mapping.
    # Keep those in the master file, but never send them to the market-data provider.
    checked = [data.validate_instrument(row) for row in rows if row.get("provider_symbol")]
    seen = set()
    for item in checked:
        key = (item["exchange"], item["symbol"])
        if key in seen:
            raise data.DataError("Duplicate listing in registry: %s:%s" % key)
        seen.add(key)
    return checked


def run_scan(selection, registry, interval="5m", period="5d", limit=None, strategy="data", now=None, opening_range_minutes=15):
    exchanges = selected_exchanges(selection)
    if strategy == "orb" and interval != "5m":
        raise data.DataError("The initial India ORB evaluator requires 5-minute bars")
    selected = [row for row in registry if row["exchange"] in exchanges]
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        raise data.DataError("No instruments found for %s. Populate the verified instrument registry first." % selection)

    results, errors = [], []
    for instrument in selected:
        try:
            bars = data.filter_regular_session(data.fetch_bars(instrument, interval, period))
            result = {
                "exchange": instrument["exchange"],
                "symbol": instrument["symbol"],
                "name": instrument["name"],
                "provider_symbol": instrument["provider_symbol"],
                "bar_count": len(bars),
                "latest_bar": bars[-1] if bars else None,
                "status": "DATA_OK" if bars else "NO_REGULAR_SESSION_BARS",
            }
            if strategy == "orb":
                clock = now or datetime.datetime.now(datetime.timezone.utc)
                result["signal_check"] = orb.evaluate_orb(bars, clock, opening_range_minutes, 5)
                result["status"] = result["signal_check"]["status"]
            results.append(result)
        except (data.DataError, orb.OrbError) as exc:
            errors.append({
                "exchange": instrument["exchange"],
                "symbol": instrument["symbol"],
                "error": str(exc),
            })
    return {
        "exchange_selection": selection,
        "exchanges_scanned": list(exchanges),
        "interval": interval,
        "period": period,
        "strategy": strategy,
        "paper": True,
        "live_trading_enabled": False,
        "results": results,
        "errors": errors,
        "note": "ORB output is a paper-research signal candidate, not a trade instruction. No orders are placed.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="India cash-equity data scanner (NSE/BSE selectable)")
    parser.add_argument("--config", default=str(HERE / "india_config.example.json"))
    parser.add_argument("--registry", default=str(HERE / "instruments.example.json"))
    parser.add_argument("--exchange", choices=("NSE", "BSE", "BOTH"))
    parser.add_argument("--interval", choices=("1m", "2m", "5m", "15m", "30m", "60m", "1d"), default="5m")
    parser.add_argument("--period", default="1d")
    parser.add_argument("--strategy", choices=("data", "orb"), default="data")
    parser.add_argument("--opening-range-minutes", type=int, default=15)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        target = pathlib.Path(args.out) if args.out else None
        if target is not None:
            protected = (pathlib.Path(args.config), pathlib.Path(args.registry))
            if any(target.resolve() == source.resolve() for source in protected):
                raise data.DataError("Output path must differ from config and registry inputs")
            if target.exists() or target.is_symlink():
                raise data.DataError("Output path already exists; refusing to overwrite scan report")
        config = load_json(args.config)
        selection = normalize_exchange(args.exchange or config.get("exchange_selection", "BOTH"))
        registry = load_registry(args.registry)
        report = run_scan(selection, registry, args.interval, args.period, args.limit, args.strategy,
                           opening_range_minutes=args.opening_range_minutes)
        rendered = json.dumps(report, indent=2)
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        print(rendered)
        return 0 if report["results"] and not report["errors"] else 1
    except data.DataError as exc:
        print("scan_india.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

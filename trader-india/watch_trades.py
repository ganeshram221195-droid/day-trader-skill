#!/usr/bin/env python3
"""Market-hours polling runner for read-only paper-trade monitoring."""
import argparse
import datetime
import importlib.util
import json
import pathlib
import sys
import time
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


monitor = _load_module("monitor_trades", HERE / "monitor_trades.py")
alerts = _load_module("india_alerts", HERE / "alerts.py")
market = _load_module("india_market", HERE / "market.py")


class WatchError(ValueError):
    pass


def run_cycle(ledger_path, registry_path, config_path, state_path, interval=1, now=None):
    """Run one poll cycle. Outside a configured trading session, make no API calls."""
    current_time = now if now is not None else datetime.datetime.now(IST)
    if (not isinstance(current_time, datetime.datetime)
            or current_time.tzinfo is None or current_time.utcoffset() is None):
        raise WatchError("Watcher current time must include a timezone")
    now_ist = current_time.astimezone(IST)
    try:
        config = json.loads(pathlib.Path(config_path).read_text(encoding="utf-8"))
        ledger = json.loads(pathlib.Path(ledger_path).read_text(encoding="utf-8"))
        registry = json.loads(pathlib.Path(registry_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise WatchError("Cannot load watcher input: %s" % exc)
    if not isinstance(config, dict):
        raise WatchError("Config must be a JSON object")
    if config.get("paper") is not True or config.get("live_trading_enabled") is not False:
        raise WatchError("Watcher requires paper=true and live_trading_enabled=false")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("trades"), list):
        raise WatchError("Ledger must contain a trades array")
    if not isinstance(registry, list):
        raise WatchError("Instrument registry must be a JSON array")

    exchange = str(config.get("exchange_selection", "NSE")).upper()
    if exchange not in ("NSE", "BSE"):
        raise WatchError("Watcher requires one exchange: NSE or BSE")
    holidays = market.load_holidays(config, exchange)
    if not market.is_trading_day(now_ist.date(), holidays):
        return {"status": "NON_TRADING_DAY", "checked_at": now_ist.isoformat(),
                "alerts": [], "errors": [], "notifications": {"delivered": [], "skipped": []}}
    if not market.is_regular_session_time(now_ist, exchange):
        return {"status": "MARKET_CLOSED", "checked_at": now_ist.isoformat(),
                "alerts": [], "errors": [], "notifications": {"delivered": [], "skipped": []}}

    report = monitor.monitor_open_trades(ledger, registry, interval=interval, now=now_ist)
    try:
        notification_result = alerts.dispatch_telegram(report, state_path)
        notification_error = None
    except alerts.AlertError as exc:
        # Keep polling; an undelivered alert remains eligible for retry next cycle.
        notification_result = {"delivered": [], "skipped": []}
        notification_error = str(exc)
    return {"status": "MONITORED", "checked_at": now_ist.isoformat(),
            "alerts": report["alerts"], "errors": report["errors"],
            "notifications": notification_result, "notification_error": notification_error,
            "note": "Read-only monitoring and informational alerts. All trade actions remain manual."}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Poll read-only paper-trade monitoring during Indian cash-market hours")
    parser.add_argument("--ledger", default=str(HERE / "paper_ledger.json"))
    parser.add_argument("--registry", default=str(HERE / "instruments.nifty50.json"))
    parser.add_argument("--config", default=str(HERE / "india_config.json"))
    parser.add_argument("--state", default=str(HERE / "alert_state.json"))
    parser.add_argument("--interval", type=int, choices=(1, 2, 3, 5, 10, 15), default=1)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    args = parser.parse_args(argv)
    if args.poll_seconds < 15:
        parser.error("--poll-seconds must be at least 15 to reduce API polling pressure")
    try:
        while True:
            now = datetime.datetime.now(IST)
            result = run_cycle(args.ledger, args.registry, args.config, args.state, args.interval, now)
            print(json.dumps(result, indent=2), flush=True)
            if args.once or result["status"] in ("NON_TRADING_DAY",):
                return 1 if result["errors"] else 0
            if now.time() >= datetime.time(15, 30):
                return 1 if result["errors"] else 0
            time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        print("Watcher stopped by user. No orders were sent.")
        return 0
    except (OSError, ValueError, WatchError, alerts.AlertError) as exc:
        print("watch_trades.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Append deduplicated ORB scanner observations to a local JSONL journal."""
import argparse
import datetime
import importlib.util
import json
import pathlib
import sys
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")


class SignalJournalError(ValueError):
    pass


def _read_existing(path):
    target = pathlib.Path(path)
    if not target.exists():
        return [], set()
    records, keys = [], set()
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SignalJournalError("Cannot read signal journal: %s" % exc)
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            raise SignalJournalError("Invalid JSON on signal journal line %s: %s" % (number, exc))
        if not isinstance(record, dict):
            raise SignalJournalError("Signal journal line %s must be a JSON object" % number)
        key = record.get("dedupe_key")
        if not isinstance(key, str) or not key:
            raise SignalJournalError("Signal journal line %s is missing dedupe_key" % number)
        records.append(record)
        keys.add(key)
    return records, keys


def _observation(result, report):
    signal = result.get("signal_check")
    if not isinstance(signal, dict):
        return None
    raw_exchange = result.get("exchange")
    raw_symbol = result.get("symbol")
    raw_isin = result.get("isin")
    if not isinstance(raw_exchange, str) or raw_exchange.strip().upper() not in ("NSE", "BSE"):
        raise SignalJournalError("Scanner result has an invalid exchange")
    if (not isinstance(raw_symbol, str) or not raw_symbol.strip()
            or any(character.isspace() for character in raw_symbol.strip())):
        raise SignalJournalError("Scanner result has an invalid listing symbol")
    if (not isinstance(raw_isin, str) or len(raw_isin.strip()) != 12
            or not raw_isin.strip().upper().startswith("IN")
            or not raw_isin.strip().isalnum()):
        raise SignalJournalError("Scanner result is missing a valid ISIN")
    exchange = raw_exchange.strip().upper()
    symbol = raw_symbol.strip().upper()
    isin = raw_isin.strip().upper()
    latest = result.get("latest_bar") or {}
    trigger = signal.get("trigger") or {}
    observed_bar_time = trigger.get("time") or latest.get("timestamp")
    if not observed_bar_time:
        return None
    try:
        stamp = datetime.datetime.fromisoformat(observed_bar_time)
    except (TypeError, ValueError):
        raise SignalJournalError("Scanner observation has invalid candle timestamp")
    if stamp.tzinfo is None:
        raise SignalJournalError("Scanner candle timestamp must include timezone")
    status = str(signal.get("status") or result.get("status") or "UNKNOWN")
    strategy = str(report.get("strategy") or "orb").upper()
    interval = int(report.get("interval_minutes") or 5)
    key = "|".join((exchange, isin, symbol, strategy, str(interval), stamp.isoformat(), status))
    raw_plan = result.get("trade_plan")
    plan = raw_plan if raw_plan is not None else {}
    if not isinstance(plan, dict):
        raise SignalJournalError("Scanner trade plan must be an object")
    if plan.get("status") == "PLAN_READY":
        if plan.get("execution") != "MANUAL_ONLY":
            raise SignalJournalError("Ready trade plan must be MANUAL_ONLY")
        plan_identity = (plan.get("exchange"), plan.get("symbol"), plan.get("isin"))
        if (not isinstance(plan_identity[0], str) or plan_identity[0].strip().upper() != exchange
                or not isinstance(plan_identity[1], str) or plan_identity[1].strip().upper() != symbol
                or not isinstance(plan_identity[2], str) or plan_identity[2].strip().upper() != isin):
            raise SignalJournalError("Ready trade plan identity does not match scanner observation")
    return {
        "dedupe_key": key,
        "observed_at": datetime.datetime.now(IST).isoformat(),
        "candle_timestamp": stamp.isoformat(),
        "exchange": exchange,
        "symbol": symbol,
        "isin": isin,
        "strategy": strategy,
        "interval_minutes": interval,
        "signal_status": status,
        "opening_range_high": signal.get("opening_range_high"),
        "opening_range_low": signal.get("opening_range_low"),
        "trigger": signal.get("trigger"),
        "trade_plan_status": plan.get("status"),
        "trade_plan": plan if plan.get("status") in ("PLAN_READY", "CONFIG_REQUIRED", "RISK_LIMIT_BLOCKED", "REJECTED") else None,
        "paper": report.get("paper") is True,
        "live_trading_enabled": report.get("live_trading_enabled") is True,
        "source": "scan_upstox.py",
    }


def record_report(report, path):
    if not isinstance(report, dict):
        raise SignalJournalError("Scanner report must be a JSON object")
    if report.get("paper") is not True or report.get("live_trading_enabled") is not False:
        raise SignalJournalError("Signal journal accepts paper-only reports with live trading disabled")
    if str(report.get("strategy", "")).lower() != "orb":
        raise SignalJournalError("Only ORB scanner reports can be recorded")
    results = report.get("results")
    if not isinstance(results, list):
        raise SignalJournalError("Scanner report must contain a results array")
    existing, keys = _read_existing(path)
    additions = []
    duplicates_skipped = 0
    observations_skipped = 0
    for result in results:
        if not isinstance(result, dict):
            raise SignalJournalError("Scanner report contains a malformed result")
        observation = _observation(result, report)
        if observation is None:
            observations_skipped += 1
            continue
        if observation["dedupe_key"] in keys:
            duplicates_skipped += 1
            continue
        keys.add(observation["dedupe_key"])
        additions.append(observation)
    if additions:
        target = pathlib.Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("a", encoding="utf-8") as handle:
                for item in additions:
                    handle.write(json.dumps(item, separators=(",", ":"), allow_nan=False) + "\n")
        except (OSError, ValueError) as exc:
            raise SignalJournalError("Cannot append signal journal: %s" % exc)
    return {"path": str(path), "existing_records": len(existing),
            "new_records": len(additions), "duplicates_skipped": duplicates_skipped,
            "observations_skipped": observations_skipped}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record ORB observations from a saved Upstox scan report")
    parser.add_argument("--report", required=True)
    parser.add_argument("--journal", default="trader-india/signal_journal.jsonl")
    args = parser.parse_args(argv)
    try:
        report = json.loads(pathlib.Path(args.report).read_text(encoding="utf-8"))
        result = record_report(report, args.journal)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, SignalJournalError) as exc:
        print("signal_journal.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

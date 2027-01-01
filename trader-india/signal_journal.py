#!/usr/bin/env python3
"""Append deduplicated ORB scanner observations to a local JSONL journal."""
import argparse
import contextlib
import datetime
import importlib.util
import json
import os
import pathlib
import sys
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")


class SignalJournalError(ValueError):
    pass


@contextlib.contextmanager
def _journal_lock(path):
    """Serialize journal read/dedupe/append operations across processes."""
    target = pathlib.Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = str(target) + ".lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    handle = os.fdopen(fd, "r+b")
    try:
        if os.name == "nt":
            import msvcrt
            # Lock before creating the sentinel byte so concurrent first users
            # cannot race while extending the shared lock file.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            if os.fstat(handle.fileno()).st_size == 0:
                handle.seek(0)
                handle.write(b"\0")
                handle.flush()
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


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
    latest = result.get("latest_bar")
    trigger = signal.get("trigger")
    if latest is None:
        latest = {}
    if trigger is None:
        trigger = {}
    if not isinstance(latest, dict):
        raise SignalJournalError("Scanner latest_bar must be an object or null")
    if not isinstance(trigger, dict):
        raise SignalJournalError("Scanner signal trigger must be an object or null")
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
    interval = report.get("interval_minutes", 5)
    if (isinstance(interval, bool) or not isinstance(interval, int)
            or interval <= 0):
        raise SignalJournalError("Scanner interval_minutes must be a positive integer")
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
    target = pathlib.Path(path)
    with _journal_lock(target):
        if target.is_symlink():
            raise SignalJournalError("Refusing to append to a symlink used as the signal journal")
        existing, keys = _read_existing(target)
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
            try:
                payload = "".join(
                    json.dumps(item, separators=(",", ":"), allow_nan=False) + "\n"
                    for item in additions
                ).encode("utf-8")
            except (TypeError, ValueError, OverflowError) as exc:
                raise SignalJournalError("Cannot serialize signal journal observations: %s" % exc)
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            try:
                fd = os.open(str(target), flags, 0o600)
                try:
                    original_size = os.fstat(fd).st_size
                    try:
                        view = memoryview(payload)
                        while view:
                            written = os.write(fd, view)
                            if written <= 0:
                                raise OSError("Signal journal append made no progress")
                            view = view[written:]
                        os.fsync(fd)
                    except (OSError, ValueError):
                        # A partial JSONL record would make the journal unusable.
                        # Roll back this append while the journal lock is held.
                        os.ftruncate(fd, original_size)
                        os.fsync(fd)
                        raise
                finally:
                    os.close(fd)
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

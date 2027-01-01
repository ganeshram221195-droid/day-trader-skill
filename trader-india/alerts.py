#!/usr/bin/env python3
"""Optional Telegram notifications with local deduplication; no trading actions."""
import contextlib
import datetime
import json
import math
import os
import pathlib
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class AlertError(ValueError):
    pass


def format_alert(alert):
    symbol = "%s:%s" % (alert.get("exchange", "?"), alert.get("symbol", "?"))
    return (
        "PAPER TRADE ALERT: %s\n"
        "Trade: %s\n"
        "Status: %s\n"
        "Stop: %s | Target: %s\n"
        "Latest candle: %s (low %s / high %s)\n"
        "MANUAL ACTION ONLY - verify live price. No order was sent."
    ) % (
        symbol, alert.get("trade_id", "?"), alert.get("status", "UNKNOWN"),
        alert.get("stop_loss", "?"), alert.get("target", "?"),
        alert.get("candle_timestamp", "?"), alert.get("candle_low", "?"),
        alert.get("candle_high", "?"),
    )


@contextlib.contextmanager
def _state_lock(path):
    """Lock alert-state read/send/write transactions across processes."""
    target = pathlib.Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = str(target) + ".lock"
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        handle = os.fdopen(fd, "r+b")
    except OSError as exc:
        raise AlertError("Cannot lock alert state: %s" % exc)
    try:
        if os.name == "nt":
            import msvcrt
            # Acquire the byte-range lock before initializing the lock file.
            # Otherwise concurrent first-time callers can race while extending it.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            if os.fstat(handle.fileno()).st_size == 0:
                handle.seek(0)
                handle.write(b"\\0")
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
    except OSError as exc:
        raise AlertError("Cannot lock alert state: %s" % exc)
    finally:
        handle.close()


def _load_state(path):
    target = pathlib.Path(path)
    if target.is_symlink():
        raise AlertError("Refusing to read alert state through a symlink")
    try:
        state = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "sent": []}
    except (OSError, ValueError) as exc:
        raise AlertError("Cannot read alert state: %s" % exc)
    if (not isinstance(state, dict) or state.get("version") != 1
            or not isinstance(state.get("sent"), list)
            or any(not isinstance(item, str) or not item for item in state["sent"])
            or len(state["sent"]) != len(set(state["sent"]))):
        raise AlertError("Alert state has an invalid version or sent array")
    return state


def _save_state(path, state):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise AlertError("Refusing to replace alert state through a symlink")
    temporary = None
    try:
        payload = json.dumps(state, indent=2, allow_nan=False) + "\n"
        fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp",
                                         dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
        if os.name != "nt":
            try:
                directory_fd = os.open(str(target.parent), os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
    except (OSError, TypeError, ValueError) as exc:
        raise AlertError("Cannot persist alert state: %s" % exc)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def send_telegram(message, token=None, chat_id=None, timeout=15):
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise AlertError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to enable Telegram alerts")
    url = "https://api.telegram.org/bot%s/sendMessage" % token
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            document = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise AlertError("Telegram notification failed (HTTP %s)" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise AlertError("Telegram notification failed: %s" % exc)
    if document.get("ok") is not True:
        raise AlertError("Telegram API did not confirm message delivery")
    return True


def dispatch_telegram(report, state_path, token=None, chat_id=None, sender=None):
    """Send actionable alerts once per trade/status/candle; persist only confirmed sends."""
    with _state_lock(state_path):
        state = _load_state(state_path)
        sent = set(str(item) for item in state["sent"])
        sender = sender or send_telegram
        delivered, skipped = [], []
        for alert in report.get("alerts", []):
            if alert.get("status") == "IN_RANGE" or not alert.get("action_required"):
                continue
            key = "|".join(str(alert.get(field, "")) for field in
                           ("trade_id", "status", "candle_timestamp"))
            if key in sent:
                skipped.append(key)
                continue
            sender(format_alert(alert), token=token, chat_id=chat_id)
            sent.add(key)
            state["sent"].append(key)
            _save_state(state_path, state)
            delivered.append(key)
        return {"delivered": delivered, "skipped": skipped}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Send deduplicated Telegram notifications for monitor JSON")
    parser.add_argument("--report", required=True)
    parser.add_argument("--state", default="trader-india/alert_state.json")
    args = parser.parse_args(argv)
    try:
        report = json.loads(pathlib.Path(args.report).read_text(encoding="utf-8"))
        result = dispatch_telegram(report, args.state)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, AlertError) as exc:
        parser.exit(1, "alerts.py: %s\n" % exc)


if __name__ == "__main__":
    raise SystemExit(main())

def format_signal_alert(result):
    """Format one validated ORB paper-trade plan without inventing strategy evidence."""
    signal = result.get("signal_check") or {}
    plan = result.get("trade_plan") or {}
    if plan.get("status") != "PLAN_READY" or plan.get("execution") != "MANUAL_ONLY":
        raise AlertError("Only PLAN_READY MANUAL_ONLY trade plans can be notified")
    exchange = str(result.get("exchange") or plan.get("exchange") or "").upper()
    symbol = str(result.get("symbol") or plan.get("symbol") or "").upper()
    required = ("entry", "stop_loss", "target", "quantity", "capital_required_inr",
                "max_planned_loss_inr", "risk_budget_inr")
    if not exchange or not symbol or any(plan.get(field) is None for field in required):
        raise AlertError("Trade plan is missing required notification fields")
    if signal.get("status") != "TRIGGERED":
        raise AlertError("Trade plan has no matching TRIGGERED signal")
    trigger = signal.get("trigger") or {}
    signal_time = plan.get("signal_time") or trigger.get("time") or "UNKNOWN"
    raw_close = trigger.get("close")
    raw_vwap = trigger.get("vwap")
    if (isinstance(raw_close, bool) or not isinstance(raw_close, (int, float))
            or isinstance(raw_vwap, bool) or not isinstance(raw_vwap, (int, float))):
        raise AlertError("Triggered signal is missing valid close-above-session-VWAP confirmation")
    try:
        close_value, vwap_value = float(raw_close), float(raw_vwap)
    except (OverflowError, TypeError, ValueError):
        raise AlertError("Triggered signal is missing valid close-above-session-VWAP confirmation")
    if (not math.isfinite(close_value) or not math.isfinite(vwap_value)
            or close_value <= 0 or vwap_value <= 0 or close_value <= vwap_value):
        raise AlertError("Triggered signal is missing valid close-above-session-VWAP confirmation")
    volume = trigger.get("volume")
    reason = [
        "15-minute opening range formed from completed 5-minute candles.",
        "A completed candle closed above the opening-range high.",
        "Breakout candle closed above session VWAP: %s." % raw_vwap,
        "Trade plan passed configured price, tick-size, capital and risk checks."
    ]
    if volume is not None:
        reason.append("Breakout-candle volume: %s (no volume threshold is asserted)." % volume)
    reasons_text = "\n".join("- " + item for item in reason)
    return (
        "PAPER TRADE CANDIDATE - ORB LONG\n"
        "%s:%s\n"
        "Signal time: %s\n\n"
        "ENTRY: %s\nSTOP-LOSS: %s\nTARGET: %s\n"
        "QUANTITY: %s shares\nCAPITAL REQUIRED: INR %s\n"
        "MAX PLANNED LOSS: INR %s (budget INR %s)\n"
        "GROSS R:R: %s\n\n"
        "WHY FLAGGED\n%s\n\n"
        "MANUAL REVIEW ONLY. No order was sent. Entry is a reference price, "
        "not a guaranteed fill; costs/slippage are estimates."
    ) % (
        exchange, symbol, signal_time, plan["entry"], plan["stop_loss"], plan["target"],
        plan["quantity"], plan["capital_required_inr"], plan["max_planned_loss_inr"],
        plan["risk_budget_inr"], plan.get("risk_reward_gross", "N/A"), reasons_text
    )


def dispatch_scan_telegram(report, state_path, token=None, chat_id=None, sender=None):
    """Notify once for each fully validated PLAN_READY ORB signal in a complete paper scan."""
    with _state_lock(state_path):
        if not isinstance(report, dict):
            raise AlertError("Scanner report must be an object")
        if report.get("paper") is not True or report.get("live_trading_enabled") is not False:
            raise AlertError("Telegram signal alerts require paper=true and live_trading_enabled=false")
        if str(report.get("strategy", "")).lower() != "orb":
            raise AlertError("Telegram signal alerts require an ORB scan")
        if report.get("errors"):
            raise AlertError("Scan contains data errors; refusing notifications from a partial scan")
        results = report.get("results")
        if not isinstance(results, list):
            raise AlertError("Scanner report must contain a results array")
        state = _load_state(state_path)
        if any(not isinstance(item, str) for item in state["sent"]):
            raise AlertError("Alert state sent entries must be strings")
        sent = set(state["sent"])
        sender = sender or send_telegram
        delivered, skipped = [], []
        for result in results:
            if not isinstance(result, dict):
                raise AlertError("Scanner report contains a malformed result")
            plan = result.get("trade_plan") or {}
            if plan.get("status") != "PLAN_READY":
                continue
            message = format_signal_alert(result)
            signal = result.get("signal_check") or {}
            stamp = plan.get("signal_time") or (signal.get("trigger") or {}).get("time")
            key = "|".join(str(value) for value in (
                "ORB", result.get("exchange"), result.get("symbol"), stamp,
                plan.get("entry"), plan.get("stop_loss"), plan.get("target"), plan.get("quantity")
            ))
            if key in sent:
                skipped.append(key)
                continue
            sender(message, token=token, chat_id=chat_id)
            sent.add(key)
            state["sent"].append(key)
            _save_state(state_path, state)
            delivered.append(key)
        return {"delivered": delivered, "skipped": skipped}


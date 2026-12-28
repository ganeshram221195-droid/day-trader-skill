#!/usr/bin/env python3
"""Optional Telegram notifications with local deduplication; no trading actions."""
import datetime
import json
import os
import pathlib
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
        "MANUAL ACTION ONLY — verify live price. No order was sent."
    ) % (
        symbol, alert.get("trade_id", "?"), alert.get("status", "UNKNOWN"),
        alert.get("stop_loss", "?"), alert.get("target", "?"),
        alert.get("candle_timestamp", "?"), alert.get("candle_low", "?"),
        alert.get("candle_high", "?"),
    )


def _load_state(path):
    try:
        state = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "sent": []}
    except (OSError, ValueError) as exc:
        raise AlertError("Cannot read alert state: %s" % exc)
    if not isinstance(state, dict) or not isinstance(state.get("sent"), list):
        raise AlertError("Alert state must contain a sent array")
    return state


def _save_state(path, state):
    target = pathlib.Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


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

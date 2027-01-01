#!/usr/bin/env python3
"""Read-only Upstox scanner for verified NSE/BSE instrument keys."""
import argparse
import datetime
import importlib.util
import json
import math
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
plan_spec = importlib.util.spec_from_file_location("india_trade_plan", HERE / "trade_plan.py")
trade_plan = importlib.util.module_from_spec(plan_spec)
plan_spec.loader.exec_module(trade_plan)
ledger_spec = importlib.util.spec_from_file_location("paper_ledger", HERE / "paper_ledger.py")
paper_ledger = importlib.util.module_from_spec(ledger_spec)
ledger_spec.loader.exec_module(paper_ledger)
journal_spec = importlib.util.spec_from_file_location("signal_journal", HERE / "signal_journal.py")
signal_journal = importlib.util.module_from_spec(journal_spec)
journal_spec.loader.exec_module(signal_journal)


def load_registry_from_rows(rows, exchanges):
    if not isinstance(rows, list):
        raise upstox.UpstoxDataError("Instrument registry must be a JSON array")
    checked, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise upstox.UpstoxDataError("Instrument registry contains a malformed row")
        raw_exchange = row.get("exchange")
        if not isinstance(raw_exchange, str):
            raise upstox.UpstoxDataError("Instrument registry exchange must be a string")
        exchange = raw_exchange.strip().upper()
        if exchange not in ("NSE", "BSE"):
            raise upstox.UpstoxDataError("Unsupported instrument registry exchange: %s" % exchange)
        # Ignore valid but unselected exchanges before validating their symbol/key fields.
        if exchange not in exchanges:
            continue
        raw_symbol = row.get("symbol")
        if not isinstance(raw_symbol, str):
            raise upstox.UpstoxDataError("%s registry symbol must be a string" % exchange)
        symbol = raw_symbol.strip().upper()
        if not symbol or any(character.isspace() for character in symbol):
            raise upstox.UpstoxDataError("%s registry row has an invalid symbol" % exchange)
        if row.get("instrument_key_verified") is not True or not row.get("instrument_key"):
            raise upstox.UpstoxDataError("Unverified or missing instrument key for %s:%s" % (exchange, symbol))
        key = upstox._instrument_key(row["instrument_key"], exchange)
        identity = (exchange, symbol)
        if identity in seen:
            raise upstox.UpstoxDataError("Duplicate listing in registry: %s:%s" % identity)
        seen.add(identity)
        isin_value = row.get("isin")
        if isin_value is not None:
            if not isinstance(isin_value, str):
                raise upstox.UpstoxDataError("Registry ISIN must be a string for %s:%s" % identity)
            isin = isin_value.strip().upper()
            if len(isin) != 12 or not isin.startswith("IN") or key.split("|", 1)[1] != isin:
                raise upstox.UpstoxDataError("Registry ISIN must match the verified instrument key for %s:%s" % identity)
        else:
            isin = None
        checked.append({
            "exchange": exchange,
            "symbol": identity[1],
            "name": str(row.get("name") or identity[1]),
            "isin": isin,
            "instrument_key": key,
            # Registry tick sizes are usable only with an explicit verification flag.
            "tick_size": row.get("tick_size") if row.get("tick_size_verified") is True else None,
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


def load_config(path):
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError) as exc:
        raise upstox.UpstoxDataError("Cannot read config: %s" % exc)
    if not isinstance(config, dict):
        raise upstox.UpstoxDataError("Config must be a JSON object")
    if config.get("live_trading_enabled") is not False or config.get("paper") is not True:
        raise upstox.UpstoxDataError("Scanner requires paper=true and live_trading_enabled=false")
    return config


def build_plan_settings(config):
    if not isinstance(config, dict):
        raise upstox.UpstoxDataError("Config must be a JSON object")
    risk = config.get("risk_limits", {})
    costs = config.get("trade_plan_cost_estimates", {})
    tick_sizes = config.get("instrument_tick_sizes", {})
    if not isinstance(risk, dict):
        raise upstox.UpstoxDataError("risk_limits must be a JSON object")
    if not isinstance(costs, dict):
        raise upstox.UpstoxDataError("trade_plan_cost_estimates must be a JSON object")
    if not isinstance(tick_sizes, dict):
        raise upstox.UpstoxDataError("instrument_tick_sizes must be a JSON object")
    for key, value in tick_sizes.items():
        if not isinstance(key, str):
            raise upstox.UpstoxDataError("Tick-size mapping keys must be EXCHANGE:ISIN strings")
        parts = key.split(":")
        if (len(parts) != 2 or parts[0] not in ("NSE", "BSE")
                or len(parts[1]) != 12 or not parts[1].startswith("IN")):
            raise upstox.UpstoxDataError("Invalid tick-size mapping key: %s" % key)
        try:
            valid_tick_size = (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(value)
                and value > 0
            )
        except (OverflowError, TypeError, ValueError):
            valid_tick_size = False
        if not valid_tick_size:
            raise upstox.UpstoxDataError("Tick size for %s must be a finite positive number" % key)
    return {
        "capital_inr": config.get("capital_inr"),
        "max_loss_per_trade_inr": risk.get("max_loss_per_trade_inr"),
        "max_position_value_inr": risk.get("max_position_value_inr"),
        "risk_reward": config.get("trade_plan_risk_reward", 2.0),
        "estimated_round_trip_cost_inr": costs.get("estimated_round_trip_cost_inr"),
        "slippage_per_share_inr": costs.get("slippage_per_share_inr"),
        "instrument_tick_sizes": tick_sizes,
    }


def create_plan_for_signal(signal, row, settings):
    if not isinstance(signal, dict) or signal.get("status") != "TRIGGERED":
        return None
    if not isinstance(row, dict):
        raise upstox.UpstoxDataError("Trade-plan registry row must be an object")
    raw_exchange, raw_symbol = row.get("exchange"), row.get("symbol")
    if not isinstance(raw_exchange, str) or raw_exchange.strip().upper() not in ("NSE", "BSE"):
        raise upstox.UpstoxDataError("Trade-plan registry row has an invalid exchange")
    if (not isinstance(raw_symbol, str) or not raw_symbol.strip()
            or any(character.isspace() for character in raw_symbol.strip())):
        raise upstox.UpstoxDataError("Trade-plan registry row has an invalid symbol")
    exchange, symbol = raw_exchange.strip().upper(), raw_symbol.strip().upper()
    raw_isin = row.get("isin")
    instrument_key = row.get("instrument_key")
    if raw_isin is None and isinstance(instrument_key, str) and "|" in instrument_key:
        raw_isin = instrument_key.split("|", 1)[1]
    if (not isinstance(raw_isin, str) or len(raw_isin.strip()) != 12
            or not raw_isin.strip().upper().startswith("IN")
            or not raw_isin.strip().isalnum()):
        raise upstox.UpstoxDataError("Trade-plan registry row requires a valid stable ISIN")
    isin = raw_isin.strip().upper()
    if isinstance(instrument_key, str) and "|" in instrument_key:
        if instrument_key.split("|", 1)[1].strip().upper() != isin:
            raise upstox.UpstoxDataError("Trade-plan ISIN does not match verified instrument key")
    for field, expected in (("exchange", exchange), ("symbol", symbol)):
        supplied = signal.get(field)
        if supplied is not None and (
                not isinstance(supplied, str) or supplied.strip().upper() != expected):
            raise upstox.UpstoxDataError("ORB signal %s does not match registry listing identity" % field)
    plan_signal = dict(signal, exchange=exchange, symbol=symbol)
    # Configured tick sizes are bound to stable security identity, not ticker.
    if not isinstance(settings, dict) or not isinstance(settings.get("instrument_tick_sizes", {}), dict):
        raise upstox.UpstoxDataError("Trade-plan settings and instrument_tick_sizes must be JSON objects")
    tick_key = "%s:%s" % (exchange, isin)
    row_tick_size = row.get("tick_size")
    tick_size = row_tick_size if row_tick_size is not None else settings["instrument_tick_sizes"].get(tick_key)
    required = (
        settings.get("capital_inr"),
        settings.get("max_loss_per_trade_inr"),
        settings.get("estimated_round_trip_cost_inr"),
        settings.get("slippage_per_share_inr"),
        tick_size,
    )
    if any(value is None for value in required):
        return {
            "status": "CONFIG_REQUIRED",
            "reason": "Set capital, per-trade risk, estimated costs, slippage and the verified instrument tick size in config."
        }
    plan = trade_plan.build_orb_trade_plan(
        plan_signal,
        capital_inr=settings["capital_inr"],
        max_loss_per_trade_inr=settings["max_loss_per_trade_inr"],
        max_position_value_inr=settings.get("max_position_value_inr"),
        risk_reward=settings.get("risk_reward", 2.0),
        estimated_round_trip_cost_inr=settings["estimated_round_trip_cost_inr"],
        slippage_per_share_inr=settings["slippage_per_share_inr"],
        tick_size=tick_size,
    )
    if plan.get("status") == "PLAN_READY":
        plan["exchange"], plan["symbol"], plan["isin"] = exchange, symbol, isin
    return plan


def run_scan(rows, interval=5, strategy="data", from_date=None, to_date=None,
             limit=None, now=None, plan_settings=None, daily_risk_gate=None,
             holidays=None):
    if not isinstance(rows, (list, tuple)):
        raise upstox.UpstoxDataError("Scanner rows must be a list or tuple")
    if (isinstance(interval, bool) or not isinstance(interval, int)
            or interval not in (1, 2, 3, 5, 10, 15)):
        raise upstox.UpstoxDataError("Scanner interval must be a supported positive integer")
    if strategy not in ("data", "orb"):
        raise upstox.UpstoxDataError("Scanner strategy must be data or orb")
    if strategy == "orb" and now is not None and (
            not isinstance(now, datetime.datetime)
            or now.tzinfo is None or now.utcoffset() is None):
        raise upstox.UpstoxDataError(
            "ORB scan current time must be a timezone-aware datetime"
        )
    if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
        raise upstox.UpstoxDataError("Scanner limit must be a positive integer")
    if strategy == "orb" and interval != 5:
        raise upstox.UpstoxDataError("India ORB requires 5-minute candles")
    if daily_risk_gate is not None:
        if not isinstance(daily_risk_gate, dict):
            raise upstox.UpstoxDataError("Daily risk gate must be a JSON object")
        if not isinstance(daily_risk_gate.get("allowed"), bool):
            raise upstox.UpstoxDataError("Daily risk gate allowed must be a boolean")
        reasons = daily_risk_gate.get("reasons")
        if (not isinstance(reasons, list)
                or any(not isinstance(reason, str) or not reason.strip() for reason in reasons)):
            raise upstox.UpstoxDataError("Daily risk gate reasons must be a list of non-empty strings")
        if daily_risk_gate["allowed"] and reasons:
            raise upstox.UpstoxDataError("Allowed daily risk gate cannot contain blocking reasons")
        if not daily_risk_gate["allowed"] and not reasons:
            raise upstox.UpstoxDataError("Blocked daily risk gate must contain a blocking reason")
    if bool(from_date) != bool(to_date):
        raise upstox.UpstoxDataError("Provide both --from-date and --to-date for historical scans")
    if holidays is None:
        holidays = {}
    if not isinstance(holidays, dict):
        raise upstox.UpstoxDataError("Scanner holidays must be an exchange-to-date-list object")
    normalized_holidays = {}
    for exchange in ("NSE", "BSE"):
        try:
            values = holidays.get(exchange, ())
            if not isinstance(values, (list, tuple, set)):
                raise ValueError("holiday dates must be a list")
            normalized_holidays[exchange] = market.load_holidays(
                {exchange.lower() + "_holidays": list(values)}, exchange
            )
        except (market.MarketConfigError, TypeError, ValueError) as exc:
            raise upstox.UpstoxDataError("Invalid %s holiday configuration: %s" % (exchange, exc))
    if limit is not None:
        rows = rows[:limit]
    results, errors = [], []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append({"row": index, "error": "Instrument registry row must be a JSON object"})
            continue
        try:
            if from_date:
                bars = upstox.fetch_historical_candles(
                    row["instrument_key"], row["exchange"], from_date, to_date, interval
                )
            else:
                bars = upstox.fetch_intraday_candles(
                    row["instrument_key"], row["exchange"], interval
                )
            # Upstox candles identify the instrument key but not the registry symbol.
            # Attach the validated registry symbol before strategy evaluation and journaling.
            bars = [dict(bar, symbol=row["symbol"]) for bar in bars]
            bars = [
                bar for bar in bars
                if market.is_regular_session_time(
                    datetime.datetime.fromisoformat(bar["timestamp"]), row["exchange"]
                ) and market.is_trading_day(
                    datetime.datetime.fromisoformat(bar["timestamp"]),
                    normalized_holidays[row["exchange"]],
                )
            ]
            result = {
                "exchange": row["exchange"],
                "symbol": row["symbol"],
                "name": row["name"],
                "instrument_key": row["instrument_key"],
                "isin": row.get("isin") or row["instrument_key"].split("|", 1)[1],
                "bar_count": len(bars),
                "latest_bar": bars[-1] if bars else None,
                "status": "DATA_OK" if bars else "NO_REGULAR_SESSION_BARS",
            }
            if strategy == "orb":
                scan_time = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
                signal = orb.evaluate_orb(bars, scan_time, 15, 5)
                result["signal_check"] = signal
                result["status"] = signal["status"]
                if signal["status"] == "TRIGGERED":
                    if from_date:
                        result["trade_plan"] = {
                            "status": "REVALIDATION_REQUIRED",
                            "reason": (
                                "Historical scans are research-only and cannot create an actionable "
                                "trade plan. Run a fresh live-session scan before manual review."
                            ),
                        }
                        results.append(result)
                        continue
                    if not market.is_regular_session_time(scan_time, row["exchange"]):
                        result["trade_plan"] = {
                            "status": "REVALIDATION_REQUIRED",
                            "reason": (
                                "The regular market session is closed. A historical breakout cannot "
                                "be used for a current manual-entry plan."
                            ),
                        }
                        results.append(result)
                        continue
                    if not from_date:
                        try:
                            trigger_stamp = datetime.datetime.fromisoformat(
                                signal["trigger"]["time"]
                            ).astimezone(datetime.timezone.utc)
                            scan_time_ist = scan_time.astimezone(
                                datetime.timezone(datetime.timedelta(hours=5, minutes=30))
                            )
                            completed_stamps = [
                                datetime.datetime.fromisoformat(bar["timestamp"]).astimezone(
                                    datetime.timezone.utc
                                )
                                for bar in bars
                                if datetime.datetime.fromisoformat(bar["timestamp"])
                                + datetime.timedelta(minutes=interval) <= scan_time_ist
                            ]
                            latest_completed = max(completed_stamps) if completed_stamps else None
                        except (KeyError, TypeError, ValueError):
                            latest_completed = None
                            trigger_stamp = None
                        if latest_completed is None or trigger_stamp != latest_completed:
                            result["trade_plan"] = {
                                "status": "REVALIDATION_REQUIRED",
                                "reason": (
                                    "The breakout candle is not the latest completed candle. "
                                    "Refresh the scan and verify the current market price before planning an entry."
                                ),
                            }
                            results.append(result)
                            continue
                    if plan_settings is None:
                        result["trade_plan"] = {
                            "status": "CONFIG_REQUIRED",
                            "reason": "Pass validated trade-plan risk, cost and tick-size settings."
                        }
                    else:
                        result["trade_plan"] = create_plan_for_signal(signal, row, plan_settings)
                        plan = result["trade_plan"] or {}
                        if plan.get("status") == "PLAN_READY" and daily_risk_gate and not daily_risk_gate.get("allowed", False):
                            result["trade_plan"] = {"status": "RISK_LIMIT_BLOCKED", "reason": "; ".join(daily_risk_gate.get("reasons", []))}
            results.append(result)
        except (upstox.UpstoxDataError, orb.OrbError, trade_plan.TradePlanError,
                KeyError, TypeError, ValueError) as exc:
            errors.append({
                "exchange": row.get("exchange") if isinstance(row.get("exchange"), str) else None,
                "symbol": row.get("symbol") if isinstance(row.get("symbol"), str) else None,
                "error": str(exc),
            })
    return {
        "provider": "upstox",
        "exchange_selection": ",".join(sorted({
            row["exchange"] for row in rows
            if isinstance(row, dict) and isinstance(row.get("exchange"), str)
        })),
        "interval_minutes": interval,
        "strategy": strategy,
        "paper": True,
        "live_trading_enabled": False,
        "daily_risk_gate": daily_risk_gate,
        "results": results,
        "errors": errors,
        "note": "Read-only market data. Trade plans are estimates for manual review only. No orders are placed.",
    }



def journal_scan_report(report, journal_path):
    """Append a complete, successful ORB report to the local signal journal."""
    if not isinstance(report, dict):
        raise upstox.UpstoxDataError("Scanner report must be a JSON object")
    if str(report.get("strategy", "")).lower() != "orb":
        raise upstox.UpstoxDataError("--journal can only be used with --strategy orb")
    if report.get("errors"):
        raise upstox.UpstoxDataError(
            "Scan contains data errors; refusing to journal a partial-universe report"
        )
    try:
        return signal_journal.record_report(report, journal_path)
    except signal_journal.SignalJournalError as exc:
        raise upstox.UpstoxDataError(str(exc))



def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only Upstox NSE/BSE scanner")
    parser.add_argument("--registry", default=str(HERE / "instruments.example.json"))
    parser.add_argument("--config", default=str(HERE / "india_config.example.json"))
    parser.add_argument("--exchange", choices=("NSE", "BSE", "BOTH"), default="BOTH")
    parser.add_argument("--interval", type=int, choices=(1, 2, 3, 5, 10, 15), default=5)
    parser.add_argument("--strategy", choices=("data", "orb"), default="data")
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out")
    parser.add_argument("--journal", help="Optionally append successful ORB scan observations to a local JSONL journal")
    parser.add_argument("--telegram-alerts", action="store_true", help="Send Telegram alerts for validated PLAN_READY ORB paper signals")
    parser.add_argument("--notification-state", default=str(HERE / "alert_state.json"), help="Private local Telegram notification deduplication state")
    args = parser.parse_args(argv)
    try:
        if args.out:
            target = pathlib.Path(args.out)
            protected = [pathlib.Path(args.registry), pathlib.Path(args.config)]
            if args.journal:
                protected.append(pathlib.Path(args.journal))
            if args.telegram_alerts:
                protected.append(pathlib.Path(args.notification_state))
            if any(target.resolve() == source.resolve() for source in protected):
                raise upstox.UpstoxDataError("Output path must differ from registry, config, journal and notification-state inputs")
            if target.exists() or target.is_symlink():
                raise upstox.UpstoxDataError("Output path already exists; refusing to overwrite scan report")
        if args.journal and args.limit is not None:
            raise upstox.UpstoxDataError(
                "--journal requires a complete-universe scan; remove --limit"
            )
        if args.journal and args.strategy != "orb":
            raise upstox.UpstoxDataError("--journal can only be used with --strategy orb")
        if args.telegram_alerts and args.strategy != "orb":
            raise upstox.UpstoxDataError("--telegram-alerts can only be used with --strategy orb")
        if args.telegram_alerts and args.limit is not None:
            raise upstox.UpstoxDataError("--telegram-alerts requires a complete-universe scan; remove --limit")
        exchanges = market.selected_exchanges(args.exchange)
        rows = load_registry(args.registry, exchanges)
        config = load_config(args.config)
        settings = build_plan_settings(config)
        ledger_path = pathlib.Path(config.get("paper_ledger_path", str(HERE / "paper_ledger.json")))
        if not ledger_path.is_absolute():
            ledger_path = pathlib.Path.cwd() / ledger_path
        risk_limits = config.get("risk_limits") or {}
        ledger_state = paper_ledger.load_ledger(ledger_path)
        daily_gate = paper_ledger.check_daily_limits(ledger_state, risk_limits)
        holidays = {
            exchange: sorted(market.load_holidays(config, exchange))
            for exchange in ("NSE", "BSE")
        }
        report = run_scan(rows, args.interval, args.strategy, args.from_date,
                          args.to_date, args.limit, plan_settings=settings,
                          daily_risk_gate=daily_gate, holidays=holidays)
        journal_result = None
        if args.journal:
            journal_result = journal_scan_report(report, args.journal)
        if journal_result is not None:
            report["signal_journal"] = journal_result
        if args.telegram_alerts:
            alert_spec = importlib.util.spec_from_file_location("india_alerts", HERE / "alerts.py")
            telegram_alerts = importlib.util.module_from_spec(alert_spec)
            alert_spec.loader.exec_module(telegram_alerts)
            try:
                report["telegram_notifications"] = telegram_alerts.dispatch_scan_telegram(
                    report, args.notification_state
                )
            except telegram_alerts.AlertError as exc:
                # Notification failure must not alter the scan or trading decision.
                report["telegram_notification_error"] = str(exc)
        rendered = json.dumps(report, indent=2)
        if args.out:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        print(rendered)
        return 0 if report["results"] and not report["errors"] else 1
    except (upstox.UpstoxDataError, paper_ledger.PaperLedgerError) as exc:
        print("scan_upstox.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

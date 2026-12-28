#!/usr/bin/env python3
"""Read-only Upstox historical ORB backtest runner with chronological holdout."""
import argparse
import datetime
import importlib.util
import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


upstox = _load("upstox_data", "upstox_data.py")
backtest = _load("backtest_orb", "backtest_orb.py")
market_calendar = _load("market_calendar", "market_calendar.py")
corporate_actions = _load("corporate_actions", "corporate_actions.py")
point_in_time_universe = _load("point_in_time_universe", "point_in_time_universe.py")
point_in_time_universe = _load("point_in_time_universe", "point_in_time_universe.py")


def month_chunks(start, end):
    """Yield inclusive date chunks no longer than one calendar month."""
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            next_month = datetime.date(cursor.year + 1, 1, 1)
        else:
            next_month = datetime.date(cursor.year, cursor.month + 1, 1)
        chunk_end = min(end, next_month - datetime.timedelta(days=1))
        yield cursor, chunk_end
        cursor = chunk_end + datetime.timedelta(days=1)


def load_inputs(registry_path, config_path, exchange="NSE", limit=None):
    try:
        registry = json.loads(pathlib.Path(registry_path).read_text(encoding="utf-8"))
        config = json.loads(pathlib.Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise upstox.UpstoxDataError("Cannot read registry/config JSON: %s" % exc)
    if not isinstance(config, dict) or config.get("paper") is not True or config.get("live_trading_enabled") is not False:
        raise upstox.UpstoxDataError("Historical backtest requires paper=true and live_trading_enabled=false")
    if not isinstance(registry, list):
        raise upstox.UpstoxDataError("Instrument registry must be a JSON array")
    selected, seen = [], set()
    tick_sizes = config.get("instrument_tick_sizes", {})
    if tick_sizes is None:
        tick_sizes = {}
    if not isinstance(tick_sizes, dict):
        raise upstox.UpstoxDataError("instrument_tick_sizes must be a JSON object")
    exchange_rows = [row for row in registry
                     if isinstance(row, dict) and str(row.get("exchange", "")).upper() == exchange]
    if not exchange_rows:
        raise upstox.UpstoxDataError("Instrument registry contains no %s rows" % exchange)
    for row in exchange_rows:
        symbol = str(row.get("symbol") or "").upper()
        if not symbol:
            raise upstox.UpstoxDataError("%s registry row is missing its symbol" % exchange)
        identity = (exchange, symbol)
        if identity in seen:
            raise upstox.UpstoxDataError("Duplicate registry symbol: %s" % symbol)
        seen.add(identity)
        if not row.get("instrument_key") or row.get("instrument_key_verified") is not True:
            raise upstox.UpstoxDataError("Unverified or missing instrument key for %s:%s" % identity)
        key = upstox._instrument_key(row["instrument_key"], exchange)
        tick_value = row.get("tick_size")
        if tick_value is None:
            tick_value = tick_sizes.get("%s:%s" % identity)
        try:
            tick = float(tick_value)
        except (TypeError, ValueError):
            raise upstox.UpstoxDataError(
                "Missing verified rupee tick size for %s:%s; configure instrument_tick_sizes" % identity
            )
        if not __import__("math").isfinite(tick) or tick <= 0:
            raise upstox.UpstoxDataError("Tick size must be finite and positive for %s:%s" % identity)
        selected.append({"exchange": exchange, "symbol": symbol, "instrument_key": key, "tick_size": tick})
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        raise upstox.UpstoxDataError("No verified %s instruments with rupee tick sizes found" % exchange)
    return selected, config


def fetch_period(rows, start, end, interval=5, pause_seconds=0.25):
    bars, errors = [], []
    chunks = list(month_chunks(start, end))
    for row in rows:
        for chunk_start, chunk_end in chunks:
            try:
                candles = upstox.fetch_historical_candles(
                    row["instrument_key"], row["exchange"],
                    chunk_start.isoformat(), chunk_end.isoformat(), interval
                )
                for candle in candles:
                    candle["symbol"] = row["symbol"]
                bars.extend(candles)
            except upstox.UpstoxDataError as exc:
                errors.append({"exchange": row["exchange"], "symbol": row["symbol"],
                               "from": chunk_start.isoformat(), "to": chunk_end.isoformat(),
                               "error": str(exc)})
            if pause_seconds:
                time.sleep(pause_seconds)
    return bars, errors


def cost_sensitivity(bars, rows, base, scenarios=None, session_calendar=None):
    """Replay identical bars with cost-only stress multipliers; strategy stays fixed."""
    scenarios = scenarios or (("BASELINE", 1.0), ("COSTS_1_5X", 1.5), ("COSTS_2X", 2.0))
    tick_sizes = {"%s:%s" % (row["exchange"], row["symbol"]): row["tick_size"] for row in rows}
    results = []
    seen = set()
    for name, multiplier in scenarios:
        if not isinstance(name, str) or not name or name in seen:
            raise upstox.UpstoxDataError("Sensitivity scenario names must be unique non-empty strings")
        seen.add(name)
        try:
            multiplier = float(multiplier)
        except (TypeError, ValueError):
            raise upstox.UpstoxDataError("Sensitivity multipliers must be numeric")
        if not __import__("math").isfinite(multiplier) or multiplier < 1:
            raise upstox.UpstoxDataError("Sensitivity multipliers must be finite and at least 1")
        assumptions = dict(base)
        assumptions["estimated_round_trip_cost_inr"] *= multiplier
        assumptions["slippage_per_share_inr"] *= multiplier
        report = backtest.run_backtest(bars, tick_size=tick_sizes,
                                       session_calendar=session_calendar, **assumptions)
        results.append({
            "scenario": name,
            "cost_multiplier": multiplier,
            "estimated_round_trip_cost_inr": round(assumptions["estimated_round_trip_cost_inr"], 4),
            "slippage_per_share_inr": round(assumptions["slippage_per_share_inr"], 4),
            "metrics": report["metrics"],
            "trades": report["trades"],
            "skipped": report["skipped"],
        })
    return results


def validation_summary(development, out_of_sample):
    """Describe holdout evidence without tuning or issuing a profitability verdict."""
    dev = development.get("metrics") or {}
    holdout = out_of_sample.get("metrics") or {}
    fields = ("win_rate_pct", "profit_factor", "expectancy_inr", "average_r",
              "max_drawdown_inr", "max_consecutive_losses")
    comparisons = {}
    for field in fields:
        left, right = dev.get(field), holdout.get(field)
        delta = round(right - left, 4) if isinstance(left, (int, float)) and isinstance(right, (int, float)) else None
        comparisons[field] = {"development": left, "out_of_sample": right,
                              "out_of_sample_minus_development": delta}
    flags = []
    count = int(holdout.get("trade_count", 0) or 0)
    if count == 0:
        flags.append("NO_OUT_OF_SAMPLE_TRADES")
    elif count < 30:
        flags.append("SMALL_OUT_OF_SAMPLE_SAMPLE")
    if float(holdout.get("net_pnl_inr", 0) or 0) < 0:
        flags.append("OUT_OF_SAMPLE_NET_LOSS")
    profit_factor = holdout.get("profit_factor")
    if isinstance(profit_factor, (int, float)) and profit_factor < 1:
        flags.append("OUT_OF_SAMPLE_PROFIT_FACTOR_BELOW_1")
    if float(holdout.get("expectancy_inr", 0) or 0) < 0:
        flags.append("OUT_OF_SAMPLE_NEGATIVE_EXPECTANCY")
    return {"development_trade_count": int(dev.get("trade_count", 0) or 0),
            "out_of_sample_trade_count": count, "comparisons": comparisons,
            "flags": flags,
            "interpretation": "Descriptive diagnostics only. A small or empty holdout is inconclusive; positive historical metrics do not establish future profitability."}



def run_split_backtest(rows, config, from_date, to_date, split_date, interval=5,
                       pause_seconds=0.25, session_calendar=None, corporate_actions_doc=None, universe_doc=None):
    if not (from_date <= split_date < to_date):
        raise upstox.UpstoxDataError("--split-date must be within the range and leave at least one out-of-sample day")
    bars, errors = fetch_period(rows, from_date, to_date, interval, pause_seconds)
    if errors:
        raise upstox.UpstoxDataError(
            "Historical data retrieval incomplete (%s failed requests); refusing partial-universe performance report" % len(errors)
        )
    universe_metadata = {\n        "mode": "CURRENT_REGISTRY_SNAPSHOT",\n        "name": None,\n        "coverage_verified": False,\n        "historical_membership_reconstructed": False,\n        "survivorship_bias_possible": True,\n    }\n    if universe_doc is not None:\n        try:\n            validated_universe = point_in_time_universe.validate_universe(\n                universe_doc, exchange=rows[0]["exchange"],\n                start_date=from_date, end_date=to_date\n            )\n            bars = point_in_time_universe.filter_bars_to_membership(bars, validated_universe)\n            universe_metadata = {\n                "mode": "VERIFIED_POINT_IN_TIME_MEMBERSHIP",\n                "name": validated_universe["universe_name"],\n                "coverage_verified": True,\n                "coverage_from": validated_universe["coverage_from"].isoformat(),\n                "coverage_to": validated_universe["coverage_to"].isoformat(),\n                "membership_source": validated_universe["coverage_source"],\n                "historical_membership_reconstructed": True,\n                "survivorship_bias_possible": False,\n                "warning": "Membership completeness is asserted by the supplied verified archive; price-history survivorship, delisting data, corporate actions and symbol identity still require separate validation.",\n            }\n        except point_in_time_universe.UniverseError as exc:\n            raise upstox.UpstoxDataError(str(exc))\n    universe_metadata = {
        "mode": "CURRENT_REGISTRY_SNAPSHOT",
        "name": None,
        "coverage_verified": False,
        "historical_membership_reconstructed": False,
        "survivorship_bias_possible": True,
    }
    if universe_doc is not None:
        try:
            validated_universe = point_in_time_universe.validate_universe(
                universe_doc, exchange=rows[0]["exchange"],
                start_date=from_date, end_date=to_date
            )
            bars = point_in_time_universe.filter_bars_to_membership(bars, validated_universe)
            universe_metadata = {
                "mode": "VERIFIED_POINT_IN_TIME_MEMBERSHIP",
                "name": validated_universe["universe_name"],
                "coverage_verified": True,
                "coverage_from": validated_universe["coverage_from"].isoformat(),
                "coverage_to": validated_universe["coverage_to"].isoformat(),
                "membership_source": validated_universe["coverage_source"],
                "historical_membership_reconstructed": True,
                "survivorship_bias_possible": False,
                "warning": "Membership completeness is an operator assertion; price-history survivorship and identity risks remain separate.",
            }
        except point_in_time_universe.UniverseError as exc:
            raise upstox.UpstoxDataError(str(exc))
    action_config = config.get("corporate_actions_adjustment") or {}
    if not isinstance(action_config, dict):
        raise upstox.UpstoxDataError("corporate_actions_adjustment must be a JSON object")
    adjustment_enabled = action_config.get("enabled", False)
    if not isinstance(adjustment_enabled, bool):
        raise upstox.UpstoxDataError("corporate_actions_adjustment.enabled must be boolean")
    adjustment_metadata = {
        "status": "DISABLED",
        "event_count": 0,
        "adjusted_candle_count": 0,
        "adjusted_event_ids": [],
        "dividend_adjustments": "NOT_APPLIED",
    }
    if adjustment_enabled:
        if corporate_actions_doc is None:
            raise upstox.UpstoxDataError("Corporate-action adjustment is enabled but no --corporate-actions file was supplied")
        try:
            bars, adjustment_metadata = corporate_actions.apply_split_bonus_adjustments(
                bars, corporate_actions_doc,
                action_config.get("source_price_adjustment_status", "UNKNOWN")
            )
        except corporate_actions.CorporateActionError as exc:
            raise upstox.UpstoxDataError(str(exc))
    elif corporate_actions_doc is not None:
        raise upstox.UpstoxDataError("A corporate-actions file was supplied while adjustment is disabled")
    risk = config.get("risk_limits") or {}
    costs = config.get("trade_plan_cost_estimates") or {}
    required = (config.get("capital_inr"), risk.get("max_loss_per_trade_inr"),
                risk.get("max_daily_loss_inr"), costs.get("estimated_round_trip_cost_inr"),
                costs.get("slippage_per_share_inr"))
    if any(value is None for value in required):
        raise upstox.UpstoxDataError("Capital, per-trade risk, daily loss cap and cost assumptions must be configured")
    base = {
        "capital_inr": config["capital_inr"],
        "max_loss_per_trade_inr": risk["max_loss_per_trade_inr"],
        "max_daily_loss_inr": risk["max_daily_loss_inr"],
        "max_trades_per_day": risk.get("max_trades_per_day", 2),
        "max_position_value_inr": risk.get("max_position_value_inr"),
        "max_portfolio_exposure_inr": risk.get("max_portfolio_exposure_inr"),
        "estimated_round_trip_cost_inr": costs["estimated_round_trip_cost_inr"],
        "slippage_per_share_inr": costs["slippage_per_share_inr"],
        "interval_minutes": interval,
    }
    def evaluate(period_bars):
        tick_sizes = {"%s:%s" % (row["exchange"], row["symbol"]): row["tick_size"] for row in rows}
        args = dict(base, tick_size=tick_sizes)
        return backtest.run_backtest(period_bars, session_calendar=session_calendar, **args)
    development = [b for b in bars if datetime.date.fromisoformat(b["timestamp"][:10]) <= split_date]
    holdout = [b for b in bars if datetime.date.fromisoformat(b["timestamp"][:10]) > split_date]
    sensitivity = {
        "method": "Re-run identical historical bars; multiply only round-trip cost and per-share slippage assumptions.",
        "scenarios": ["BASELINE", "COSTS_1_5X", "COSTS_2X"],
        "development": cost_sensitivity(development, rows, base, session_calendar=session_calendar),
        "out_of_sample": cost_sensitivity(holdout, rows, base, session_calendar=session_calendar),
        "warning": "Stress multipliers are scenario analysis, not broker fee quotes or parameter optimization. Strategy and risk limits remain unchanged.",
    }
    development_report = evaluate(development)
    holdout_report = evaluate(holdout)
    return {
        "strategy": "ORB", "provider": "Upstox historical candles",
        "exchange": rows[0]["exchange"], "interval_minutes": interval,
        "date_range": {"from": from_date.isoformat(), "to": to_date.isoformat()},
        "split": {"development_through": split_date.isoformat(),
                  "out_of_sample_from": (split_date + datetime.timedelta(days=1)).isoformat()},
        "assumptions": base,
        "development": development_report,
        "out_of_sample": holdout_report,
        "cost_sensitivity": sensitivity,
        "validation": validation_summary(development_report, holdout_report),
        "data_quality": {
            "price_adjustment_status": "SPLIT_BONUS_ADJUSTED_BY_PROJECT" if adjustment_enabled else "UNKNOWN",
            "corporate_actions_modeled": adjustment_enabled,
            "corporate_actions_adjustment": adjustment_metadata,
            "universe_source": universe_metadata["mode"],
            "universe": universe_metadata,
            "historical_universe_membership_reconstructed": universe_metadata["historical_membership_reconstructed"],
            "survivorship_bias_possible": universe_metadata["survivorship_bias_possible"],
            "session_calendar_policy": "UPSTOX_CALENDAR_EXCLUSIONS" if session_calendar else "WEEKENDS_ONLY_NO_HOLIDAY_CALENDAR",
            "special_or_shortened_sessions_modeled": False,
            "exchange_holiday_calendar_verified": bool(session_calendar),
            "zero_volume_candle_policy": "PRESERVED_UNVERIFIED_BACKTEST_REJECTS_AFFECTED_CANDIDATES",
            "zero_volume_candle_count": sum(1 for bar in bars if int(bar.get("volume", 0)) == 0),
        },
        "paper": True, "live_trading_enabled": False,
        "execution": "HISTORICAL_SIMULATION_ONLY",
        "warning": "Out-of-sample results are meaningful only if strategy parameters were fixed before reviewing this period. This is not a profitability forecast.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only Upstox historical ORB backtest")
    parser.add_argument("--registry", default=str(HERE / "instruments.nifty50.json"))
    parser.add_argument("--config", default=str(HERE / "india_config.json"))
    parser.add_argument("--exchange", choices=("NSE",), default="NSE")
    parser.add_argument("--from-date", required=True)
    parser.add_argument("--to-date", required=True)
    parser.add_argument("--split-date", required=True, help="Last development-period date; later dates are untouched holdout")
    parser.add_argument("--interval", type=int, choices=(5,), default=5)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--pause-seconds", type=float, default=0.25)
    parser.add_argument("--calendar", help="Validated Upstox calendar JSON from fetch_market_calendar.py")
    parser.add_argument("--corporate-actions", help="Verified split/bonus events JSON; requires config opt-in")
    parser.add_argument("--universe", help="Verified point-in-time universe membership JSON; without it, snapshot survivorship bias remains possible")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        start = datetime.date.fromisoformat(args.from_date)
        end = datetime.date.fromisoformat(args.to_date)
        split = datetime.date.fromisoformat(args.split_date)
        if end < start or args.pause_seconds < 0 or (args.limit is not None and args.limit < 1):
            raise upstox.UpstoxDataError("Invalid date range, pause, or symbol limit")
        rows, config = load_inputs(args.registry, args.config, args.exchange, None if args.universe else args.limit)
        calendar = None
        if args.calendar:
            try:
                calendar_doc = json.loads(pathlib.Path(args.calendar).read_text(encoding="utf-8"))
                calendar = market_calendar.validate_calendar(calendar_doc)
            except (OSError, ValueError) as exc:
                raise upstox.UpstoxDataError("Cannot read or validate market calendar: %s" % exc)
            if calendar["year"] != start.year or calendar["year"] != end.year:
                raise upstox.UpstoxDataError(
                    "The supplied Upstox calendar covers %s only; date range must remain within that year" %
                    calendar["year"]
                )
        corporate_actions_doc = None
        if args.corporate_actions:
            try:
                corporate_actions_doc = json.loads(
                    pathlib.Path(args.corporate_actions).read_text(encoding="utf-8")
                )
            except (OSError, ValueError) as exc:
                raise upstox.UpstoxDataError("Cannot read corporate-actions file: %s" % exc)
        universe_doc = None
        if args.universe:
            try:
                universe_doc = json.loads(pathlib.Path(args.universe).read_text(encoding="utf-8"))
                validated = point_in_time_universe.validate_universe(
                    universe_doc, exchange=args.exchange, start_date=start, end_date=end
                )
                point_rows = point_in_time_universe.rows_for_period(validated, start, end)
                identities_by_symbol = {}
                for member in point_rows:
                    identities_by_symbol.setdefault(member["symbol"], set()).add(member["instrument_key"])
                changed_identity = [symbol for symbol, keys in identities_by_symbol.items() if len(keys) > 1]
                if changed_identity:
                    raise upstox.UpstoxDataError(
                        "Multiple instrument identities for ticker(s) %s in requested period; split the backtest at identity boundaries and use separate verified price histories" %
                        ", ".join(sorted(changed_identity))
                    )
                unique_members = {}
                for member in point_rows:
                    unique_members[(member["exchange"], member["symbol"], member["instrument_key"])] = member
                point_rows = list(unique_members.values())
                registry_ticks = {"%s:%s" % (row["exchange"], row["symbol"]): row["tick_size"] for row in rows}
                tick_map = config.get("instrument_tick_sizes") or {}
                rows = []
                for item in point_rows:
                    tick = tick_map.get("%s:%s" % (item["exchange"], item["symbol"]),
                                        registry_ticks.get("%s:%s" % (item["exchange"], item["symbol"])))
                    try:
                        tick = float(tick)
                    except (TypeError, ValueError):
                        raise upstox.UpstoxDataError(
                            "Missing verified rupee tick size for point-in-time member %s; configure instrument_tick_sizes" %
                            item["symbol"]
                        )
                    if not __import__("math").isfinite(tick) or tick <= 0:
                        raise upstox.UpstoxDataError("Tick size must be finite and positive for point-in-time member %s" % item["symbol"])
                    item["tick_size"] = tick
                    rows.append(item)
                if args.limit is not None:
                    rows = rows[:args.limit]
                if not rows:
                    raise upstox.UpstoxDataError("No point-in-time members selected for requested period")
            except (OSError, ValueError) as exc:
                if isinstance(exc, upstox.UpstoxDataError):
                    raise
                raise upstox.UpstoxDataError("Cannot read or validate point-in-time universe: %s" % exc)
        report = run_split_backtest(rows, config, start, end, split, args.interval,
                                    args.pause_seconds, calendar, corporate_actions_doc, universe_doc)
        rendered = json.dumps(report, indent=2)
        if args.out:
            pathlib.Path(args.out).write_text(rendered + "\n", encoding="utf-8")
        print(rendered)
        return 0
    except (upstox.UpstoxDataError, backtest.BacktestError) as exc:
        print("backtest_upstox.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

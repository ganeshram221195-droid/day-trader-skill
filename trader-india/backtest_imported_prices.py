#!/usr/bin/env python3
"""Offline ORB replay for imported prices that passed the identity gate.

No network access, broker account access, or order endpoints are used.
"""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backtest = _load("backtest_orb", "backtest_orb.py")
calendar_module = _load("market_calendar", "market_calendar.py")
identity_module = _load("validate_historical_price_identity", "validate_historical_price_identity.py")
point_in_time_universe = _load("point_in_time_universe", "point_in_time_universe.py")
corporate_actions = _load("corporate_actions", "corporate_actions.py")


class ImportedBacktestError(ValueError):
    pass


def _read_json(path, label):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ImportedBacktestError("Cannot read %s JSON: %s" % (label, exc))


def _positive(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ImportedBacktestError("%s must be a JSON number" % label)
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ImportedBacktestError("%s must be numeric" % label)
    if not math.isfinite(number) or number <= 0:
        raise ImportedBacktestError("%s must be positive and finite" % label)
    return number


def _session_coverage_diagnostic(validated_universe, validated_calendar, candles,
                                exchange, start, end):
    """Count observed bars against weekdays without trusting unverified holidays.

    The calendar is schema-validated but not authenticated or completeness-
    certified. Its entries must never suppress candidate missing sessions.
    """
    observed_counts = {}
    for row in candles:
        key = (row.get("exchange"), row.get("isin"),
               datetime.datetime.fromisoformat(row["timestamp"]).astimezone(backtest.IST).date())
        observed_counts[key] = observed_counts.get(key, 0) + 1
    # Calendar exclusions are not authoritative until source and full-year
    # completeness have independent evidence. Count every weekday as a
    # candidate so an unverified holiday cannot hide a possible data gap.
    # Five-minute NSE/BSE regular sessions have 75 candidate bars. This is
    # only a diagnostic baseline: special sessions and provider omissions
    # remain unresolved, so a short count is not assigned a cause.
    expected_bars_per_regular_session = 75
    members = []
    total_expected = total_observed = total_partial = 0
    missing_examples = []
    partial_examples = []
    for member in validated_universe["memberships"]:
        first = max(member["effective_from"], start)
        last = min(member["effective_to"], end)
        if first > last:
            continue
        expected_dates = []
        day = first
        while day <= last:
            if day.weekday() < 5:
                expected_dates.append(day)
            day += datetime.timedelta(days=1)
        counts = {
            day: observed_counts.get((exchange, member["isin"], day), 0)
            for day in expected_dates
        }
        observed_dates = [day for day, count in counts.items() if count]
        missing_dates = [day for day, count in counts.items() if not count]
        partial_dates = [
            day for day, count in counts.items()
            if 0 < count < expected_bars_per_regular_session
        ]
        total_expected += len(expected_dates)
        total_observed += len(observed_dates)
        total_partial += len(partial_dates)
        for missing_day in missing_dates:
            if len(missing_examples) < 100:
                missing_examples.append({
                    "exchange": exchange, "symbol": member["symbol"],
                    "isin": member["isin"], "date": missing_day.isoformat(),
                })
        for partial_day in partial_dates:
            if len(partial_examples) < 100:
                partial_examples.append({
                    "exchange": exchange, "symbol": member["symbol"],
                    "isin": member["isin"], "date": partial_day.isoformat(),
                    "observed_bars": counts[partial_day],
                    "expected_regular_session_bars": expected_bars_per_regular_session,
                })
        members.append({
            "exchange": exchange, "symbol": member["symbol"], "isin": member["isin"],
            "candidate_session_count": len(expected_dates),
            "observed_session_count": len(observed_dates),
            "sessions_without_observed_candles": len(missing_dates),
            "sessions_with_fewer_than_candidate_regular_session_bars": len(partial_dates),
        })
    missing_total = total_expected - total_observed
    return {
        "basis": "WEEKDAYS_ONLY_UNVERIFIED_CALENDAR_ENTRIES_NOT_USED",
        "calendar_entries_used_to_suppress_missing_sessions": False,
        "calendar_source_authenticity_verified": False,
        "candidate_sessions": total_expected,
        "sessions_with_observed_candles": total_observed,
        "sessions_without_observed_candles": missing_total,
        "expected_bars_per_candidate_regular_session": expected_bars_per_regular_session,
        "sessions_with_fewer_than_candidate_regular_session_bars": total_partial,
        "partial_session_examples_truncated": total_partial > len(partial_examples),
        "partial_session_examples": partial_examples,
        "missing_session_examples_truncated": missing_total > len(missing_examples),
        "missing_session_examples": missing_examples,
        "calendar_completeness_verified": False,
        "price_history_completeness_verified": False,
        "status": "OBSERVED_SESSION_GAPS" if missing_total or total_partial else "NO_GAPS_AGAINST_CANDIDATE_SESSIONS",
        "members": members,
        "warning": "Candidate sessions are derived from weekdays and the supplied calendar only. Missing or short observations may reflect holidays, suspensions, halts, special sessions, listing history, no trades, or provider omissions. The 75-bar baseline is a regular-session heuristic, not proof of exchange-session or price-history completeness.",
    }


def run_imported_backtest(dataset, universe, config, calendar_doc,
                          from_date, to_date, split_date,
                          corporate_actions_doc=None):
    if not isinstance(config, dict) or config.get("paper") is not True or config.get("live_trading_enabled") is not False:
        raise ImportedBacktestError("Backtest requires paper=true and live_trading_enabled=false")
    capital = _positive(config.get("capital_inr"), "capital_inr")
    risk = config.get("risk_limits")
    costs = config.get("trade_plan_cost_estimates")
    if not isinstance(risk, dict) or not isinstance(costs, dict):
        raise ImportedBacktestError("risk_limits and trade_plan_cost_estimates must be objects")
    max_risk = _positive(risk.get("max_loss_per_trade_inr"), "max_loss_per_trade_inr")
    daily_loss = _positive(risk.get("max_daily_loss_inr"), "max_daily_loss_inr")
    if capital > 25000 or max_risk > 250 or daily_loss > 500:
        raise ImportedBacktestError("Config exceeds project limits: capital ₹25,000, per-trade risk ₹250, daily loss ₹500")
    if risk.get("max_position_value_inr") is not None and _positive(
            risk["max_position_value_inr"], "max_position_value_inr") > 25000:
        raise ImportedBacktestError("max_position_value_inr exceeds ₹25,000 project ceiling")
    if risk.get("max_portfolio_exposure_inr") is not None and _positive(
            risk["max_portfolio_exposure_inr"], "max_portfolio_exposure_inr") > 25000:
        raise ImportedBacktestError("max_portfolio_exposure_inr exceeds ₹25,000 project ceiling")

    identity_marker = dataset.get("identity_validation") if isinstance(dataset, dict) else None
    if not isinstance(identity_marker, dict) or identity_marker.get("status") != "PASSED":
        raise ImportedBacktestError("Dataset must first pass validate_historical_price_identity.py")
    if dataset.get("interval_minutes") != 5:
        raise ImportedBacktestError("This ORB replay currently supports only 5-minute imported candles")
    report, validated_dataset = identity_module.validate_price_dataset(universe, dataset)
    if not report["identity_validation_passed"] or validated_dataset is None:
        raise ImportedBacktestError("Price identity revalidation failed; refusing to backtest")

    try:
        if not all(isinstance(value, str) for value in (from_date, to_date, split_date)):
            raise ValueError("dates must be strings")
        start = datetime.date.fromisoformat(from_date)
        end = datetime.date.fromisoformat(to_date)
        split = datetime.date.fromisoformat(split_date)
        if any(parsed.isoformat() != raw for parsed, raw in
               ((start, from_date), (end, to_date), (split, split_date))):
            raise ValueError("dates must be canonical")
    except (TypeError, ValueError):
        raise ImportedBacktestError("from_date, to_date and split_date must use canonical YYYY-MM-DD strings")
    if end <= start or not (start <= split < end):
        raise ImportedBacktestError("Date range must be valid and split_date must leave an out-of-sample period")
    try:
        validated_universe = point_in_time_universe.validate_universe(
            universe, exchange=report["exchange"], start_date=start, end_date=end
        )
    except point_in_time_universe.UniverseError as exc:
        raise ImportedBacktestError("Point-in-time universe does not cover the requested backtest: %s" % exc)

    validated_calendar = calendar_module.validate_calendar(calendar_doc)
    if start.year != end.year or validated_calendar["year"] != start.year:
        raise ImportedBacktestError("A single-year authoritative exchange calendar matching the requested period is required")
    exchange = report["exchange"]
    calendar_exchange = validated_calendar["exchanges"][exchange]
    listed_nonstandard_dates = (
        calendar_exchange["closed_dates"]
        | set(calendar_exchange["special_sessions"])
    )
    bars = []
    seen_instruments = set()
    for index, candle in enumerate(validated_dataset["candles"]):
        stamp = datetime.datetime.fromisoformat(candle["timestamp"])
        day = stamp.astimezone(backtest.IST).date()
        if day < start or day > end:
            raise ImportedBacktestError(
                "Dataset candle %d falls outside requested date range; create a range-specific validated dataset rather than silently dropping rows" % (index + 1)
            )
        if day.isoformat() in listed_nonstandard_dates:
            raise ImportedBacktestError(
                "Dataset candle %d falls on a date listed as closed or special by the unverified calendar; refusing to use it" % (index + 1)
            )
        if candle.get("exchange") != exchange:
            raise ImportedBacktestError("Mixed exchanges are not supported")
        if not all(field in candle for field in ("open", "high", "low", "close", "volume")):
            raise ImportedBacktestError("Candle %d is missing OHLCV fields" % (index + 1))
        isin = candle.get("isin")
        if not isinstance(isin, str) or not isin:
            raise ImportedBacktestError("Every candle requires a verified ISIN for instrument-specific tick-size lookup")
        seen_instruments.add(isin)
        bars.append(dict(candle))
    if not bars:
        raise ImportedBacktestError("No candles fall within the requested backtest period")

    tick_map = config.get("instrument_tick_sizes")
    if not isinstance(tick_map, dict):
        raise ImportedBacktestError("instrument_tick_sizes must be a JSON object")
    ticks = {}
    for isin in sorted(seen_instruments):
        key = "%s:%s" % (exchange, isin)
        ticks[key] = _positive(tick_map.get(key), "verified rupee tick size for " + key)

    adjustment_status = dataset.get("price_adjustment_status", "UNKNOWN")
    action_config = config.get("corporate_actions_adjustment", {})
    if not isinstance(action_config, dict):
        raise ImportedBacktestError("corporate_actions_adjustment must be an object")
    adjustment_enabled = action_config.get("enabled", False)
    if not isinstance(adjustment_enabled, bool):
        raise ImportedBacktestError("corporate_actions_adjustment.enabled must be boolean")
    adjustment_metadata = {"status": "PROVIDER_ADJUSTED_VERIFIED", "event_count": 0}
    if adjustment_status == "UNKNOWN":
        raise ImportedBacktestError("Price adjustment status is UNKNOWN; independently verify provider treatment before backtesting")
    if adjustment_status == "ADJUSTED_VERIFIED":
        if adjustment_enabled or corporate_actions_doc is not None:
            raise ImportedBacktestError("Do not apply project adjustments to provider-adjusted data")
    elif adjustment_status == "UNADJUSTED_VERIFIED":
        if not adjustment_enabled or corporate_actions_doc is None:
            raise ImportedBacktestError("Verified unadjusted prices require enabled, verified split/bonus corporate-action data")
        try:
            bars, adjustment_metadata = corporate_actions.apply_split_bonus_adjustments(
                bars, corporate_actions_doc,
                action_config.get("source_price_adjustment_status", "UNKNOWN")
            )
        except corporate_actions.CorporateActionError as exc:
            raise ImportedBacktestError(str(exc))
    else:
        raise ImportedBacktestError("Unsupported price_adjustment_status")

    required_costs = {
        "estimated_round_trip_cost_inr": costs.get("estimated_round_trip_cost_inr"),
        "slippage_per_share_inr": costs.get("slippage_per_share_inr"),
    }
    fixed_cost = required_costs["estimated_round_trip_cost_inr"]
    slippage = required_costs["slippage_per_share_inr"]
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           for value in (fixed_cost, slippage)):
        raise ImportedBacktestError("Cost assumptions must be JSON numbers")
    try:
        fixed_cost, slippage = float(fixed_cost), float(slippage)
    except (OverflowError, TypeError, ValueError):
        raise ImportedBacktestError("Cost assumptions must be numeric")
    if not math.isfinite(fixed_cost) or fixed_cost < 0 or not math.isfinite(slippage) or slippage < 0:
        raise ImportedBacktestError("Cost assumptions must be finite and non-negative")

    max_trades = risk.get("max_trades_per_day", 2)
    if isinstance(max_trades, bool) or not isinstance(max_trades, int) or max_trades <= 0:
        raise ImportedBacktestError("max_trades_per_day must be a positive JSON integer")

    base = {
        "capital_inr": capital,
        "max_loss_per_trade_inr": max_risk,
        "max_daily_loss_inr": daily_loss,
        "max_trades_per_day": max_trades,
        "max_position_value_inr": risk.get("max_position_value_inr", 25000),
        "max_portfolio_exposure_inr": risk.get("max_portfolio_exposure_inr"),
        "estimated_round_trip_cost_inr": fixed_cost,
        "slippage_per_share_inr": slippage,
        "interval_minutes": 5,
    }
    def replay(period_bars, cost_multiplier=1.0):
        args = dict(base)
        args["estimated_round_trip_cost_inr"] *= cost_multiplier
        args["slippage_per_share_inr"] *= cost_multiplier
        # Do not let an unauthenticated calendar change the replay's
        # session set. The weekday-only fallback is conservative for analysis;
        # bars on calendar-listed closed/special dates were rejected above.
        return backtest.run_backtest(
            period_bars, tick_size=ticks, session_calendar=None, **args
        )

    development = [bar for bar in bars
                   if datetime.datetime.fromisoformat(bar["timestamp"]).astimezone(backtest.IST).date() <= split]
    holdout = [bar for bar in bars
               if datetime.datetime.fromisoformat(bar["timestamp"]).astimezone(backtest.IST).date() > split]
    if not development:
        raise ImportedBacktestError("No validated candles exist in the development period")
    if not holdout:
        raise ImportedBacktestError("No validated candles exist in the out-of-sample period")
    dev_report = replay(development)
    holdout_report = replay(holdout)
    sensitivity = {}
    for label, multiplier in (("BASELINE", 1.0), ("COSTS_1_5X", 1.5), ("COSTS_2X", 2.0)):
        sensitivity[label] = {
            "development": replay(development, multiplier)["metrics"],
            "out_of_sample": replay(holdout, multiplier)["metrics"],
            "cost_multiplier": multiplier,
        }
    session_coverage = _session_coverage_diagnostic(
        validated_universe, validated_calendar, bars, exchange, start, end
    )
    return {
        "schema_version": 1,
        "strategy": "ORB",
        "signal_confirmation": dev_report["signal_confirmation"],
        "opening_range_minutes": dev_report["opening_range_minutes"],
        "ambiguity_policy": dev_report["ambiguity_policy"],
        "provider": dataset.get("provider", "unknown"),
        "exchange": exchange,
        "interval_minutes": 5,
        "date_range": {"from": start.isoformat(), "to": end.isoformat()},
        "split": {"development_through": split.isoformat(),
                  "out_of_sample_from": (split + datetime.timedelta(days=1)).isoformat()},
        "assumptions": base,
        "development": dev_report,
        "out_of_sample": holdout_report,
        "cost_sensitivity": sensitivity,
        "data_provenance": dataset.get("source"),
        "identity_validation": report,
        "universe": {
            "name": report["universe_name"],
            "membership_archive_schema_validated": True,
            "membership_intervals_validated": True,
            "membership_archive_validated": False,
            "membership_coverage_claimed_verified": universe.get("coverage_verified") is True,
            "membership_coverage_verified": False,
            "source_manifest_structurally_complete": validated_universe[
                "source_manifest_structurally_complete"
            ],
            "source_evidence_content_verified": False,
            "price_history_coverage_verified": False,
        },
        "price_adjustment_status": adjustment_status,
        "corporate_actions": adjustment_metadata,
        "session_coverage_diagnostic": session_coverage,
        "session_calendar": {"year": validated_calendar["year"], "schema_validated": True,
                             "provider_label": calendar_doc.get("provider", "UNSPECIFIED"),
                             "source_authenticity_verified": False,
                             "calendar_completeness_verified": False,
                             "calendar_entries_used_to_suppress_sessions": False,
                             "listed_closed_or_special_dates_rejected": True},
        "price_history_completeness_verified": False,
        "survivorship_bias_possible": True,
        "research_evidence_status": "INCOMPLETE_PRICE_HISTORY_AND_SURVIVORSHIP_EVIDENCE",
        "paper": True,
        "live_trading_enabled": False,
        "execution": "HISTORICAL_SIMULATION_ONLY",
        "warning": "Exploratory historical simulation only. Identity validation and an exchange calendar do not prove complete price history, source authenticity, or absence of survivorship bias. This is not a profitability forecast."
    }


def _validate_output_path(output_path, input_paths):
    """Reject report destinations that resolve to any source input file."""
    destination = pathlib.Path(output_path).resolve()
    for input_path in input_paths:
        if input_path is None:
            continue
        source = pathlib.Path(input_path).resolve()
        if destination == source:
            raise ImportedBacktestError(
                "Output report path must be distinct from every input file"
            )
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline ORB replay from identity-validated imported historical prices")
    parser.add_argument("--dataset", required=True, help="Identity-validated historical price JSON")
    parser.add_argument("--universe", required=True, help="Verified point-in-time membership archive")
    parser.add_argument("--config", required=True, help="Paper-only research config with verified tick sizes")
    parser.add_argument("--calendar", required=True, help="Verified single-year exchange calendar JSON")
    parser.add_argument("--from-date", required=True)
    parser.add_argument("--to-date", required=True)
    parser.add_argument("--split-date", required=True)
    parser.add_argument("--corporate-actions", help="Verified split/bonus event file when source prices are unadjusted")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = _validate_output_path(
            args.out,
            (args.dataset, args.universe, args.config, args.calendar, args.corporate_actions),
        )
        dataset = _read_json(args.dataset, "dataset")
        universe = _read_json(args.universe, "universe")
        config = _read_json(args.config, "config")
        calendar_doc = _read_json(args.calendar, "calendar")
        action_doc = _read_json(args.corporate_actions, "corporate-actions") if args.corporate_actions else None
        report = run_imported_backtest(
            dataset, universe, config, calendar_doc,
            args.from_date, args.to_date, args.split_date, action_doc
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents silently destroying an earlier research report.
        with output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
        print(json.dumps({"status": "success", "development_trades": report["development"]["metrics"]["trade_count"],
                          "out_of_sample_trades": report["out_of_sample"]["metrics"]["trade_count"],
                          "price_history_completeness_verified": False,
                          "survivorship_bias_possible": True, "output": str(output)}, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print("backtest_imported_prices.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

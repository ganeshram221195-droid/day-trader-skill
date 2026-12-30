#!/usr/bin/env python3
"""Audit historical price coverage against a verified point-in-time universe.

This is a local JSON-only audit. It never infers why a symbol has no candles
and never certifies price-history completeness from observed rows alone.
"""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys
from collections import defaultdict

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("point_in_time_universe", HERE / "point_in_time_universe.py")
point_in_time_universe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(point_in_time_universe)

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class PriceCoverageError(ValueError):
    pass


def _is_finite_number(value):
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _day(value, field):
    if not isinstance(value, str):
        raise PriceCoverageError("%s must be YYYY-MM-DD" % field)
    try:
        parsed = datetime.date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise PriceCoverageError("%s must be YYYY-MM-DD" % field)
    if parsed.isoformat() != str(value):
        raise PriceCoverageError("%s must be YYYY-MM-DD" % field)
    return parsed


def audit_price_coverage(universe_document, dataset, start_date=None, end_date=None, evidence_root=None):
    if not isinstance(dataset, dict) or not isinstance(dataset.get("candles"), list):
        raise PriceCoverageError("Price dataset must be an object with a candles array")
    record_count = dataset.get("record_count")
    if record_count is not None and (
            isinstance(record_count, bool) or not isinstance(record_count, int)
            or record_count != len(dataset["candles"])):
        raise PriceCoverageError("dataset record_count must match the candles array length")
    provider = dataset.get("provider")
    if provider is not None and (not isinstance(provider, str) or not provider.strip()):
        raise PriceCoverageError("dataset provider must be a non-empty string when supplied")
    if not isinstance(universe_document, dict):
        raise PriceCoverageError("Point-in-time universe must be an object")
    declared_exchange = universe_document.get("exchange")
    if not isinstance(declared_exchange, str) or not declared_exchange.strip():
        raise PriceCoverageError("Universe exchange must be a non-empty string")
    try:
        coverage_from = _day(universe_document.get("coverage_from"), "coverage_from")
        coverage_to = _day(universe_document.get("coverage_to"), "coverage_to")
        start = _day(start_date, "start_date") if start_date else coverage_from
        end = _day(end_date, "end_date") if end_date else coverage_to
        validated = point_in_time_universe.validate_universe(
            universe_document, exchange=declared_exchange.strip().upper(),
            start_date=start, end_date=end
        )
    except (point_in_time_universe.UniverseError, AttributeError) as exc:
        raise PriceCoverageError(str(exc))
    evidence_verification = None
    if evidence_root is not None:
        evidence_verification = point_in_time_universe.verify_source_manifest_files(
            universe_document, evidence_root
        )
    evidence_verified = bool(evidence_verification and evidence_verification.get("verified") is True)
    evidence_status = (
        "NOT_CHECKED" if evidence_root is None
        else "VERIFIED" if evidence_verified else "FAILED"
    )
    if end < start:
        raise PriceCoverageError("end_date precedes start_date")

    interval = dataset.get("interval_minutes")
    if interval is not None and (
        isinstance(interval, bool) or not isinstance(interval, int)
        or interval <= 0 or 375 % interval != 0
    ):
        raise PriceCoverageError(
            "dataset interval_minutes must be a positive integer divisor of the 375-minute regular session"
        )

    memberships = []
    for row in validated["memberships"]:
        first = max(row["effective_from"], start)
        last = min(row["effective_to"], end)
        if first <= last:
            memberships.append({
                **row, "audit_from": first, "audit_to": last,
                "candle_count": 0, "observed_dates": set(),
                "first_candle": None, "last_candle": None,
                "identity_unverified_candle_count": 0,
            })
    by_symbol = defaultdict(list)
    for item in memberships:
        by_symbol[(item["exchange"], item["symbol"])].append(item)

    seen = set()
    mismatch_examples = []
    mismatch_count = 0
    unmatched_count = 0
    out_of_membership_count = 0
    irrelevant_count = 0
    for index, raw in enumerate(dataset["candles"]):
        if not isinstance(raw, dict):
            raise PriceCoverageError("candles[%d] must be an object" % index)
        try:
            timestamp_value = raw["timestamp"]
            if not isinstance(timestamp_value, str):
                raise ValueError("timestamp must be a string")
            stamp = datetime.datetime.fromisoformat(timestamp_value)
        except (KeyError, TypeError, ValueError):
            raise PriceCoverageError("candles[%d] requires an ISO timestamp" % index)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise PriceCoverageError("candles[%d] timestamp must include a valid timezone offset" % index)
        raw_prices = [raw.get(field) for field in ("open", "high", "low", "close")]
        if (any(isinstance(value, bool) or not isinstance(value, (int, float))
                or not _is_finite_number(value) or value <= 0 for value in raw_prices)):
            raise PriceCoverageError("candles[%d] has invalid OHLC values" % index)
        open_price, high, low, close = raw_prices
        if high < max(open_price, low, close) or low > min(open_price, high, close):
            raise PriceCoverageError("candles[%d] has invalid OHLC relationship" % index)
        volume = raw.get("volume")
        if isinstance(volume, bool) or not isinstance(volume, int) or volume < 0:
            raise PriceCoverageError("candles[%d] volume must be a non-negative integer" % index)
        local = stamp.astimezone(IST)
        session_start = datetime.datetime.combine(local.date(), datetime.time(9, 15), IST)
        session_end = datetime.datetime.combine(local.date(), datetime.time(15, 30), IST)
        offset_seconds = (local - session_start).total_seconds()
        if (local < session_start or local >= session_end
                or local.second != 0 or local.microsecond != 0):
            raise PriceCoverageError(
                "candles[%d] timestamp is outside the regular IST session or has sub-minute precision"
                % index
            )
        if interval is not None and offset_seconds % (interval * 60) != 0:
            raise PriceCoverageError(
                "candles[%d] timestamp is misaligned to the regular %d-minute IST session grid"
                % (index, interval)
            )
        day = local.date()
        raw_exchange = raw.get("exchange")
        raw_symbol = raw.get("symbol")
        if not isinstance(raw_exchange, str) or not isinstance(raw_symbol, str):
            raise PriceCoverageError(
                "candles[%d] needs string exchange and symbol identity fields" % index
            )
        exchange = raw_exchange.strip().upper()
        symbol = raw_symbol.strip().upper()
        if exchange != validated["exchange"] or not symbol:
            raise PriceCoverageError("candles[%d] needs matching exchange and non-empty symbol" % index)
        if day < start or day > end:
            irrelevant_count += 1
            continue
        candidates = [item for item in by_symbol.get((exchange, symbol), [])
                      if item["audit_from"] <= day <= item["audit_to"]]
        if not candidates:
            historical_identity = [item for item in by_symbol.get((exchange, symbol), [])]
            if historical_identity:
                out_of_membership_count += 1
            else:
                unmatched_count += 1
            continue
        if len(candidates) != 1:
            raise PriceCoverageError("Ambiguous active membership for %s:%s on %s" % (exchange, symbol, day))
        member = candidates[0]
        raw_isin = raw.get("isin")
        raw_key = raw.get("instrument_key")
        if raw_isin is not None and not isinstance(raw_isin, str):
            raise PriceCoverageError("candles[%d] isin must be a string when supplied" % index)
        if raw_key is not None and not isinstance(raw_key, str):
            raise PriceCoverageError("candles[%d] instrument_key must be a string when supplied" % index)
        candle_isin = raw_isin.strip().upper() or None if raw_isin is not None else None
        candle_key = raw_key.strip() or None if raw_key is not None else None
        if candle_key:
            expected_prefix = "NSE_EQ|" if exchange == "NSE" else "BSE_EQ|"
            if (any(character.isspace() for character in candle_key)
                    or not candle_key.startswith(expected_prefix)
                    or candle_key.count("|") != 1):
                raise PriceCoverageError(
                    "candles[%d] instrument_key is malformed or mismatched with exchange/ISIN" % index
                )
        reasons = []
        if candle_isin and candle_isin != member["isin"]:
            reasons.append("ISIN_MISMATCH")
        if candle_key and (
                candle_key.split("|", 1)[1] != member["isin"]
                or (member["instrument_key"] and candle_key != member["instrument_key"])
        ):
            reasons.append("INSTRUMENT_KEY_MISMATCH")
        if reasons:
            mismatch_count += 1
            if len(mismatch_examples) < 50:
                mismatch_examples.append({
                    "timestamp": local.isoformat(), "exchange": exchange,
                    "symbol": symbol, "archive_isin": member["isin"],
                    "candle_isin": candle_isin, "archive_instrument_key": member["instrument_key"],
                    "candle_instrument_key": candle_key, "reasons": reasons,
                })
            continue
        identity_verified = (
            candle_isin == member["isin"]
            or bool(candle_key and member["instrument_key"] and candle_key == member["instrument_key"])
        )
        if not identity_verified:
            member["identity_unverified_candle_count"] += 1
        member["candle_count"] += 1
        member["observed_dates"].add(day.isoformat())
        iso = local.isoformat()
        if member["first_candle"] is None or iso < member["first_candle"]:
            member["first_candle"] = iso
        if member["last_candle"] is None or iso > member["last_candle"]:
            member["last_candle"] = iso
        key = (exchange, symbol, stamp.astimezone(datetime.timezone.utc).isoformat())
        if key in seen:
            raise PriceCoverageError("Duplicate candle identity/timestamp: %s %s %s" % key)
        seen.add(key)

    rows = []
    for item in sorted(memberships, key=lambda row: (row["symbol"], row["isin"], row["audit_from"])):
        observed_dates = sorted(item["observed_dates"])
        rows.append({
            "exchange": item["exchange"], "symbol": item["symbol"], "isin": item["isin"],
            "membership_from": item["audit_from"].isoformat(),
            "membership_to": item["audit_to"].isoformat(),
            "instrument_key": item["instrument_key"],
            "instrument_key_verified": item["instrument_key_verified"],
            "instrument_mapping_status": "VERIFIED" if item["instrument_key_verified"] else "MISSING_VERIFIED_CURRENT_KEY",
            "candle_count": item["candle_count"],
            "observed_session_count": len(observed_dates),
            "first_observed_candle": item["first_candle"],
            "last_observed_candle": item["last_candle"],
            "identity_unverified_candle_count": item["identity_unverified_candle_count"],
            "price_observation_status": "NO_CANDLES_OBSERVED" if not item["candle_count"] else "CANDLES_OBSERVED_COMPLETENESS_UNKNOWN",
        })

    no_candles = [row for row in rows if row["candle_count"] == 0]
    missing_keys = [row for row in rows if not row["instrument_key_verified"]]
    unverified_identity = sum(row["identity_unverified_candle_count"] for row in rows)
    safe = (
        not mismatch_count and not missing_keys and not no_candles
        and not unverified_identity and not unmatched_count
        and not out_of_membership_count
    )
    return {
        "schema_version": 1,
        "audit_type": "POINT_IN_TIME_MEMBERSHIP_VS_HISTORICAL_PRICE_OBSERVATIONS",
        "provider": provider if provider is not None else "unknown",
        "universe_name": validated["universe_name"],
        "exchange": validated["exchange"],
        "requested_from": start.isoformat(), "requested_to": end.isoformat(),
        "membership_archive_coverage_verified": True,
        "membership_source_manifest_structurally_complete": validated["source_manifest_structurally_complete"],
        "membership_source_evidence_content_verified": evidence_verified,
        "membership_source_evidence_complete": evidence_verified,
        "source_evidence_byte_integrity_status": evidence_status,
        "source_evidence_byte_integrity_verified": evidence_verified,
        "source_evidence_files_checked": evidence_verification["files_checked"] if evidence_verification else 0,
        "source_evidence_verification_reason": evidence_verification["reason"] if evidence_verification else "NOT_CHECKED",
        "source_authority_verified": False,
        "membership_truth_independently_verified": False,
        "membership_records_overlapping_period": len(rows),
        "members_with_any_observed_candles": sum(1 for row in rows if row["candle_count"]),
        "members_with_no_observed_candles": len(no_candles),
        "members_missing_verified_current_instrument_key": len(missing_keys),
        "identity_mismatch_candle_count": mismatch_count,
        "identity_mismatch_examples": mismatch_examples,
        "candles_outside_membership_intervals": out_of_membership_count,
        "candles_for_symbols_outside_archive": unmatched_count,
        "candles_outside_requested_date_range": irrelevant_count,
        "candles_without_isin_or_instrument_key": unverified_identity,
        "price_history_completeness_verified": False,
        "price_history_survivorship_bias_possible": True,
        "identity_and_presence_checks_passed": safe,
        "safe_to_use_for_point_in_time_backtest": False,
        "backtest_readiness_note": "Always false: this audit does not establish complete trading-session coverage, interval continuity, corporate-action treatment, or price-source authenticity.",
        "members": rows,
        "no_candle_members": no_candles,
        "missing_key_members": missing_keys,
        "interpretation": (
            "This audit counts observed rows only. A member with no observed candles, a gap in observed dates, "
            "an invalid or missing broker key, or an identity mismatch is not proof of delisting, suspension, "
            "halt, no trading, or provider omission. Expected trading sessions are not inferred without a "
            "complete authoritative historical exchange calendar. Candle presence does not prove intraday "
            "interval completeness, corporate-action adjustment, or source authenticity. Price-history "
            "completeness and survivorship bias remain unverified."
        ),
        "paper": True, "live_trading_enabled": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit historical price observations against point-in-time membership")
    parser.add_argument("--universe", required=True, help="Verified point-in-time membership JSON")
    parser.add_argument("--input", required=True, help="Local collected candle dataset JSON")
    parser.add_argument("--from-date", help="Optional audit start date; defaults to archive coverage start")
    parser.add_argument("--to-date", help="Optional audit end date; defaults to archive coverage end")
    parser.add_argument("--evidence-root", help="Optional root directory containing manifest-listed source evidence files")
    parser.add_argument("--out", required=True, help="Output report JSON")
    args = parser.parse_args(argv)
    try:
        universe_path = pathlib.Path(args.universe).resolve()
        input_path = pathlib.Path(args.input).resolve()
        destination = pathlib.Path(args.out).resolve()
        if destination in (universe_path, input_path):
            raise PriceCoverageError("Output path must not overwrite an input file")
        if destination.exists():
            raise PriceCoverageError("Output path already exists; refusing to overwrite existing data")
        universe = json.loads(universe_path.read_text(encoding="utf-8"))
        dataset = json.loads(input_path.read_text(encoding="utf-8"))
        report = audit_price_coverage(
            universe, dataset, args.from_date, args.to_date, evidence_root=args.evidence_root
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
        print(json.dumps({
            "status": "success", "members": report["membership_records_overlapping_period"],
            "members_with_candles": report["members_with_any_observed_candles"],
            "members_without_candles": report["members_with_no_observed_candles"],
            "identity_mismatches": report["identity_mismatch_candle_count"],
            "source_evidence_byte_integrity_status": report["source_evidence_byte_integrity_status"],
            "source_evidence_files_checked": report["source_evidence_files_checked"],
            "source_authority_verified": report["source_authority_verified"],
            "safe_to_use_for_point_in_time_backtest": report["safe_to_use_for_point_in_time_backtest"],
            "output": str(destination),
        }, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print("audit_historical_price_coverage.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

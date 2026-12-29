"""Strict point-in-time universe validation for historical equity research.

Membership intervals are inclusive at both ends. The document's coverage
interval is also inclusive and asserts that the supplied membership list is
complete for the named universe and exchange during that interval.
"""
import datetime


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class UniverseError(ValueError):
    pass


def _date(value, field):
    if not isinstance(value, str):
        raise UniverseError("%s must be an ISO date string" % field)
    try:
        parsed = datetime.date.fromisoformat(value)
    except ValueError:
        raise UniverseError("%s must be an ISO date string" % field)
    if parsed.isoformat() != value:
        raise UniverseError("%s must use YYYY-MM-DD" % field)
    return parsed


def _source_manifest_complete(document):
    manifest = document.get("source_manifest")
    if not isinstance(manifest, dict):
        return False
    snapshots = manifest.get("snapshots")
    changes = manifest.get("changes_file")
    if not isinstance(snapshots, list) or not snapshots or not isinstance(changes, dict):
        return False
    def valid_hash(value):
        return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value.lower())
    for snapshot in snapshots:
        if not isinstance(snapshot, dict) or not valid_hash(snapshot.get("sha256")):
            return False
        if not snapshot.get("file") or not isinstance(snapshot.get("source_urls"), list) or not snapshot["source_urls"]:
            return False
        if not all(isinstance(url, str) and url.startswith("https://") for url in snapshot["source_urls"]):
            return False
        evidence = snapshot.get("evidence_files")
        if not isinstance(evidence, dict) or not evidence or not all(valid_hash(value) for value in evidence.values()):
            return False
    if not valid_hash(changes.get("sha256")) or not changes.get("file"):
        return False
    event_evidence = changes.get("evidence_files")
    if not isinstance(event_evidence, dict) or not all(valid_hash(value) for value in event_evidence.values()):
        return False
    events = document.get("change_events", [])
    if not isinstance(events, list):
        return False
    for event in events:
        if not isinstance(event, dict) or not str(event.get("source") or "").startswith("https://"):
            return False
        if not event.get("evidence_file") or not valid_hash(event.get("evidence_sha256")):
            return False
    return document.get("coverage_method") == "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS"


def validate_universe(document, exchange="NSE", start_date=None, end_date=None):
    if (not isinstance(document, dict) or isinstance(document.get("schema_version"), bool)
            or not isinstance(document.get("schema_version"), int)
            or document.get("schema_version") != 1):
        raise UniverseError("Point-in-time universe must use schema_version 1")
    if document.get("coverage_verified") is not True:
        raise UniverseError("Universe coverage must be explicitly verified")
    universe_name = document.get("universe_name")
    if not isinstance(universe_name, str) or not universe_name.strip():
        raise UniverseError("universe_name must be a non-empty string")
    document_exchange = document.get("exchange")
    if not isinstance(document_exchange, str) or document_exchange.strip().upper() != exchange:
        raise UniverseError("Universe exchange does not match requested exchange")
    source = document.get("coverage_source")
    if not isinstance(source, str) or not source.startswith("https://"):
        raise UniverseError("coverage_source must be an HTTPS source URL")
    coverage_from = _date(document.get("coverage_from"), "coverage_from")
    coverage_to = _date(document.get("coverage_to"), "coverage_to")
    if coverage_to < coverage_from:
        raise UniverseError("coverage_to precedes coverage_from")
    if start_date is not None and coverage_from > start_date:
        raise UniverseError("Point-in-time universe does not cover requested start date")
    if end_date is not None and coverage_to < end_date:
        raise UniverseError("Point-in-time universe does not cover requested end date")
    entries = document.get("memberships")
    if not isinstance(entries, list) or not entries:
        raise UniverseError("memberships must be a non-empty array")

    parsed = []
    for index, row in enumerate(entries):
        prefix = "memberships[%d]" % index
        if not isinstance(row, dict):
            raise UniverseError("%s must be an object" % prefix)
        row_exchange_value = row.get("exchange")
        symbol_value = row.get("symbol")
        isin_value = row.get("isin")
        key_value = row.get("instrument_key")
        if (not isinstance(row_exchange_value, str) or not isinstance(symbol_value, str)
                or not isinstance(isin_value, str)
                or (key_value is not None and not isinstance(key_value, str))):
            raise UniverseError("%s exchange, symbol, ISIN and instrument_key must be strings (key may be null)" % prefix)
        row_exchange = row_exchange_value.strip().upper()
        symbol = symbol_value.strip().upper()
        isin = isin_value.strip().upper()
        key = key_value.strip() or None if key_value is not None else None
        if row_exchange != exchange or not symbol or not isin:
            raise UniverseError("%s requires matching exchange, symbol and ISIN" % prefix)
        if row.get("verified") is not True:
            raise UniverseError("%s membership must be verified" % prefix)
        row_source = row.get("source")
        if not isinstance(row_source, str) or not row_source.startswith("https://"):
            raise UniverseError("%s source must be an HTTPS URL" % prefix)
        if key is None:
            if row.get("instrument_key_verified") is True:
                raise UniverseError("%s cannot verify a missing instrument key" % prefix)
        else:
            if row.get("instrument_key_verified") is not True:
                raise UniverseError("%s instrument key must be verified" % prefix)
            expected_key = ("NSE_EQ|" if exchange == "NSE" else "BSE_EQ|") + isin
            if key != expected_key:
                raise UniverseError(
                    "%s instrument_key must match the exchange and membership ISIN" % prefix
                )
        first = _date(row.get("effective_from"), prefix + ".effective_from")
        last = _date(row.get("effective_to"), prefix + ".effective_to")
        if last < first or first < coverage_from or last > coverage_to:
            raise UniverseError("%s membership dates fall outside declared coverage" % prefix)
        parsed.append({
            "exchange": exchange, "symbol": symbol, "isin": isin,
            "instrument_key": key, "instrument_key_verified": row.get("instrument_key_verified") is True,
            "effective_from": first, "effective_to": last,
            "source": row_source, "verified": True,
        })

    # A symbol cannot identify two issuers at the same time; nor can one ISIN
    # have overlapping membership intervals that create duplicate records.
    by_symbol, by_isin = {}, {}
    for row in parsed:
        by_symbol.setdefault(row["symbol"], []).append(row)
        by_isin.setdefault(row["isin"], []).append(row)
    for symbol, rows in by_symbol.items():
        rows.sort(key=lambda item: item["effective_from"])
        for previous, current in zip(rows, rows[1:]):
            if previous["effective_to"] >= current["effective_from"] and previous["isin"] != current["isin"]:
                raise UniverseError("Overlapping symbol identity for %s" % symbol)
    for isin, rows in by_isin.items():
        rows.sort(key=lambda item: item["effective_from"])
        for previous, current in zip(rows, rows[1:]):
            if previous["effective_to"] >= current["effective_from"]:
                raise UniverseError("Overlapping membership intervals for ISIN %s" % isin)
    return {
        "schema_version": 1, "universe_name": document["universe_name"],
        "exchange": exchange, "coverage_from": coverage_from,
        "coverage_to": coverage_to, "coverage_source": source,
        "coverage_method": document.get("coverage_method"),
        "coverage_note": document.get("coverage_note"),
        "source_manifest": document.get("source_manifest"),
        "source_evidence_complete": _source_manifest_complete(document),
        "memberships": parsed,
    }


def rows_for_period(validated, start_date, end_date):
    if start_date < validated["coverage_from"] or end_date > validated["coverage_to"]:
        raise UniverseError("Point-in-time universe does not cover requested backtest period")
    active = [row for row in validated["memberships"]
              if row["effective_from"] <= end_date and row["effective_to"] >= start_date]
    if not active:
        raise UniverseError("No point-in-time universe members overlap requested period")
    return [{
        "exchange": row["exchange"], "symbol": row["symbol"],
        "instrument_key": row["instrument_key"],
        "instrument_key_verified": row["instrument_key_verified"], "isin": row["isin"],
        "effective_from": row["effective_from"].isoformat(),
        "effective_to": row["effective_to"].isoformat(),
        "membership_verified": True, "membership_source": row["source"],
    } for row in active]


def filter_bars_to_membership(bars, validated):
    memberships = validated["memberships"]
    output = []
    for bar in bars:
        try:
            stamp = datetime.datetime.fromisoformat(
                str(bar["timestamp"]).replace("Z", "+00:00")
            )
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("timezone missing")
            day = stamp.astimezone(IST).date()
        except (KeyError, TypeError, ValueError):
            raise UniverseError(
                "Candle has an invalid or timezone-naive timestamp for universe membership filtering"
            )
        symbol_value = bar.get("symbol")
        exchange_value = bar.get("exchange", validated["exchange"])
        if not isinstance(symbol_value, str) or not isinstance(exchange_value, str):
            raise UniverseError("Candle symbol and exchange must be strings")
        symbol = symbol_value.strip().upper()
        exchange = exchange_value.strip().upper()
        isin_value = bar.get("isin")
        key_value = bar.get("instrument_key")
        if isin_value is not None and not isinstance(isin_value, str):
            raise UniverseError("Candle ISIN must be a string when supplied")
        if key_value is not None and not isinstance(key_value, str):
            raise UniverseError("Candle instrument_key must be a string when supplied")
        isin = isin_value.strip().upper() if isin_value is not None else None
        key = key_value.strip() if key_value is not None else None
        if any(
            row["exchange"] == exchange and row["symbol"] == symbol
            and row["effective_from"] <= day <= row["effective_to"]
            and (isin is None or row["isin"] == isin)
            and (key is None or row["instrument_key"] == key)
            for row in memberships
        ):
            output.append(bar)
    return output

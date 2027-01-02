"""Strict point-in-time universe validation for historical equity research.

Membership intervals are inclusive at both ends. The document's coverage
interval is also inclusive and asserts that the supplied membership list is
complete for the named universe and exchange during that interval.
"""
import datetime
import hashlib
from urllib.parse import urlsplit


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


def _valid_https_url(value):
    if not isinstance(value, str) or not value or any(
            character.isspace() or ord(character) < 32
            or ord(character) == 127 or character == "\\"
            for character in value):
        return False
    try:
        parsed = urlsplit(value)
        parsed.port  # Reject malformed and out-of-range ports.
        return (
            parsed.scheme.lower() == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _source_manifest_complete(document):
    manifest = document.get("source_manifest")
    if not isinstance(manifest, dict):
        return False
    snapshots = manifest.get("snapshots")
    changes = manifest.get("changes_file")
    if not isinstance(snapshots, list) or not snapshots or not isinstance(changes, dict):
        return False

    def valid_hash(value):
        return (isinstance(value, str) and len(value) == 64
                and all(ch in "0123456789abcdef" for ch in value.lower()))

    snapshot_dates = []
    for snapshot in snapshots:
        if not isinstance(snapshot, dict) or not valid_hash(snapshot.get("sha256")):
            return False
        if not isinstance(snapshot.get("file"), str) or not snapshot["file"].strip():
            return False
        source_urls = snapshot.get("source_urls")
        if (not isinstance(source_urls, list) or not source_urls
                or not all(_valid_https_url(url) for url in source_urls)):
            return False
        evidence = snapshot.get("evidence_files")
        if (not isinstance(evidence, dict) or not evidence
                or not all(isinstance(name, str) and name.strip() and valid_hash(value)
                           for name, value in evidence.items())):
            return False
        member_sources = snapshot.get("member_sources")
        if (not isinstance(member_sources, dict) or not member_sources
                or not all(
                    isinstance(identity, str) and identity.count("|") == 1
                    and all(part.strip() for part in identity.split("|", 1))
                    and identity == "|".join(
                        part.strip().upper() for part in identity.split("|", 1)
                    )
                    and _valid_https_url(source) and source in source_urls
                    for identity, source in member_sources.items()
                )):
            return False
        member_evidence = snapshot.get("member_evidence")
        if (not isinstance(member_evidence, dict)
                or set(member_evidence) != set(member_sources)):
            return False
        for identity, record in member_evidence.items():
            if (not isinstance(record, dict)
                    or record.get("source_url") != member_sources[identity]
                    or not isinstance(record.get("evidence_file"), str)
                    or not record["evidence_file"].strip()
                    or not valid_hash(record.get("sha256"))
                    or evidence.get(record["evidence_file"]) != record["sha256"]):
                return False
        member_count = snapshot.get("member_count")
        if (isinstance(member_count, bool) or not isinstance(member_count, int)
                or member_count <= 0 or member_count != len(member_sources)):
            return False
        try:
            snapshot_date = _date(snapshot.get("snapshot_date"), "snapshot_date")
        except UniverseError:
            return False
        if snapshot_date.day != (
                (snapshot_date.replace(day=28) + datetime.timedelta(days=4))
                .replace(day=1) - datetime.timedelta(days=1)).day:
            return False
        snapshot_dates.append(snapshot_date)

    if snapshot_dates != sorted(snapshot_dates) or len(set(snapshot_dates)) != len(snapshot_dates):
        return False
    for previous, current in zip(snapshot_dates, snapshot_dates[1:]):
        next_month = (previous.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        expected = (next_month.replace(year=next_month.year + 1, month=1)
                    if next_month.month == 12 else next_month.replace(month=next_month.month + 1))
        expected = expected - datetime.timedelta(days=1)
        if current != expected:
            return False
    try:
        if (snapshot_dates[0] != _date(document.get("coverage_from"), "coverage_from")
                or snapshot_dates[-1] != _date(document.get("coverage_to"), "coverage_to")):
            return False
    except UniverseError:
        return False

    if (not valid_hash(changes.get("sha256"))
            or not isinstance(changes.get("file"), str) or not changes["file"].strip()):
        return False
    event_count = changes.get("event_count")
    if (isinstance(event_count, bool) or not isinstance(event_count, int)
            or event_count < 0):
        return False
    event_evidence = changes.get("evidence_files")
    if not isinstance(event_evidence, dict) or not all(
            isinstance(name, str) and name.strip() and valid_hash(value)
            for name, value in event_evidence.items()):
        return False
    events = document.get("change_events", [])
    if not isinstance(events, list) or event_count != len(events):
        return False
    snapshot_sources = [set(snapshot["source_urls"]) for snapshot in snapshots]
    evidence_sources = set().union(*snapshot_sources)
    validated_events = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("source"), str):
            return False
        if not _valid_https_url(event["source"]):
            return False
        evidence_sources.add(event["source"])
        evidence_file = event.get("evidence_file")
        evidence_hash = event.get("evidence_sha256")
        if (not isinstance(evidence_file, str) or not evidence_file.strip()
                or not valid_hash(evidence_hash)
                or event_evidence.get(evidence_file, "").lower() != evidence_hash.lower()):
            return False
        action = event.get("action")
        if action not in ("ADD", "REMOVE", "RENAME"):
            return False
        try:
            event_date = _date(event.get("effective_date"), "change_event.effective_date")
        except UniverseError:
            return False
        symbol = event.get("symbol")
        isin = event.get("isin")
        if (not isinstance(symbol, str) or not symbol.strip()
                or not isinstance(isin, str) or not isin.strip()):
            return False
        validated_events.append({
            "action": action, "effective_date": event_date,
            "symbol": symbol.strip().upper(), "isin": isin.strip().upper(),
            "source": event["source"],
        })
    if set(event_evidence) != {event.get("evidence_file") for event in events}:
        return False

    # Provenance must support the exact membership start, not merely appear
    # somewhere in the archive. Initial members must cite the first snapshot;
    # later starts must match an ADD or RENAME for the same identity and date.
    memberships = document.get("memberships")
    if not isinstance(memberships, list) or not memberships:
        return False
    try:
        coverage_start = _date(document.get("coverage_from"), "coverage_from")
    except UniverseError:
        return False
    for membership in memberships:
        if (not isinstance(membership, dict)
                or not isinstance(membership.get("source"), str)
                or membership["source"] not in evidence_sources):
            return False
        try:
            effective_from = _date(membership.get("effective_from"), "membership.effective_from")
        except UniverseError:
            return False
        symbol = membership.get("symbol")
        isin = membership.get("isin")
        if not isinstance(symbol, str) or not isinstance(isin, str):
            return False
        if effective_from == coverage_start:
            identity = symbol.strip().upper() + "|" + isin.strip().upper()
            if (membership["source"] not in snapshot_sources[0]
                    or snapshots[0]["member_sources"].get(identity) != membership["source"]):
                return False
        elif not any(
                event["action"] in ("ADD", "RENAME")
                and event["effective_date"] == effective_from
                and event["symbol"] == symbol.strip().upper()
                and event["isin"] == isin.strip().upper()
                and event["source"] == membership["source"]
                for event in validated_events):
            return False
    return document.get("coverage_method") == "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS"

def verify_source_manifest_files(document, evidence_root):
    """Verify every manifest-listed file against its SHA-256 digest.

    Paths are relative to evidence_root. Resolved paths must remain inside
    that directory; missing files, symlink escapes, and hash mismatches fail.
    This verifies byte integrity, not whether a source is authoritative.
    """
    if not isinstance(document, dict) or not _source_manifest_complete(document):
        return {"verified": False, "reason": "SOURCE_MANIFEST_NOT_STRUCTURALLY_COMPLETE",
                "files_checked": 0, "files": []}
    try:
        root = __import__("pathlib").Path(evidence_root).resolve(strict=True)
        if not root.is_dir():
            raise OSError("evidence_root is not a directory")
    except (OSError, TypeError, ValueError):
        return {"verified": False, "reason": "INVALID_EVIDENCE_ROOT",
                "files_checked": 0, "files": []}

    expected = []
    manifest = document["source_manifest"]
    for snapshot in manifest["snapshots"]:
        expected.append((snapshot["file"], snapshot["sha256"]))
        expected.extend(snapshot["evidence_files"].items())
    changes = manifest["changes_file"]
    expected.append((changes["file"], changes["sha256"]))
    expected.extend(changes["evidence_files"].items())

    results = []
    seen = {}
    for relative, digest in expected:
        if relative in seen:
            if seen[relative].lower() != digest.lower():
                results.append({"file": relative, "verified": False,
                                "reason": "CONFLICTING_MANIFEST_HASHES"})
            continue
        seen[relative] = digest
        try:
            relative_path = __import__("pathlib").Path(relative)
            if relative_path.is_absolute() or ".." in relative_path.parts:
                raise ValueError("PATH_ESCAPES_EVIDENCE_ROOT")
            candidate = root / relative_path
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise ValueError("PATH_ESCAPES_EVIDENCE_ROOT")
            if not resolved.is_file():
                raise ValueError("NOT_A_REGULAR_FILE")
            hasher = hashlib.sha256()
            with resolved.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    hasher.update(chunk)
            actual = hasher.hexdigest()
            if actual.lower() != digest.lower():
                results.append({"file": relative, "verified": False,
                                "reason": "SHA256_MISMATCH", "actual_sha256": actual})
            else:
                results.append({"file": relative, "verified": True,
                                "sha256": actual})
        except FileNotFoundError:
            results.append({"file": relative, "verified": False,
                            "reason": "FILE_NOT_FOUND"})
        except (OSError, ValueError, TypeError):
            results.append({"file": relative, "verified": False,
                            "reason": "UNSAFE_OR_UNREADABLE_PATH"})
    verified = bool(results) and all(item["verified"] for item in results)
    return {"verified": verified, "reason": None if verified else "EVIDENCE_FILE_CHECK_FAILED",
            "files_checked": len(results), "files": results}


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
    if not _valid_https_url(source):
        raise UniverseError("coverage_source must be a valid HTTPS source URL")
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
        if not _valid_https_url(row_source):
            raise UniverseError("%s source must be a valid HTTPS URL" % prefix)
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
        # This flag describes manifest structure only. The validator does not
        # fetch evidence files or recompute their hashes.
        "source_manifest_structurally_complete": _source_manifest_complete(document),
        "source_evidence_content_verified": False,
        "source_evidence_complete": False,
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

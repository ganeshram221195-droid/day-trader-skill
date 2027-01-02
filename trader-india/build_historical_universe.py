"""Build a source-backed point-in-time index membership archive.

Inputs are normalized CSV extracts of official monthly constituent snapshots
and effective-dated index change notices. The builder never infers a change
date from two monthly snapshots: every transition must have a verified event.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import pathlib
import re
from urllib.parse import urlsplit
from collections import defaultdict


class ArchiveBuildError(ValueError):
    pass


def _iso_date(value, field):
    try:
        parsed = dt.date.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        raise ArchiveBuildError("%s must be YYYY-MM-DD" % field)
    if parsed.isoformat() != str(value).strip():
        raise ArchiveBuildError("%s must be YYYY-MM-DD" % field)
    return parsed


def _verified(value, field):
    if str(value).strip().lower() not in ("true", "1", "yes", "y"):
        raise ArchiveBuildError("%s must be explicitly true" % field)


def _source_url(value, field):
    value = str(value or "").strip()
    if (not value or any(character.isspace() or ord(character) < 32
                         or ord(character) == 127 or character == chr(92)
                         for character in value)):
        raise ArchiveBuildError("%s must be a valid HTTPS URL" % field)
    try:
        parsed = urlsplit(value)
        parsed.port  # Force validation of malformed and out-of-range ports.
        valid = (
            parsed.scheme.lower() == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        valid = False
    if not valid:
        raise ArchiveBuildError("%s must be a valid HTTPS URL" % field)
    return value


def _sha256(path):
    digest = hashlib.sha256()
    with pathlib.Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _evidence_path(source_path, evidence_name, field):
    """Resolve evidence only within the source CSV's directory."""
    base = pathlib.Path(source_path).parent.resolve()
    candidate = (base / evidence_name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        raise ArchiveBuildError("%s evidence file must stay within the source directory" % field)
    if not candidate.is_file():
        raise ArchiveBuildError("%s evidence file not found: %s" % (field, evidence_name))
    return candidate


def _read_csv(path):
    try:
        with pathlib.Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise ArchiveBuildError("%s has no CSV header" % path)
            return list(reader), [str(x).strip() for x in reader.fieldnames]
    except OSError as exc:
        raise ArchiveBuildError("Cannot read %s: %s" % (path, exc))


def load_monthly_snapshots(directory):
    directory = pathlib.Path(directory)
    if not directory.is_dir():
        raise ArchiveBuildError("Snapshots directory does not exist")
    files = sorted(directory.glob("????-??.csv"))
    if not files:
        raise ArchiveBuildError("No YYYY-MM.csv monthly snapshot files found")
    snapshots = []
    for path in files:
        match = re.fullmatch(r"(\d{4})-(\d{2})", path.stem)
        if not match:
            continue
        year, month = map(int, match.groups())
        try:
            month_end = (dt.date(year + (month == 12), 1 if month == 12 else month + 1, 1)
                         - dt.timedelta(days=1))
        except ValueError:
            raise ArchiveBuildError("Invalid month in snapshot filename: %s" % path.name)
        rows, fields = _read_csv(path)
        required = {"symbol", "isin", "source_url", "verified", "evidence_file"}
        normalized_fields = {x.lower().replace(" ", "_") for x in fields}
        if not required.issubset(normalized_fields):
            raise ArchiveBuildError("%s requires columns Symbol, ISIN, Source_URL, Verified" % path.name)
        members = set()
        evidence_urls = set()
        evidence_files = {}
        member_sources = {}
        member_evidence = {}
        for number, row in enumerate(rows, 2):
            lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items() if k}
            symbol = str(lowered.get("symbol") or "").strip().upper()
            isin = str(lowered.get("isin") or "").strip().upper()
            if not symbol or not re.fullmatch(r"IN[A-Z0-9]{9,10}", isin):
                raise ArchiveBuildError("%s row %d has invalid symbol or ISIN" % (path.name, number))
            _verified(lowered.get("verified"), "%s row %d Verified" % (path.name, number))
            source_url = _source_url(
                lowered.get("source_url"), "%s row %d Source_URL" % (path.name, number)
            )
            evidence_urls.add(source_url)
            evidence_name = str(lowered.get("evidence_file") or "").strip()
            if not evidence_name:
                raise ArchiveBuildError("%s row %d requires Evidence_File" % (path.name, number))
            evidence_path = _evidence_path(path, evidence_name, "%s row %d" % (path.name, number))
            evidence_hash = _sha256(evidence_path)
            evidence_files[evidence_name] = evidence_hash
            pair = (symbol, isin)
            if pair in members:
                raise ArchiveBuildError("%s contains duplicate membership %s/%s" % (path.name, symbol, isin))
            if any(existing_symbol == symbol and existing_isin != isin for existing_symbol, existing_isin in members):
                raise ArchiveBuildError("%s reuses symbol %s for multiple ISINs" % (path.name, symbol))
            if any(existing_isin == isin and existing_symbol != symbol for existing_symbol, existing_isin in members):
                raise ArchiveBuildError("%s has multiple symbols for ISIN %s; add a dated RENAME event and resolve source snapshot" % (path.name, isin))
            members.add(pair)
            member_sources[pair] = source_url
            member_evidence[pair] = {"source_url": source_url,
                                     "evidence_file": evidence_name,
                                     "sha256": evidence_hash}
        if not members:
            raise ArchiveBuildError("%s is empty" % path.name)
        snapshots.append({
            "date": month_end, "members": members, "path": path,
            "sha256": _sha256(path), "source_urls": sorted(evidence_urls),
            "member_sources": member_sources,
            "member_evidence": member_evidence,
            "evidence_files": evidence_files,
        })
    snapshots.sort(key=lambda item: item["date"])
    for previous, current in zip(snapshots, snapshots[1:]):
        next_month = previous["date"].replace(day=28) + dt.timedelta(days=4)
        next_month = next_month.replace(day=1)
        after_next_month = (next_month.replace(year=next_month.year + 1, month=1)
                            if next_month.month == 12 else next_month.replace(month=next_month.month + 1))
        expected_end = after_next_month - dt.timedelta(days=1)
        if current["date"] != expected_end:
            raise ArchiveBuildError("Monthly snapshot gap between %s and %s" %
                                    (previous["date"], current["date"]))
    return snapshots


def load_change_events(path):
    rows, fields = _read_csv(path)
    required = {"index_name", "effective_date", "action", "symbol", "isin", "source_url", "verified", "evidence_file"}
    normalized_fields = {x.lower().replace(" ", "_") for x in fields}
    if not required.issubset(normalized_fields):
        raise ArchiveBuildError("Changes CSV requires Index_Name, Effective_Date, Action, Symbol, ISIN, Source_URL, Evidence_File, Verified")
    events = []
    seen = set()
    for number, row in enumerate(rows, 2):
        lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items() if k}
        index_name = " ".join(str(lowered.get("index_name") or "").strip().upper().split())
        if not index_name:
            raise ArchiveBuildError("changes row %d requires Index_Name" % number)
        day = _iso_date(lowered.get("effective_date"), "changes row %d Effective_Date" % number)
        action = str(lowered.get("action") or "").strip().upper()
        symbol = str(lowered.get("symbol") or "").strip().upper()
        isin = str(lowered.get("isin") or "").strip().upper()
        old_symbol = str(lowered.get("old_symbol") or "").strip().upper()
        if action not in ("ADD", "REMOVE", "RENAME"):
            raise ArchiveBuildError("changes row %d Action must be ADD, REMOVE or RENAME" % number)
        if not symbol or not re.fullmatch(r"IN[A-Z0-9]{9,10}", isin):
            raise ArchiveBuildError("changes row %d has invalid symbol or ISIN" % number)
        if action == "RENAME" and (not old_symbol or old_symbol == symbol):
            raise ArchiveBuildError("changes row %d RENAME requires a different Old_Symbol" % number)
        _verified(lowered.get("verified"), "changes row %d Verified" % number)
        source = _source_url(lowered.get("source_url"), "changes row %d Source_URL" % number)
        evidence_name = str(lowered.get("evidence_file") or "").strip()
        if not evidence_name:
            raise ArchiveBuildError("changes row %d requires Evidence_File" % number)
        evidence_path = _evidence_path(path, evidence_name, "changes row %d" % number)
        event_id = (day, action, old_symbol, symbol, isin)
        if event_id in seen:
            raise ArchiveBuildError("Duplicate change event at row %d" % number)
        seen.add(event_id)
        events.append({
            "index_name": index_name, "effective_date": day, "action": action, "symbol": symbol,
            "old_symbol": old_symbol, "isin": isin, "source": source,
            "source_file": str(pathlib.Path(path).name), "source_row": number,
            "evidence_file": evidence_name, "evidence_sha256": _sha256(evidence_path),
        })
    # Same-day renames can depend on one another when a target symbol is
    # currently held by another member that is also being renamed. Vacate
    # those symbols first; alphabetical target ordering alone is unsafe.
    ordered = []
    by_date = defaultdict(list)
    for event in events:
        by_date[event["effective_date"]].append(event)
    for day in sorted(by_date):
        day_events = by_date[day]
        ordered.extend(sorted(
            (event for event in day_events if event["action"] == "REMOVE"),
            key=lambda event: (event["symbol"], event["isin"]),
        ))
        pending = [event for event in day_events if event["action"] == "RENAME"]
        while pending:
            still_occupied = {event["old_symbol"] for event in pending}
            ready = [event for event in pending if event["symbol"] not in still_occupied]
            if not ready:
                raise ArchiveBuildError(
                    "Cyclic same-day RENAME dependencies on %s; cannot safely order symbol transitions"
                    % day
                )
            ready.sort(key=lambda event: (event["symbol"], event["old_symbol"], event["isin"]))
            ordered.extend(ready)
            ready_ids = {id(event) for event in ready}
            pending = [event for event in pending if id(event) not in ready_ids]
        ordered.extend(sorted(
            (event for event in day_events if event["action"] == "ADD"),
            key=lambda event: (event["symbol"], event["isin"]),
        ))
    return ordered


def build_archive(snapshot_dir, changes_csv, universe_name="NIFTY 50",
                  exchange="NSE", instrument_map=None, expected_members=50):
    snapshots = load_monthly_snapshots(snapshot_dir)
    if expected_members is not None:
        for snap in snapshots:
            if len(snap["members"]) != expected_members:
                raise ArchiveBuildError("Snapshot %s has %d members; expected exactly %d" %
                                        (snap["date"], len(snap["members"]), expected_members))
    events = load_change_events(changes_csv)
    expected_index = " ".join(str(universe_name).strip().upper().split())
    wrong_index_events = [event for event in events if event["index_name"] != expected_index]
    if wrong_index_events:
        names = sorted({event["index_name"] for event in wrong_index_events})
        raise ArchiveBuildError(
            "Change event Index_Name must match universe_name %r; found %s" %
            (universe_name, ", ".join(names))
        )
    start, end = snapshots[0]["date"], snapshots[-1]["date"]
    if any(event["effective_date"] <= start or event["effective_date"] > end for event in events):
        raise ArchiveBuildError("Change events must fall after first snapshot date and on/before final snapshot date")
    by_date = defaultdict(list)
    for event in events:
        by_date[event["effective_date"]].append(event)

    active = {}
    intervals = []
    for symbol, isin in snapshots[0]["members"]:
        active[isin] = {"symbol": symbol, "isin": isin, "effective_from": start,
                        "source": snapshots[0]["member_sources"][(symbol, isin)]}
    snapshot_by_date = {snap["date"]: snap for snap in snapshots}

    for event_date in sorted(by_date):
        for event in by_date[event_date]:
            action, symbol, isin = event["action"], event["symbol"], event["isin"]
            if action == "ADD":
                if isin in active:
                    raise ArchiveBuildError("ADD for already active ISIN %s on %s" % (isin, event_date))
                if any(item["symbol"] == symbol for item in active.values()):
                    raise ArchiveBuildError("ADD reuses active symbol %s on %s" % (symbol, event_date))
                active[isin] = {"symbol": symbol, "isin": isin, "effective_from": event_date,
                                "source": event["source"]}
            elif action == "REMOVE":
                current = active.get(isin)
                if not current or current["symbol"] != symbol:
                    raise ArchiveBuildError("REMOVE does not match active symbol/ISIN %s/%s on %s" % (symbol, isin, event_date))
                if event_date <= current["effective_from"]:
                    raise ArchiveBuildError("REMOVE occurs before or on membership start for %s" % isin)
                intervals.append({**current, "effective_to": event_date - dt.timedelta(days=1),
                                  "end_source": event["source"], "change_action": "REMOVE"})
                del active[isin]
            else:  # RENAME
                current = active.get(isin)
                old_symbol = event["old_symbol"]
                if not current or current["symbol"] != old_symbol:
                    raise ArchiveBuildError("RENAME does not match active old symbol/ISIN %s/%s" % (old_symbol, isin))
                if any(item["symbol"] == symbol for item in active.values()):
                    raise ArchiveBuildError("RENAME target symbol %s is already active" % symbol)
                if event_date <= current["effective_from"]:
                    raise ArchiveBuildError("RENAME occurs before or on membership start for %s" % isin)
                intervals.append({**current, "effective_to": event_date - dt.timedelta(days=1),
                                  "end_source": event["source"], "change_action": "RENAME"})
                active[isin] = {"symbol": symbol, "isin": isin, "effective_from": event_date,
                                "source": event["source"]}

        # Snapshot reconciliation is performed below at every month end.

    for snap in snapshots:
        expected = {(item["symbol"], isin) for isin, item in active.items()
                    if item["effective_from"] <= snap["date"]}
        # Reconstruct active state at this date independently from final state.
        state = {isin: {"symbol": symbol, "isin": isin, "effective_from": start}
                 for symbol, isin in snapshots[0]["members"]}
        for event in events:
            if event["effective_date"] > snap["date"]:
                break
            action, symbol, isin = event["action"], event["symbol"], event["isin"]
            if action == "ADD":
                state[isin] = {"symbol": symbol, "isin": isin, "effective_from": event["effective_date"]}
            elif action == "REMOVE":
                state.pop(isin, None)
            else:
                if isin in state:
                    state[isin] = {"symbol": symbol, "isin": isin, "effective_from": event["effective_date"]}
        expected = {(item["symbol"], isin) for isin, item in state.items()}
        if expected != snap["members"]:
            missing = sorted(expected - snap["members"])
            unexpected = sorted(snap["members"] - expected)
            raise ArchiveBuildError(
                "Snapshot reconciliation failed for %s: missing=%s unexpected=%s; archive not certified" %
                (snap["date"], missing[:10], unexpected[:10])
            )

    for isin, item in active.items():
        intervals.append({**item, "effective_to": end,
                          "source": item["source"],
                          "change_action": "ACTIVE_AT_COVERAGE_END"})

    mapping = instrument_map or {}
    memberships = []
    for item in sorted(intervals, key=lambda x: (x["effective_from"], x["symbol"], x["isin"])):
        mapped = mapping.get((item["symbol"], item["isin"]))
        memberships.append({
            "exchange": exchange, "symbol": item["symbol"], "isin": item["isin"],
            "instrument_key": mapped.get("instrument_key") if mapped else None,
            "instrument_key_verified": bool(mapped and mapped.get("instrument_key_verified") is True),
            "effective_from": item["effective_from"].isoformat(),
            "effective_to": item["effective_to"].isoformat(),
            "verified": True, "source": item["source"],
            "effective_from_source": item["source"],
            "effective_to_source": item.get("end_source", snapshots[-1]["source_urls"][0]),
            "membership_evidence_type": item["change_action"],
        })

    return {
        "schema_version": 1, "universe_name": universe_name, "exchange": exchange,
        "coverage_from": start.isoformat(), "coverage_to": end.isoformat(),
        "coverage_verified": True,
        "coverage_source": "https://www.niftyindices.com/reports/historical-data",
        "coverage_method": "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS",
        "coverage_note": "Coverage is certified only for the interval bounded by supplied monthly snapshots after all snapshot/event reconciliations pass.",
        "source_manifest": {
            "snapshots": [{
                "snapshot_date": snap["date"].isoformat(),
                "file": snap["path"].name, "sha256": snap["sha256"],
                "source_urls": snap["source_urls"],
                "member_sources": {
                    "%s|%s" % identity: source
                    for identity, source in snap["member_sources"].items()
                },
                "member_count": len(snap["members"]),
                "member_evidence": {
                    "%s|%s" % identity: evidence
                    for identity, evidence in snap["member_evidence"].items()
                },
                "evidence_files": snap["evidence_files"],
            } for snap in snapshots],
            "changes_file": {
                "file": pathlib.Path(changes_csv).name, "sha256": _sha256(changes_csv),
                "event_count": len(events),
                "evidence_files": {event["evidence_file"]: event["evidence_sha256"] for event in events},
            },
        },
        "change_events": [{
            "effective_date": event["effective_date"].isoformat(),
            "action": event["action"], "symbol": event["symbol"],
            "old_symbol": event["old_symbol"] or None, "isin": event["isin"],
            "source": event["source"], "source_file": event["source_file"],
            "source_row": event["source_row"], "evidence_file": event["evidence_file"],
            "evidence_sha256": event["evidence_sha256"],
        } for event in events],
        "memberships": memberships,
    }


def load_instrument_map(path):
    if not path:
        return {}
    rows, fields = _read_csv(path)
    result = {}
    for number, row in enumerate(rows, 2):
        lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items() if k}
        symbol = str(lowered.get("symbol") or "").strip().upper()
        isin = str(lowered.get("isin") or "").strip().upper()
        key = str(lowered.get("instrument_key") or "").strip()
        verified = str(lowered.get("instrument_key_verified") or "").strip().lower()
        if (not re.fullmatch(r"[A-Z0-9&-]+", symbol)
                or not re.fullmatch(r"IN[A-Z0-9]{9,10}", isin)
                or key != "NSE_EQ|" + isin
                or verified not in ("true", "1", "yes")):
            raise ArchiveBuildError(
                "Instrument map row %d requires a valid Symbol, ISIN, matching NSE_EQ|ISIN key and verified=true" % number
            )
        identity = (symbol, isin)
        if identity in result:
            raise ArchiveBuildError("Duplicate instrument map identity %s/%s" % identity)
        if any(existing_symbol == symbol for existing_symbol, _ in result):
            raise ArchiveBuildError("Duplicate instrument map symbol %s" % symbol)
        if any(existing_isin == isin for _, existing_isin in result):
            raise ArchiveBuildError("Duplicate instrument map ISIN %s" % isin)
        if any(existing["instrument_key"] == key for existing in result.values()):
            raise ArchiveBuildError("Duplicate instrument map key %s" % key)
        result[identity] = {"instrument_key": key, "instrument_key_verified": True}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build a reconciled point-in-time NSE index membership archive")
    parser.add_argument("--snapshots-dir", required=True, help="Consecutive YYYY-MM.csv month-end constituent snapshots")
    parser.add_argument("--changes-csv", required=True, help="Verified effective-dated ADD/REMOVE/RENAME events")
    parser.add_argument("--instrument-map", help="Optional current verified Upstox mapping CSV; historical delisted members may remain unmapped")
    parser.add_argument("--universe-name", default="NIFTY 50")
    parser.add_argument("--expected-members", type=int, default=50,
                        help="Expected member count in every snapshot (default: 50; use 0 to disable)")
    parser.add_argument("--exchange", choices=("NSE",), default="NSE")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = pathlib.Path(args.out)
        input_paths = [pathlib.Path(args.changes_csv)]
        if args.instrument_map:
            input_paths.append(pathlib.Path(args.instrument_map))
        if any(output.resolve() == source.resolve() for source in input_paths):
            raise ArchiveBuildError("output path must differ from all input paths")
        if output.exists() or output.is_symlink():
            raise ArchiveBuildError("output path already exists; refusing to overwrite historical universe")
        archive = build_archive(args.snapshots_dir, args.changes_csv, args.universe_name,
                                args.exchange, load_instrument_map(args.instrument_map),
                                None if args.expected_members == 0 else args.expected_members)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Historical membership archives are evidence artifacts; never replace one.
        with output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(archive, indent=2) + "\n")
        print("Built %s: %d monthly snapshots, %d membership intervals, %d verified change events" %
              (output, len(archive["source_manifest"]["snapshots"]),
               len(archive["memberships"]), len(archive["change_events"])))
        print("Coverage: %s through %s; all snapshots reconciled." %
              (archive["coverage_from"], archive["coverage_to"]))
        if any(not row["instrument_key_verified"] for row in archive["memberships"]):
            print("WARNING: some historical members have no current verified Upstox instrument key; these need separate historical price coverage.")
        return 0
    except (OSError, ArchiveBuildError) as exc:
        parser.exit(1, "build_historical_universe.py: %s\n" % exc)


if __name__ == "__main__":
    raise SystemExit(main())

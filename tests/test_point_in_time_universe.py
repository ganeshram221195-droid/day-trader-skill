import datetime
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "point_in_time_universe", ROOT / "trader-india" / "point_in_time_universe.py"
)
universe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(universe)


class PointInTimeUniverseTests(unittest.TestCase):
    def document(self):
        return {
            "schema_version": 1, "universe_name": "NIFTY 50",
            "exchange": "NSE", "coverage_from": "2024-01-01",
            "coverage_to": "2025-12-31", "coverage_verified": True,
            "coverage_source": "https://www.niftyindices.com/reports/historical-data",
            "memberships": [{
                "exchange": "NSE", "symbol": "AAA", "isin": "INE001A01018",
                "instrument_key": "NSE_EQ|INE001A01018",
                "instrument_key_verified": True, "effective_from": "2024-01-01",
                "effective_to": "2025-12-31", "verified": True,
                "source": "https://www.niftyindices.com/reports/historical-data",
            }]
        }

    def test_rejects_boolean_schema_version(self):
        doc = self.document()
        doc["schema_version"] = True
        with self.assertRaisesRegex(universe.UniverseError, "schema_version 1"):
            universe.validate_universe(doc)

    def test_rejects_non_string_universe_identity_fields(self):
        for field, value in (("universe_name", 50), ("exchange", True)):
            doc = self.document()
            doc[field] = value
            with self.subTest(field=field):
                with self.assertRaises(universe.UniverseError):
                    universe.validate_universe(doc)

    def test_rejects_non_string_membership_identity_fields(self):
        for field, value in (("exchange", 1), ("symbol", False), ("isin", 123),
                             ("instrument_key", 42)):
            doc = self.document()
            doc["memberships"][0][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(universe.UniverseError, "must be strings"):
                    universe.validate_universe(doc)

    def test_rejects_non_string_candle_identity_fields(self):
        loaded = universe.validate_universe(self.document())
        for field, value in (("symbol", 123), ("exchange", False)):
            with self.subTest(field=field):
                with self.assertRaisesRegex(universe.UniverseError, "Candle symbol and exchange"):
                    universe.filter_bars_to_membership(
                        [{"timestamp": "2025-01-01T09:15:00+05:30", field: value}],
                        loaded,
                    )

    def test_validates_and_returns_period_members(self):
        loaded = universe.validate_universe(
            self.document(), start_date=datetime.date(2024, 2, 1),
            end_date=datetime.date(2025, 2, 1))
        rows = universe.rows_for_period(
            loaded, datetime.date(2024, 2, 1), datetime.date(2025, 2, 1))
        self.assertEqual(rows[0]["symbol"], "AAA")
        self.assertTrue(rows[0]["membership_verified"])

    def test_rejects_unverified_coverage_and_membership(self):
        doc = self.document()
        doc["coverage_verified"] = False
        with self.assertRaisesRegex(universe.UniverseError, "coverage must be explicitly verified"):
            universe.validate_universe(doc)
        doc = self.document()
        doc["memberships"][0]["verified"] = False
        with self.assertRaisesRegex(universe.UniverseError, "membership must be verified"):
            universe.validate_universe(doc)

    def test_rejects_incomplete_requested_coverage(self):
        with self.assertRaisesRegex(universe.UniverseError, "does not cover requested end date"):
            universe.validate_universe(
                self.document(), start_date=datetime.date(2024, 1, 1),
                end_date=datetime.date(2026, 1, 1))

    def test_rejects_overlapping_symbol_identity(self):
        doc = self.document()
        second = dict(doc["memberships"][0])
        second.update({"isin": "INE002A01018", "instrument_key": "NSE_EQ|INE002A01018",
                       "effective_from": "2025-01-01", "effective_to": "2025-12-31"})
        doc["memberships"].append(second)
        with self.assertRaisesRegex(universe.UniverseError, "Overlapping symbol identity"):
            universe.validate_universe(doc)

    def test_rejects_overlapping_same_isin_intervals(self):
        doc = self.document()
        second = dict(doc["memberships"][0])
        second.update({"effective_from": "2025-01-01", "effective_to": "2025-12-31"})
        doc["memberships"].append(second)
        with self.assertRaisesRegex(universe.UniverseError, "Overlapping membership intervals"):
            universe.validate_universe(doc)

    def test_filters_candles_to_effective_membership_dates(self):
        doc = self.document()
        doc["memberships"][0]["effective_from"] = "2025-01-01"
        loaded = universe.validate_universe(doc)
        bars = [
            {"timestamp": "2024-12-31T09:15:00+05:30", "symbol": "AAA"},
            {"timestamp": "2025-01-01T09:15:00+05:30", "symbol": "AAA"},
            {"timestamp": "2025-12-31T09:15:00+05:30", "symbol": "AAA"},
            {"timestamp": "2026-01-01T09:15:00+05:30", "symbol": "AAA"},
        ]
        filtered = universe.filter_bars_to_membership(bars, loaded)
        self.assertEqual([bar["timestamp"][:10] for bar in filtered],
                         ["2025-01-01", "2025-12-31"])

    def test_filters_membership_using_ist_date_not_raw_utc_date(self):
        doc = self.document()
        doc["memberships"][0]["effective_from"] = "2025-01-01"
        doc["memberships"][0]["effective_to"] = "2025-01-01"
        loaded = universe.validate_universe(doc)
        bars = [
            # 20:00 UTC on Dec 31 is 01:30 IST on Jan 1.
            {"timestamp": "2024-12-31T20:00:00Z", "symbol": "AAA", "exchange": "NSE"},
            # 18:00 UTC on Jan 1 is 23:30 IST on Jan 1.
            {"timestamp": "2025-01-01T18:00:00Z", "symbol": "AAA", "exchange": "NSE"},
            # 19:00 UTC on Jan 1 is 00:30 IST on Jan 2 and is outside.
            {"timestamp": "2025-01-01T19:00:00Z", "symbol": "AAA", "exchange": "NSE"},
        ]
        filtered = universe.filter_bars_to_membership(bars, loaded)
        self.assertEqual([bar["timestamp"] for bar in filtered],
                         ["2024-12-31T20:00:00Z", "2025-01-01T18:00:00Z"])

    def test_filters_optional_candle_isin_and_instrument_key(self):
        loaded = universe.validate_universe(self.document())
        bars = [
            {"timestamp": "2025-01-01T09:15:00+05:30", "symbol": "AAA",
             "exchange": "NSE", "isin": "INE001A01018",
             "instrument_key": "NSE_EQ|INE001A01018"},
            {"timestamp": "2025-01-01T09:15:00+05:30", "symbol": "AAA",
             "exchange": "NSE", "isin": "INE999A01018",
             "instrument_key": "NSE_EQ|INE999A01018"},
        ]
        filtered = universe.filter_bars_to_membership(bars, loaded)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["isin"], "INE001A01018")

    def test_rejects_non_string_optional_candle_identity(self):
        loaded = universe.validate_universe(self.document())
        for field, value in (("isin", 123), ("instrument_key", False)):
            with self.subTest(field=field):
                with self.assertRaisesRegex(universe.UniverseError, "must be a string"):
                    universe.filter_bars_to_membership(
                        [{"timestamp": "2025-01-01T09:15:00+05:30",
                          "symbol": "AAA", "exchange": "NSE", field: value}], loaded)

    def test_rejects_naive_timestamp_during_membership_filtering(self):
        loaded = universe.validate_universe(self.document())
        with self.assertRaisesRegex(universe.UniverseError, "timezone-naive"):
            universe.filter_bars_to_membership(
                [{"timestamp": "2025-01-01T09:15:00", "symbol": "AAA", "exchange": "NSE"}],
                loaded,
            )

    def source_backed_document(self):
        doc = self.document()
        doc["coverage_from"] = "2024-01-31"
        doc["coverage_to"] = "2025-12-31"
        doc["memberships"][0]["effective_from"] = "2024-01-31"
        doc["memberships"][0]["effective_to"] = "2025-12-31"
        snapshots = []
        year, month = 2024, 1
        while (year, month) <= (2025, 12):
            first_next = (datetime.date(year + (month == 12),
                                        1 if month == 12 else month + 1, 1))
            month_end = first_next - datetime.timedelta(days=1)
            snapshots.append({
                "snapshot_date": month_end.isoformat(),
                "file": "%04d-%02d.csv" % (year, month),
                "sha256": "a" * 64,
                "source_urls": ["https://example.com/snapshot"],
                "member_sources": {"AAA|INE001A01018": "https://example.com/snapshot"},
                "member_evidence": {"AAA|INE001A01018": {
                    "source_url": "https://example.com/snapshot",
                    "evidence_file": "snapshot-evidence.pdf", "sha256": "b" * 64,
                }},
                "member_count": 1,
                "evidence_files": {"snapshot-evidence.pdf": "b" * 64},
            })
            if month == 12:
                year, month = year + 1, 1
            else:
                month += 1
        doc["coverage_method"] = (
            "CONSECUTIVE_MONTH_END_SNAPSHOTS_RECONCILED_TO_VERIFIED_EFFECTIVE_DATED_CHANGE_EVENTS"
        )
        doc["source_manifest"] = {
            "snapshots": snapshots,
            "changes_file": {
                "file": "changes.csv", "sha256": "c" * 64,
                "event_count": 1, "evidence_files": {"change.pdf": "d" * 64},
            },
        }
        doc["memberships"][0]["source"] = "https://example.com/snapshot"
        doc["change_events"] = [{
            "action": "ADD", "effective_date": "2025-06-30",
            "symbol": "BBB", "isin": "INE002A01018",
            "source": "https://example.com/change",
            "evidence_file": "change.pdf", "evidence_sha256": "d" * 64,
        }]
        return doc

    def test_rejects_malformed_coverage_source_url(self):
        for source in (
            "https://", "https:///missing-host",
            "https:// bad.example/path", "https://bad.example/has space",
            "https://user:password@example.com/notice",
            "https://example.com:invalid/notice",
            "https://example.com\notice",
        ):
            doc = self.document()
            doc["coverage_source"] = source
            with self.subTest(source=source):
                with self.assertRaisesRegex(universe.UniverseError, "valid HTTPS"):
                    universe.validate_universe(doc)

    def test_rejects_malformed_membership_source_url(self):
        for source in (
            "https://", "https:///missing-host",
            "https://user:password@example.com/notice",
            "https://example.com:invalid/notice",
            "https://example.com\notice",
        ):
            doc = self.document()
            doc["memberships"][0]["source"] = source
            with self.subTest(source=source):
                with self.assertRaisesRegex(universe.UniverseError, "valid HTTPS"):
                    universe.validate_universe(doc)

    def test_source_manifest_rejects_malformed_snapshot_and_event_urls(self):
        for field, value in (
            ("snapshot", "https://"),
            ("event", "https:///missing-host"),
        ):
            doc = self.source_backed_document()
            if field == "snapshot":
                doc["source_manifest"]["snapshots"][0]["source_urls"] = [value]
            else:
                doc["change_events"][0]["source"] = value
            with self.subTest(field=field):
                self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])
        self.assertFalse(universe.validate_universe(doc)["source_evidence_complete"])

    def test_source_manifest_requires_monthly_snapshot_continuity(self):
        doc = self.source_backed_document()
        validated = universe.validate_universe(doc)
        self.assertTrue(validated["source_manifest_structurally_complete"])
        self.assertFalse(validated["source_evidence_content_verified"])
        self.assertFalse(validated["source_evidence_complete"])
        doc["source_manifest"]["snapshots"].pop(8)
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])

    def test_source_manifest_event_count_must_match_events(self):
        doc = self.source_backed_document()
        doc["source_manifest"]["changes_file"]["event_count"] = 2
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])
        self.assertFalse(universe.validate_universe(doc)["source_evidence_complete"])

    def test_source_manifest_event_evidence_hash_must_match_manifest(self):
        doc = self.source_backed_document()
        doc["change_events"][0]["evidence_sha256"] = "e" * 64
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])
        self.assertFalse(universe.validate_universe(doc)["source_evidence_complete"])

    def test_source_manifest_rejects_boolean_event_count(self):
        doc = self.source_backed_document()
        doc["source_manifest"]["changes_file"]["event_count"] = True
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])
        self.assertFalse(universe.validate_universe(doc)["source_evidence_complete"])

    def test_source_manifest_file_hashes_are_verified_from_evidence_root(self):
        doc = self.source_backed_document()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            def write_file(name, content):
                path = root / name
                path.write_bytes(content.encode("utf-8"))
                return __import__("hashlib").sha256(content.encode("utf-8")).hexdigest()
            for index, snapshot in enumerate(doc["source_manifest"]["snapshots"]):
                name = snapshot["file"]
                snapshot["sha256"] = write_file(name, "snapshot-%d" % index)
                evidence_hash = write_file("snapshot-evidence.pdf", "snapshot-proof")
                snapshot["evidence_files"] = {"snapshot-evidence.pdf": evidence_hash}
                for record in snapshot["member_evidence"].values():
                    record["sha256"] = evidence_hash
            changes_hash = write_file("changes.csv", "changes")
            event_hash = write_file("change.pdf", "event-proof")
            doc["source_manifest"]["changes_file"]["sha256"] = changes_hash
            doc["source_manifest"]["changes_file"]["evidence_files"] = {
                "change.pdf": event_hash}
            doc["change_events"][0]["evidence_sha256"] = event_hash
            result = universe.verify_source_manifest_files(doc, root)
            self.assertTrue(result["verified"])
            self.assertEqual(result["files_checked"], 27)

    def test_source_manifest_file_hash_mismatch_fails_verification(self):
        doc = self.source_backed_document()
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "2024-01.csv").write_text("tampered", encoding="utf-8")
            result = universe.verify_source_manifest_files(doc, root)
            self.assertFalse(result["verified"])
            self.assertIn("SHA256_MISMATCH", [item["reason"] for item in result["files"]])

    def test_source_manifest_missing_file_fails_verification(self):
        doc = self.source_backed_document()
        with tempfile.TemporaryDirectory() as directory:
            result = universe.verify_source_manifest_files(doc, directory)
            self.assertFalse(result["verified"])
            self.assertIn("FILE_NOT_FOUND", [item["reason"] for item in result["files"]])

    def test_source_manifest_rejects_path_escape(self):
        doc = self.source_backed_document()
        doc["source_manifest"]["snapshots"][0]["file"] = "../outside.csv"
        with tempfile.TemporaryDirectory() as directory:
            result = universe.verify_source_manifest_files(doc, directory)
            self.assertFalse(result["verified"])
            self.assertIn("UNSAFE_OR_UNREADABLE_PATH",
                          [item["reason"] for item in result["files"]])

    def test_unverified_manual_archive_has_no_complete_source_evidence_flag(self):
        loaded = universe.validate_universe(self.document())
        self.assertFalse(loaded["source_manifest_structurally_complete"])
        self.assertFalse(loaded["source_evidence_content_verified"])
        self.assertFalse(loaded["source_evidence_complete"])

    def test_accepts_verified_membership_without_current_broker_key(self):
        doc = self.document()
        member = doc["memberships"][0]
        member["instrument_key"] = None
        member["instrument_key_verified"] = False
        loaded = universe.validate_universe(doc)
        rows = universe.rows_for_period(
            loaded, datetime.date(2024, 1, 1), datetime.date(2025, 12, 31))
        self.assertIsNone(rows[0]["instrument_key"])
        self.assertFalse(rows[0]["instrument_key_verified"])

    def test_rejects_bad_exchange_instrument_key(self):
        doc = self.document()
        doc["memberships"][0]["instrument_key"] = "BSE_EQ|INE001A01018"
        with self.assertRaisesRegex(universe.UniverseError, "match the exchange and membership ISIN"):
            universe.validate_universe(doc)

    def test_rejects_instrument_key_with_correct_exchange_but_wrong_isin(self):
        doc = self.document()
        doc["memberships"][0]["instrument_key"] = "NSE_EQ|INE999A01018"
        with self.assertRaisesRegex(universe.UniverseError, "match the exchange and membership ISIN"):
            universe.validate_universe(doc)


    def test_source_manifest_rejects_membership_source_outside_evidence_sources(self):
        doc = self.source_backed_document()
        doc["memberships"][0]["source"] = "https://example.com/unlisted-source"
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])
        self.assertFalse(universe.validate_universe(doc)["source_evidence_complete"])

    def test_source_manifest_rejects_membership_linked_to_unrelated_event_source(self):
        doc = self.source_backed_document()
        doc["memberships"][0]["source"] = "https://example.com/change"
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])

    def test_source_manifest_binds_initial_membership_to_exact_snapshot_member_source(self):
        doc = self.source_backed_document()
        doc["source_manifest"]["snapshots"][0]["source_urls"].append(
            "https://example.com/other-member-source"
        )
        doc["memberships"][0]["source"] = "https://example.com/other-member-source"
        self.assertFalse(universe.validate_universe(doc)["source_manifest_structurally_complete"])

    def test_source_manifest_rejects_member_source_count_or_identity_mismatch(self):
        for member_sources in (
            {},
            {"BBB|INE002A01018": "https://example.com/snapshot"},
            {"AAA|INE001A01018": "not-a-url"},
            {"AAA|INE001A01018": "https://example.com/not-listed-in-snapshot"},
            {"aaa|INE001A01018": "https://example.com/snapshot"},
        ):
            doc = self.source_backed_document()
            doc["source_manifest"]["snapshots"][0]["member_sources"] = member_sources
            with self.subTest(member_sources=member_sources):
                self.assertFalse(
                    universe.validate_universe(doc)["source_manifest_structurally_complete"]
                )

    def test_source_manifest_binds_each_member_to_exact_evidence_file(self):
        broken_records = (
            {},
            {"AAA|INE001A01018": {
                "source_url": "https://example.com/other",
                "evidence_file": "snapshot-evidence.pdf", "sha256": "b" * 64,
            }},
            {"AAA|INE001A01018": {
                "source_url": "https://example.com/snapshot",
                "evidence_file": "missing.pdf", "sha256": "b" * 64,
            }},
            {"AAA|INE001A01018": {
                "source_url": "https://example.com/snapshot",
                "evidence_file": "snapshot-evidence.pdf", "sha256": "c" * 64,
            }},
        )
        for records in broken_records:
            doc = self.source_backed_document()
            doc["source_manifest"]["snapshots"][0]["member_evidence"] = records
            with self.subTest(member_evidence=records):
                self.assertFalse(
                    universe.validate_universe(doc)["source_manifest_structurally_complete"]
                )

    def test_source_manifest_requires_start_event_to_match_membership_identity_and_date(self):
        doc = self.source_backed_document()
        member = doc["memberships"][0]
        member["effective_from"] = "2025-01-01"
        member["source"] = "https://example.com/change"
        event = doc["change_events"][0]
        event.update({
            "action": "ADD", "effective_date": "2025-01-01",
            "symbol": "AAA", "isin": "INE001A01018",
        })
        self.assertTrue(universe.validate_universe(doc)["source_manifest_structurally_complete"])

        for field, value in (
            ("effective_date", "2025-01-02"),
            ("symbol", "OTHER"),
            ("isin", "INE999A01018"),
            ("action", "REMOVE"),
        ):
            broken = self.source_backed_document()
            broken["memberships"][0]["effective_from"] = "2025-01-01"
            broken["memberships"][0]["source"] = "https://example.com/change"
            broken["change_events"][0].update({
                "action": "ADD", "effective_date": "2025-01-01",
                "symbol": "AAA", "isin": "INE001A01018",
            })
            broken["change_events"][0][field] = value
            with self.subTest(field=field):
                self.assertFalse(
                    universe.validate_universe(broken)["source_manifest_structurally_complete"]
                )


if __name__ == "__main__":
    unittest.main()

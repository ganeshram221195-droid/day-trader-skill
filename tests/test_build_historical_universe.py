import csv
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "build_historical_universe", ROOT / "trader-india" / "build_historical_universe.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

URL = "https://www.niftyindices.com/reports/historical-data"
A = ("AAA", "INE001A01018")
B = ("BBB", "INE002A01018")
C = ("CCC", "INE003A01018")


class HistoricalUniverseBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.snapshots = self.root / "snapshots"
        self.snapshots.mkdir()
        self.changes = self.root / "changes.csv"
        (self.snapshots / "official-monthly.zip").write_bytes(b"test snapshot source")
        (self.root / "official-change.pdf").write_bytes(b"test change source")

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **kwargs):
        return builder.build_archive(self.snapshots, self.changes, expected_members=None, **kwargs)

    def write_snapshot(self, month, members):
        path = self.snapshots / (month + ".csv")
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["Symbol", "ISIN", "Source_URL", "Evidence_File", "Verified"])
            writer.writeheader()
            for symbol, isin in members:
                writer.writerow({"Symbol": symbol, "ISIN": isin, "Source_URL": URL, "Evidence_File": "official-monthly.zip", "Verified": "true"})
        return path

    def write_events(self, rows):
        with self.changes.open("w", newline="", encoding="utf-8") as handle:
            fields = ["Index_Name", "Effective_Date", "Action", "Symbol", "Old_Symbol", "ISIN", "Source_URL", "Evidence_File", "Verified"]
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({
                    "Index_Name": "NIFTY 50", "Effective_Date": row[0], "Action": row[1], "Symbol": row[2],
                    "Old_Symbol": row[3] if len(row) > 3 else "",
                    "ISIN": row[4] if len(row) > 4 else row[3],
                    "Source_URL": URL, "Evidence_File": "official-change.pdf", "Verified": "true",
                })

    def test_builds_and_reconciles_add_remove_intervals(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_snapshot("2025-02", [A, C])
        self.write_snapshot("2025-03", [A, C])
        self.write_events([
            ("2025-02-10", "REMOVE", B[0], "", B[1]),
            ("2025-02-10", "ADD", C[0], "", C[1]),
        ])
        archive = self.build()
        by_identity = {(row["symbol"], row["isin"]): row for row in archive["memberships"]}
        self.assertEqual(by_identity[A]["effective_from"], "2025-01-31")
        self.assertEqual(by_identity[A]["effective_to"], "2025-03-31")
        self.assertEqual(by_identity[B]["effective_to"], "2025-02-09")
        self.assertEqual(by_identity[C]["effective_from"], "2025-02-10")
        self.assertEqual(len(archive["source_manifest"]["snapshots"]), 3)
        self.assertEqual(
            archive["source_manifest"]["snapshots"][0]["member_sources"],
            {"AAA|INE001A01018": URL, "BBB|INE002A01018": URL},
        )
        self.assertEqual(
            archive["source_manifest"]["snapshots"][0]["member_evidence"],
            {
                "AAA|INE001A01018": {
                    "source_url": URL, "evidence_file": "official-monthly.zip",
                    "sha256": builder._sha256(self.snapshots / "official-monthly.zip"),
                },
                "BBB|INE002A01018": {
                    "source_url": URL, "evidence_file": "official-monthly.zip",
                    "sha256": builder._sha256(self.snapshots / "official-monthly.zip"),
                },
            },
        )
        self.assertEqual(
            archive["source_manifest"]["snapshots"][1]["member_sources"],
            {"AAA|INE001A01018": URL, "CCC|INE003A01018": URL},
        )
        self.assertEqual(len(archive["change_events"]), 2)
        self.assertTrue(archive["coverage_verified"])

    def test_enforces_default_nifty50_member_count(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "expected exactly 50"):
            builder.build_archive(self.snapshots, self.changes)

    def test_same_day_remove_precedes_add_for_reused_symbol(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [("AAA", B[1])])
        self.write_events([
            ("2025-02-10", "ADD", "AAA", "", B[1]),
            ("2025-02-10", "REMOVE", "AAA", "", A[1]),
        ])
        archive = self.build()
        old = next(row for row in archive["memberships"] if row["isin"] == A[1])
        new = next(row for row in archive["memberships"] if row["isin"] == B[1])
        self.assertEqual(old["effective_to"], "2025-02-09")
        self.assertEqual(new["effective_from"], "2025-02-10")

    def test_rejects_missing_effective_dated_event(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_snapshot("2025-02", [A, C])
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "Snapshot reconciliation failed"):
            self.build()

    def test_rejects_monthly_snapshot_gap(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-03", [A])
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "Monthly snapshot gap"):
            self.build()

    def test_rejects_unverified_snapshot_row(self):
        self.write_snapshot("2025-01", [A])
        path = self.snapshots / "2025-01.csv"
        content = path.read_text().replace(",true", ",false")
        path.write_text(content)
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "must be explicitly true"):
            self.build()

    def test_rejects_unverified_change_event(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([("2025-02-10", "ADD", B[0], "", B[1])])
        content = self.changes.read_text().replace(",true", ",false")
        self.changes.write_text(content)
        with self.assertRaisesRegex(builder.ArchiveBuildError, "must be explicitly true"):
            self.build()

    def test_rejects_snapshot_evidence_path_traversal(self):
        self.write_snapshot("2025-01", [A])
        (self.root / "outside.bin").write_bytes(b"outside evidence")
        path = self.snapshots / "2025-01.csv"
        path.write_text(path.read_text().replace("official-monthly.zip", "../outside.bin"))
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "must stay within the source directory"):
            self.build()

    def test_rejects_change_evidence_path_traversal(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([("2025-02-10", "ADD", B[0], "", B[1])])
        (self.root / "outside.bin").write_bytes(b"outside evidence")
        self.changes.write_text(self.changes.read_text().replace("official-change.pdf", "../outside.bin"))
        with self.assertRaisesRegex(builder.ArchiveBuildError, "must stay within the source directory"):
            self.build()

    def test_rejects_symlink_evidence_escape(self):
        self.write_snapshot("2025-01", [A])
        outside = self.root / "outside.bin"
        outside.write_bytes(b"outside evidence")
        link = self.snapshots / "escaped-evidence.bin"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are unavailable")
        path = self.snapshots / "2025-01.csv"
        path.write_text(path.read_text().replace("official-monthly.zip", "escaped-evidence.bin"))
        self.write_events([])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "must stay within the source directory"):
            self.build()


    def test_rejects_malformed_snapshot_source_urls(self):
        for source in ("https://", "https:///missing-host",
                       "https:// bad.example/path", "https://bad.example/has space",
                       "https://user:password@example.com/report",
                       "https://example.com:invalid/report", "https://example.com\\\\bad"):
            with self.subTest(source=source):
                self.write_snapshot("2025-01", [A])
                path = self.snapshots / "2025-01.csv"
                path.write_text(path.read_text().replace(URL, source), encoding="utf-8")
                self.write_events([])
                with self.assertRaisesRegex(builder.ArchiveBuildError, "valid HTTPS URL"):
                    self.build()
                path.unlink()
                self.changes.unlink(missing_ok=True)

    def test_rejects_malformed_change_event_source_urls(self):
        for source in ("https://", "https:///missing-host",
                       "https:// bad.example/path", "https://bad.example/has space",
                       "https://user:password@example.com/notice",
                       "https://example.com:invalid/notice", "https://example.com\\\\bad"):
            with self.subTest(source=source):
                self.write_snapshot("2025-01", [A])
                self.write_snapshot("2025-02", [A, B])
                self.write_events([("2025-02-10", "ADD", B[0], "", B[1])])
                self.changes.write_text(
                    self.changes.read_text(encoding="utf-8").replace(URL, source),
                    encoding="utf-8")
                with self.assertRaisesRegex(builder.ArchiveBuildError, "valid HTTPS URL"):
                    self.build()
                for path in self.snapshots.glob("*.csv"):
                    path.unlink()
                self.changes.unlink(missing_ok=True)

    def test_rejects_change_without_source_url(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([("2025-02-10", "ADD", B[0], "", B[1])])
        content = self.changes.read_text().replace(URL, "not-a-url")
        self.changes.write_text(content)
        with self.assertRaisesRegex(builder.ArchiveBuildError, "valid HTTPS URL"):
            self.build()

    def test_supports_rename_by_isin(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [("NEWAAA", A[1])])
        self.write_events([("2025-02-10", "RENAME", "NEWAAA", "AAA", A[1])])
        archive = self.build()
        old = next(row for row in archive["memberships"] if row["symbol"] == "AAA")
        new = next(row for row in archive["memberships"] if row["symbol"] == "NEWAAA")
        self.assertEqual(old["effective_to"], "2025-02-09")
        self.assertEqual(new["effective_from"], "2025-02-10")
        self.assertEqual(old["isin"], new["isin"])

    def test_keeps_delisted_member_unmapped_instead_of_fabricating_key(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A])
        self.write_events([])
        archive = self.build()
        self.assertIsNone(archive["memberships"][0]["instrument_key"])
        self.assertFalse(archive["memberships"][0]["instrument_key_verified"])

    def test_rejects_add_of_already_active_isin(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A])
        self.write_events([("2025-02-10", "ADD", A[0], "", A[1])])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "already active ISIN"):
            self.build()



    def test_rejects_change_event_from_another_index(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([("2025-02-10", "ADD", B[0], "", B[1])])
        content = self.changes.read_text().replace("NIFTY 50", "NIFTY 500")
        self.changes.write_text(content)
        with self.assertRaisesRegex(builder.ArchiveBuildError, "Index_Name must match"):
            self.build()


    def write_instrument_map(self, rows):
        path = self.root / "instrument-map.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                "Symbol", "ISIN", "Instrument_Key", "Instrument_Key_Verified"
            ])
            writer.writeheader()
            writer.writerows(rows)
        return path

    def test_accepts_instrument_key_matching_isin(self):
        path = self.write_instrument_map([{
            "Symbol": A[0], "ISIN": A[1],
            "Instrument_Key": "NSE_EQ|" + A[1],
            "Instrument_Key_Verified": "true",
        }])
        mapping = builder.load_instrument_map(path)
        self.assertEqual(mapping[(A[0], A[1])]["instrument_key"], "NSE_EQ|" + A[1])

    def test_rejects_instrument_key_for_different_isin(self):
        path = self.write_instrument_map([{
            "Symbol": A[0], "ISIN": A[1],
            "Instrument_Key": "NSE_EQ|" + B[1],
            "Instrument_Key_Verified": "true",
        }])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "matching NSE_EQ"):
            builder.load_instrument_map(path)

    def test_rejects_malformed_instrument_map_isin(self):
        path = self.write_instrument_map([{
            "Symbol": A[0], "ISIN": "BAD",
            "Instrument_Key": "NSE_EQ|BAD",
            "Instrument_Key_Verified": "true",
        }])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "valid Symbol, ISIN"):
            builder.load_instrument_map(path)

    def test_rejects_duplicate_instrument_map_symbol(self):
        path = self.write_instrument_map([
            {"Symbol": A[0], "ISIN": A[1], "Instrument_Key": "NSE_EQ|" + A[1], "Instrument_Key_Verified": "true"},
            {"Symbol": A[0], "ISIN": B[1], "Instrument_Key": "NSE_EQ|" + B[1], "Instrument_Key_Verified": "true"},
        ])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "Duplicate instrument map symbol"):
            builder.load_instrument_map(path)

    def test_rejects_change_file_without_index_name_column(self):
        self.write_snapshot("2025-01", [A])
        self.write_snapshot("2025-02", [A])
        with self.changes.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                "Effective_Date", "Action", "Symbol", "ISIN",
                "Source_URL", "Evidence_File", "Verified"
            ])
            writer.writeheader()
        with self.assertRaisesRegex(builder.ArchiveBuildError, "requires Index_Name"):
            self.build()

    def test_cli_refuses_existing_output_before_building_archive(self):
        output = self.root / "archive.json"
        output.write_text("preserve-me", encoding="utf-8")
        with self.assertRaises(SystemExit) as raised:
            builder.main(["--snapshots-dir", str(self.snapshots), "--changes-csv", str(self.changes),
                          "--expected-members", "0", "--out", str(output)])
        self.assertEqual(raised.exception.code, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), "preserve-me")

    def test_cli_rejects_output_path_equal_to_change_input(self):
        self.write_snapshot("2025-01", [A])
        self.write_events([])
        with self.assertRaises(SystemExit) as raised:
            builder.main(["--snapshots-dir", str(self.snapshots), "--changes-csv", str(self.changes),
                          "--expected-members", "0", "--out", str(self.changes)])
        self.assertEqual(raised.exception.code, 1)

    def test_preserves_each_initial_membership_source_url(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([])
        path = self.snapshots / "2025-01.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0]["Source_URL"] = "https://example.com/evidence-a"
        rows[1]["Source_URL"] = "https://example.com/evidence-b"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

        archive = self.build()
        sources = {row["isin"]: row["source"] for row in archive["memberships"]}
        self.assertEqual(sources[A[1]], "https://example.com/evidence-a")
        self.assertEqual(sources[B[1]], "https://example.com/evidence-b")


    def test_orders_same_day_renames_by_symbol_vacancy_dependencies(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_snapshot("2025-02", [("ZZZ", A[1]), ("AAA", B[1])])
        self.write_events([
            ("2025-02-10", "RENAME", "ZZZ", "AAA", A[1]),
            ("2025-02-10", "RENAME", "AAA", "BBB", B[1]),
        ])
        archive = self.build()
        old_a = next(row for row in archive["memberships"]
                     if row["isin"] == A[1] and row["symbol"] == "AAA")
        new_a = next(row for row in archive["memberships"]
                     if row["isin"] == A[1] and row["symbol"] == "ZZZ")
        old_b = next(row for row in archive["memberships"]
                     if row["isin"] == B[1] and row["symbol"] == "BBB")
        new_b = next(row for row in archive["memberships"]
                     if row["isin"] == B[1] and row["symbol"] == "AAA")
        self.assertEqual(old_a["effective_to"], "2025-02-09")
        self.assertEqual(new_a["effective_from"], "2025-02-10")
        self.assertEqual(old_b["effective_to"], "2025-02-09")
        self.assertEqual(new_b["effective_from"], "2025-02-10")


    def test_rejects_cyclic_same_day_symbol_renames(self):
        self.write_snapshot("2025-01", [A, B])
        self.write_snapshot("2025-02", [A, B])
        self.write_events([
            ("2025-02-10", "RENAME", "BBB", "AAA", A[1]),
            ("2025-02-10", "RENAME", "AAA", "BBB", B[1]),
        ])
        with self.assertRaisesRegex(builder.ArchiveBuildError, "Cyclic same-day RENAME dependencies"):
            self.build()


if __name__ == "__main__":
    unittest.main()

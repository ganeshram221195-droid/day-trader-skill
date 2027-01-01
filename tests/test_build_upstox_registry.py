import contextlib
import csv
import gzip
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "build_upstox_registry", ROOT / "trader-india" / "build_upstox_registry.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class BuildUpstoxRegistryTests(unittest.TestCase):
    def fixtures(self):
        constituents = ["Symbol,Company Name,Series,ISIN Code"]
        bod = []
        for i in range(50):
            symbol = "SYM%02d" % i
            isin = "INE%08d1" % i
            constituents.append("%s,Company %d,EQ,%s" % (symbol, i, isin))
            bod.append({
                "segment": "NSE_EQ", "exchange": "NSE", "instrument_type": "EQ",
                "trading_symbol": symbol, "instrument_key": "NSE_EQ|" + isin,
                "isin": isin, "tick_size": 5.0, "name": "Company %d" % i
            })
        return ("\n".join(constituents) + "\n").encode(), gzip.compress(json.dumps(bod).encode())

    def test_builds_exactly_50_verified_keys_and_preserves_native_tick_size(self):
        constituents, bod = self.fixtures()
        rows = builder.build_registry(constituents, bod)
        self.assertEqual(len(rows), 50)
        self.assertTrue(all(row["instrument_key_verified"] for row in rows))
        self.assertTrue(all(row["tick_size_native"] == 5.0 for row in rows))
        self.assertTrue(all(row["tick_size_verified"] is False for row in rows))
        self.assertNotIn("tick_size", rows[0])

    def mii_fixture(self, tick="0.05"):
        rows = ["ISIN,TckrSymb,SctySrs,TickSz"]
        for i in range(50):
            rows.append("INE%08d1,SYM%02d,EQ,%s" % (i, i, tick))
        return gzip.compress(("\n".join(rows) + "\n").encode())

    def test_parses_mii_tick_size_by_named_columns_without_unit_conversion(self):
        parsed = builder.parse_nse_mii_security_master(self.mii_fixture())
        self.assertEqual(parsed["INE000000001"]["symbol"], "SYM00")
        self.assertEqual(parsed["INE000000001"]["tick_size_native"], 0.05)

    def test_registry_joins_mii_tick_size_by_isin_and_keeps_it_unverified(self):
        constituents, bod = self.fixtures()
        rows = builder.build_registry(constituents, bod, self.mii_fixture("0.01"))
        self.assertEqual(rows[0]["nse_mii_tick_size_native"], 0.01)
        self.assertEqual(rows[0]["nse_mii_tick_size_unit"], "NSE_MII_UNIT_UNVERIFIED")
        self.assertIs(rows[0]["tick_size_verified"], False)
        self.assertNotIn("tick_size", rows[0])

    def test_mii_rejects_missing_tick_column(self):
        broken = gzip.compress(b"ISIN,TckrSymb,SctySrs\nINE00000001,SYM00,EQ\n")
        with self.assertRaises(builder.RegistryBuildError):
            builder.parse_nse_mii_security_master(broken)

    def test_mii_rejects_invalid_tick_size(self):
        with self.assertRaises(builder.RegistryBuildError):
            builder.parse_nse_mii_security_master(self.mii_fixture("0"))

    def test_mii_join_rejects_missing_isin(self):
        constituents, bod = self.fixtures()
        only_one = gzip.compress(b"ISIN,TckrSymb,SctySrs,TickSz\nINE00000001,SYM00,EQ,0.05\n")
        with self.assertRaises(builder.RegistryBuildError):
            builder.build_registry(constituents, bod, only_one)

    def test_rejects_incomplete_constituent_universe(self):
        with self.assertRaises(builder.RegistryBuildError):
            builder.parse_constituents(b"Symbol,Company Name,Series,ISIN Code\nAAA,A,EQ,INE123A01016\n")

    def test_rejects_missing_instrument(self):
        constituents, bod = self.fixtures()
        with self.assertRaises(builder.RegistryBuildError):
            builder.build_registry(constituents, gzip.compress(b"[]"))


    def test_cli_refuses_existing_output_before_downloading_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "registry.json"
            output.write_text("preserve-me", encoding="utf-8")
            with self.assertRaises(SystemExit) as raised:
                with contextlib.redirect_stderr(io.StringIO()):
                    builder.main(["--out", str(output)])
            self.assertEqual(raised.exception.code, 1)
            self.assertEqual(output.read_text(encoding="utf-8"), "preserve-me")

    def test_cli_rejects_output_path_equal_to_local_input(self):
        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / "source.csv"
            source.write_text("source-preserved", encoding="utf-8")
            with self.assertRaises(SystemExit) as raised:
                with contextlib.redirect_stderr(io.StringIO()):
                    builder.main([
                        "--constituents-csv", str(source),
                        "--upstox-bod-gz", str(source),
                        "--out", str(source),
                    ])
            self.assertEqual(raised.exception.code, 1)
            self.assertEqual(source.read_text(encoding="utf-8"), "source-preserved")


if __name__ == "__main__":
    unittest.main()

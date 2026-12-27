import csv
import gzip
import importlib.util
import io
import json
import pathlib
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

    def test_rejects_incomplete_constituent_universe(self):
        with self.assertRaises(builder.RegistryBuildError):
            builder.parse_constituents(b"Symbol,Company Name,Series,ISIN Code\nAAA,A,EQ,INE123A01016\n")

    def test_rejects_missing_instrument(self):
        constituents, bod = self.fixtures()
        with self.assertRaises(builder.RegistryBuildError):
            builder.build_registry(constituents, gzip.compress(b"[]"))


if __name__ == "__main__":
    unittest.main()

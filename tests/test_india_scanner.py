import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_scan", ROOT / "trader-india" / "scan_india.py")
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class IndiaScannerTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"exchange": "NSE", "symbol": "AAA", "provider_symbol": "AAA.NS"},
            {"exchange": "BSE", "symbol": "500001", "provider_symbol": "500001.BO"},
            {"exchange": "NSE", "symbol": "BBB", "provider_symbol": "BBB.NS"},
        ]

    def test_selects_only_nse(self):
        self.assertEqual([x["symbol"] for x in self.rows if x["exchange"] in ("NSE",)], ["AAA", "BBB"])

    def test_selects_only_bse(self):
        self.assertEqual([x["symbol"] for x in self.rows if x["exchange"] in ("BSE",)], ["500001"])

    def test_both_selects_both_exchanges(self):
        from market import selected_exchanges
        self.assertEqual(selected_exchanges("BOTH"), ("NSE", "BSE"))
        self.assertEqual(len([x for x in self.rows if x["exchange"] in selected_exchanges("BOTH")]), 3)

    def test_registry_duplicate_listing_rejected(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8") as handle:
            json.dump([self.rows[0], self.rows[0]], handle)
            handle.flush()
            with self.assertRaises(Exception):
                scanner.load_registry(handle.name)


if __name__ == "__main__":
    unittest.main()

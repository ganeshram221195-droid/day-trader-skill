import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "scan_upstox", ROOT / "trader-india" / "scan_upstox.py"
)
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class UpstoxScannerTests(unittest.TestCase):
    def test_registry_keeps_exchange_specific_keys(self):
        rows = [
            {"exchange": "NSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE123A01016"},
            {"exchange": "BSE", "symbol": "500001", "instrument_key": "BSE_EQ|INE123A01016"},
        ]
        self.assertEqual(len(scanner.load_registry_from_rows(rows, ("NSE", "BSE"))), 2)

    def test_rejects_mismatched_exchange_key(self):
        rows = [{"exchange": "BSE", "symbol": "AAA", "instrument_key": "NSE_EQ|INE123A01016"}]
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.load_registry_from_rows(rows, ("BSE",))

    def test_orb_requires_five_minute_bars(self):
        with self.assertRaises(scanner.upstox.UpstoxDataError):
            scanner.run_scan([], interval=1, strategy="orb")


if __name__ == "__main__":
    unittest.main()

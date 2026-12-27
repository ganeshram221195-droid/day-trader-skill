import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_data", ROOT / "trader-india" / "data.py")
data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data)


class IndiaDataTests(unittest.TestCase):
    def instrument(self, exchange="NSE", symbol="RELIANCE", provider_symbol="RELIANCE.NS", **extra):
        item = {"exchange": exchange, "symbol": symbol, "provider_symbol": provider_symbol}
        item.update(extra)
        return item

    def test_requires_explicit_provider_symbol(self):
        with self.assertRaises(data.DataError):
            data.validate_instrument({"exchange": "BSE", "symbol": "500325"})

    def test_validates_exchange_and_keeps_provider_mapping(self):
        item = data.validate_instrument(self.instrument())
        self.assertEqual(item["exchange"], "NSE")
        self.assertEqual(item["provider_symbol"], "RELIANCE.NS")
        bse = data.validate_instrument(self.instrument("BSE", "500325", "500325.BO"))
        self.assertEqual(bse["provider_symbol"], "500325.BO")

    def test_both_is_not_an_instrument_exchange(self):
        with self.assertRaises(Exception):
            data.validate_instrument(self.instrument("BOTH", "RELIANCE", "RELIANCE.NS"))

    def test_chart_bars_keep_exchange_identity_and_ist_time(self):
        doc = {
            "chart": {"result": [{
                "timestamp": [1798775100],
                "indicators": {"quote": [{
                    "open": [100.0], "high": [102.0], "low": [99.0],
                    "close": [101.0], "volume": [500]
                }]}
            }], "error": None}
        }
        item = data.validate_instrument(self.instrument("BSE", "500325", "500325.BO"))
        bars = data.parse_chart(doc, item)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["exchange"], "BSE")
        self.assertEqual(bars[0]["symbol"], "500325")
        self.assertTrue(bars[0]["timestamp"].endswith("+05:30"))

    def test_cross_listings_group_only_with_verified_identity(self):
        rows = [
            self.instrument("NSE", "RELIANCE", "RELIANCE.NS", isin="INE002A01018"),
            self.instrument("BSE", "500325", "500325.BO", isin="INE002A01018")
        ]
        groups = data.group_listings_by_company(rows)
        self.assertEqual(len(groups), 1)
        self.assertEqual({x["exchange"] for x in list(groups.values())[0]}, {"NSE", "BSE"})


if __name__ == "__main__":
    unittest.main()

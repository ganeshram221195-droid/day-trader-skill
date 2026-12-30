import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_orb", ROOT / "trader-india" / "orb.py")
orb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(orb)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def bar(hour, minute, high, low, close, symbol="AAA"):
    stamp = datetime.datetime(2026, 12, 28, hour, minute, tzinfo=IST)
    return {"timestamp": stamp.isoformat(), "exchange": "NSE", "symbol": symbol,
            "open": low, "high": high, "low": low, "close": close, "volume": 1000}


class IndiaOrbTests(unittest.TestCase):
    def test_waits_until_range_is_complete(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101)]
        result = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 29, tzinfo=IST))
        self.assertEqual(result["status"], "FORMING_RANGE")

    def test_breakout_requires_close_above_range_high(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102), bar(9, 30, 104, 101, 103),
                bar(9, 35, 104, 101, 103.5)]
        result = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 40, tzinfo=IST))
        self.assertEqual(result["status"], "TRIGGERED")
        self.assertEqual(result["opening_range_high"], 103)
        self.assertEqual(result["trigger"]["close"], 103.5)

    def test_wick_above_range_does_not_trigger(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102), bar(9, 30, 104, 101, 102.9)]
        result = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 35, tzinfo=IST))
        self.assertEqual(result["status"], "NO_BREAKOUT")

    def test_missing_opening_range_candle_fails_closed(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "opening range is incomplete"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 35, tzinfo=IST))

    def test_duplicate_completed_timestamp_is_rejected(self):
        first = bar(9, 15, 101, 99, 100)
        bars = [first, dict(first), bar(9, 20, 102, 99, 101), bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "duplicate completed candle"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))

    def test_invalid_ohlc_relationship_is_rejected(self):
        bars = [bar(9, 15, 98, 99, 99.5), bar(9, 20, 102, 99, 101), bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "invalid OHLC relationship"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))

    def test_mixed_instrument_bars_are_rejected(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101, symbol="BBB"),
                bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "mixed instrument identities"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))

    def test_non_finite_price_is_rejected(self):
        bars = [bar(9, 15, float("nan"), 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "finite positive"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))


if __name__ == "__main__":
    unittest.main()

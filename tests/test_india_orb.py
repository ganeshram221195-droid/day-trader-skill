import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_orb", ROOT / "trader-india" / "orb.py")
orb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(orb)
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def bar(hour, minute, high, low, close):
    stamp = datetime.datetime(2026, 12, 28, hour, minute, tzinfo=IST)
    return {"timestamp": stamp.isoformat(), "exchange": "NSE", "symbol": "AAA",
            "high": high, "low": low, "close": close, "volume": 1000}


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


if __name__ == "__main__":
    unittest.main()

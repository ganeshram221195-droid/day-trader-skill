import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "india_orb", ROOT / "trader-india" / "orb.py"
)
orb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(orb)


class CompletedSessionIntegrityTests(unittest.TestCase):
    def bars(self, count):
        start = datetime.datetime(2026, 12, 30, 9, 15, tzinfo=orb.IST)
        result = []
        for index in range(count):
            stamp = start + datetime.timedelta(minutes=5 * index)
            result.append({
                "timestamp": stamp.isoformat(),
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "volume": 1000,
            })
        return result

    def test_after_close_rejects_contiguous_but_truncated_session(self):
        now = datetime.datetime(2026, 12, 30, 15, 35, tzinfo=orb.IST)
        # Last candle starts at 14:00 and ends at 14:05; all supplied bars
        # are contiguous, but the session feed is missing its final segment.
        with self.assertRaisesRegex(orb.OrbError, "completed session data is incomplete"):
            orb.evaluate_orb(self.bars(58), now)

    def test_after_close_accepts_complete_session_through_1530(self):
        now = datetime.datetime(2026, 12, 30, 15, 35, tzinfo=orb.IST)
        result = orb.evaluate_orb(self.bars(75), now)
        self.assertEqual(result["status"], "NO_BREAKOUT")


if __name__ == "__main__":
    unittest.main()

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


    def test_breakout_below_session_vwap_is_not_triggered(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102),
                dict(bar(9, 30, 110, 100, 104), volume=100000)]
        result = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 35, tzinfo=IST))
        self.assertEqual(result["status"], "NO_VWAP_CONFIRMATION")
        self.assertGreater(result["first_breakout_without_vwap"]["vwap"], 104)
        self.assertIsNone(result["trigger"])

    def test_breakout_requires_close_above_both_range_and_vwap(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102),
                dict(bar(9, 30, 110, 100, 104), volume=100000),
                bar(9, 35, 107, 105, 106)]
        result = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 40, tzinfo=IST))
        self.assertEqual(result["status"], "TRIGGERED")
        self.assertEqual(result["trigger"]["time"], "2026-12-28T09:35:00+05:30")
        self.assertGreater(result["trigger"]["close"], result["trigger"]["vwap"])

    def test_vwap_does_not_use_future_candle_volume(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102), bar(9, 30, 104, 101, 103),
                bar(9, 35, 105, 102, 104)]
        baseline = orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 40, tzinfo=IST))
        with_future = orb.evaluate_orb(
            bars + [dict(bar(9, 40, 200, 190, 195), volume=10000000)],
            datetime.datetime(2026, 12, 28, 9, 45, tzinfo=IST))
        self.assertEqual(baseline["trigger"]["time"], with_future["trigger"]["time"])
        self.assertEqual(baseline["trigger"]["vwap"], with_future["trigger"]["vwap"])

    def test_missing_volume_fails_closed(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102)]
        del bars[1]["volume"]
        with self.assertRaisesRegex(orb.OrbError, "requires a non-negative integer volume"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))

    def test_stale_latest_completed_candle_fails_closed(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
            bar(9, 30, 104, 101, 103),
        ]
        now = datetime.datetime(2026, 12, 28, 9, 38, tzinfo=IST)
        with self.assertRaisesRegex(orb.OrbError, "market data is stale"):
            orb.evaluate_orb(bars, now)

    def test_latest_completed_candle_within_two_minute_grace_is_accepted(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
            bar(9, 30, 104, 101, 103),
        ]
        now = datetime.datetime(2026, 12, 28, 9, 37, tzinfo=IST)
        result = orb.evaluate_orb(bars, now)
        self.assertEqual(result["status"], "NO_BREAKOUT")

    def test_session_gap_after_opening_range_fails_closed(self):
        bars = [bar(9, 15, 101, 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102), bar(9, 35, 105, 102, 104)]
        with self.assertRaisesRegex(orb.OrbError, "session candle sequence is incomplete"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 40, tzinfo=IST))

    def test_zero_session_volume_fails_closed(self):
        bars = [dict(bar(9, 15, 101, 99, 100), volume=0),
                dict(bar(9, 20, 102, 99, 101), volume=0),
                dict(bar(9, 25, 103, 100, 102), volume=0)]
        with self.assertRaisesRegex(orb.OrbError, "completed session volume is zero"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))

    def test_non_finite_price_is_rejected(self):
        bars = [bar(9, 15, float("nan"), 99, 100), bar(9, 20, 102, 99, 101),
                bar(9, 25, 103, 100, 102)]
        with self.assertRaisesRegex(orb.OrbError, "finite positive"):
            orb.evaluate_orb(bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST))


    def test_vwap_rejects_non_finite_price_volume_product(self):
        bars = [
            bar(9, 15, 1.7e308, 1.6e308, 1.65e308),
            bar(9, 20, 1.7e308, 1.6e308, 1.65e308),
            bar(9, 25, 1.7e308, 1.6e308, 1.65e308),
        ]
        for item in bars:
            item["volume"] = 2
        with self.assertRaisesRegex(orb.OrbError, "VWAP arithmetic exceeded safe numeric limits"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST)
            )

    def test_vwap_rejects_volume_too_large_for_safe_arithmetic(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
        ]
        bars[0]["volume"] = 10 ** 400
        with self.assertRaisesRegex(orb.OrbError, "VWAP arithmetic exceeded safe numeric limits"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST)
            )


    def test_oversized_integer_price_fails_closed(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
        ]
        bars[0]["high"] = 10 ** 400
        with self.assertRaisesRegex(orb.OrbError, "finite positive number"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST)
            )


    def test_unhashable_instrument_identity_is_rejected_cleanly(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
        ]
        bars[1]["symbol"] = ["AAA"]
        with self.assertRaisesRegex(orb.OrbError, "identity fields must be strings"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST)
            )

    def test_empty_instrument_identity_is_rejected_cleanly(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
        ]
        bars[1]["exchange"] = " "
        with self.assertRaisesRegex(orb.OrbError, "identity fields cannot be empty"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 30, tzinfo=IST)
            )


    def test_malformed_identity_on_incomplete_bar_fails_closed(self):
        bars = [
            bar(9, 15, 101, 99, 100),
            bar(9, 20, 102, 99, 101),
            bar(9, 25, 103, 100, 102),
            bar(9, 30, 104, 101, 103),
        ]
        bars[-1]["symbol"] = ["AAA"]
        with self.assertRaisesRegex(orb.OrbError, "identity fields must be strings"):
            orb.evaluate_orb(
                bars, datetime.datetime(2026, 12, 28, 9, 32, tzinfo=IST)
            )


if __name__ == "__main__":
    unittest.main()

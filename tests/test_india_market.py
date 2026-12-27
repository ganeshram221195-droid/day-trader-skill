import datetime
import importlib.util
import pathlib
import unittest

_spec = importlib.util.spec_from_file_location('india_market', pathlib.Path(__file__).parents[1] / 'trader-india' / 'market.py')
market = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(market)

class IndiaMarketTests(unittest.TestCase):
    def test_yahoo_symbol_mapping(self):
        self.assertEqual(market.yahoo_symbol('reliance'), 'RELIANCE.NS')
        self.assertEqual(market.yahoo_symbol('RELIANCE.NS'), 'RELIANCE.NS')
    def test_invalid_symbol_is_rejected(self):
        with self.assertRaises(market.MarketConfigError):
            market.yahoo_symbol('RELIANCE;DROP')
    def test_ist_conversion(self):
        utc = datetime.datetime(2026, 1, 1, 3, 45, tzinfo=datetime.timezone.utc)
        self.assertEqual(market.as_ist(utc).strftime('%H:%M'), '09:15')
    def test_regular_session_boundaries(self):
        opened = datetime.datetime(2026, 1, 5, 9, 15, tzinfo=market.IST)
        closed = datetime.datetime(2026, 1, 5, 15, 30, tzinfo=market.IST)
        self.assertTrue(market.is_regular_session_time(opened))
        self.assertFalse(market.is_regular_session_time(closed))
    def test_weekend_and_holiday(self):
        monday = datetime.date(2026, 1, 5)
        saturday = datetime.date(2026, 1, 3)
        self.assertTrue(market.is_trading_day(monday))
        self.assertFalse(market.is_trading_day(saturday))
        self.assertFalse(market.is_trading_day(monday, ['2026-01-05']))

if __name__ == '__main__':
    unittest.main()

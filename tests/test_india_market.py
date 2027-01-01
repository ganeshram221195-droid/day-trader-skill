import datetime
import importlib.util
import pathlib
import unittest

_spec = importlib.util.spec_from_file_location('india_market', pathlib.Path(__file__).parents[1] / 'trader-india' / 'market.py')
market = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(market)


class IndiaMarketTests(unittest.TestCase):
    def test_exchange_selection(self):
        self.assertEqual(market.selected_exchanges('NSE'), ('NSE',))
        self.assertEqual(market.selected_exchanges('BSE'), ('BSE',))
        self.assertEqual(market.selected_exchanges('BOTH'), ('NSE', 'BSE'))

    def test_provider_symbol_mapping(self):
        self.assertEqual(market.yahoo_symbol('reliance', 'NSE'), 'RELIANCE.NS')
        self.assertEqual(market.yahoo_symbol('RELIANCE.NS', 'NSE'), 'RELIANCE.NS')
        self.assertEqual(market.yahoo_symbol('500325', 'BSE'), '500325.BO')
        self.assertEqual(market.yahoo_symbol('RELIANCE', 'BSE'), 'RELIANCE.BO')

    def test_mismatched_suffix_and_both_listing_rejected(self):
        with self.assertRaises(market.MarketConfigError):
            market.yahoo_symbol('RELIANCE.BO', 'NSE')
        with self.assertRaises(market.MarketConfigError):
            market.yahoo_symbol('RELIANCE', 'BOTH')

    def test_invalid_symbol_is_rejected(self):
        with self.assertRaises(market.MarketConfigError):
            market.yahoo_symbol('RELIANCE;DROP', 'NSE')

    def test_ist_conversion(self):
        utc = datetime.datetime(2026, 1, 1, 3, 45, tzinfo=datetime.timezone.utc)
        self.assertEqual(market.as_ist(utc).strftime('%H:%M'), '09:15')

    def test_regular_session_boundaries(self):
        opened = datetime.datetime(2026, 1, 5, 9, 15, tzinfo=market.IST)
        closed = datetime.datetime(2026, 1, 5, 15, 30, tzinfo=market.IST)
        self.assertTrue(market.is_regular_session_time(opened, 'NSE'))
        self.assertTrue(market.is_regular_session_time(opened, 'BSE'))
        self.assertFalse(market.is_regular_session_time(closed, 'NSE'))

    def test_holiday_configuration_requires_strict_iso_date_strings(self):
        for config in (
            None,
            [],
            {"nse_holidays": [20260105]},
            {"nse_holidays": ["20260105"]},
            {"nse_holidays": ["2026-1-5"]},
            {"nse_holidays": ["2026-W02-1"]},
        ):
            with self.subTest(config=config):
                with self.assertRaises(market.MarketConfigError):
                    market.load_holidays(config, "NSE")

    def test_weekend_and_exchange_holidays(self):
        monday = datetime.date(2026, 1, 5)
        saturday = datetime.date(2026, 1, 3)
        self.assertTrue(market.is_trading_day(monday))
        self.assertFalse(market.is_trading_day(saturday))
        self.assertFalse(market.is_trading_day(monday, ['2026-01-05']))
        config = {'nse_holidays': ['2026-01-05'], 'bse_holidays': []}
        self.assertEqual(market.load_holidays(config, 'NSE'), {'2026-01-05'})
        self.assertEqual(market.load_holidays(config, 'BSE'), set())


if __name__ == '__main__':
    unittest.main()

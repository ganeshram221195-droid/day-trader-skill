import importlib.util
import json
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "upstox_data", ROOT / "trader-india" / "upstox_data.py"
)
upstox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upstox)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class UpstoxDataTests(unittest.TestCase):
    def test_instrument_key_must_match_exchange(self):
        self.assertEqual(
            upstox._instrument_key("NSE_EQ|INE002A01018", "NSE"),
            "NSE_EQ|INE002A01018",
        )
        with self.assertRaises(upstox.UpstoxDataError):
            upstox._instrument_key("NSE_EQ|INE002A01018", "BSE")
        with self.assertRaises(upstox.UpstoxDataError):
            upstox._instrument_key("RELIANCE", "NSE")

    def test_missing_token_is_rejected(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(upstox.UpstoxDataError, "UPSTOX_ANALYTICS_TOKEN"):
                upstox._token()

    def test_historical_request_uses_v3_and_bearer_token(self):
        payload = {"status": "success", "data": {"candles": [
            ["2026-12-24T09:15:00+05:30", 100, 102, 99, 101, 1200, 0]
        ]}}
        with mock.patch.object(upstox.urllib.request, "urlopen",
                               return_value=FakeResponse(payload)) as mocked:
            bars = upstox.fetch_historical_candles(
                "BSE_EQ|INE002A01018", "BSE", "2026-12-24", "2026-12-24",
                token="test-token"
            )
        request = mocked.call_args.args[0]
        self.assertIn("/v3/historical-candle/BSE_EQ%7CINE002A01018/minutes/5/", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(bars[0]["exchange"], "BSE")
        self.assertEqual(bars[0]["volume"], 1200)
        self.assertEqual(bars[0]["close"], 101.0)

    def test_intraday_endpoint_and_sorting(self):
        payload = {"status": "success", "data": {"candles": [
            ["2026-12-24T09:20:00+05:30", 101, 103, 100, 102, 900, 0],
            ["2026-12-24T09:15:00+05:30", 100, 102, 99, 101, 800, 0],
        ]}}
        with mock.patch.object(upstox.urllib.request, "urlopen",
                               return_value=FakeResponse(payload)) as mocked:
            bars = upstox.fetch_intraday_candles(
                "NSE_EQ|INE002A01018", "NSE", token="test-token"
            )
        self.assertIn("/v3/historical-candle/intraday/", mocked.call_args.args[0].full_url)
        self.assertTrue(bars[0]["timestamp"].endswith("09:15:00+05:30"))

    def test_invalid_date_range_and_interval(self):
        with self.assertRaises(upstox.UpstoxDataError):
            upstox.fetch_historical_candles(
                "NSE_EQ|INE002A01018", "NSE", "2026-12-01", "2027-01-10",
                interval=5, token="x"
            )
        with self.assertRaises(upstox.UpstoxDataError):
            upstox.fetch_historical_candles(
                "NSE_EQ|INE002A01018", "NSE", "2026-12-01", "2026-12-01",
                interval=7, token="x"
            )

    def test_market_holiday_endpoint_and_bearer_token(self):
        payload = {"status": "success", "data": [
            {"date": "2026-12-25", "holiday_type": "TRADING_HOLIDAY",
             "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []}
        ]}
        with mock.patch.object(upstox.urllib.request, "urlopen",
                               return_value=FakeResponse(payload)) as mocked:
            rows = upstox.fetch_market_holidays(token="calendar-token")
        self.assertEqual(rows[0]["date"], "2026-12-25")
        self.assertEqual(mocked.call_args.args[0].full_url,
                         "https://api.upstox.com/v2/market/holidays")
        self.assertEqual(mocked.call_args.args[0].get_header("Authorization"),
                         "Bearer calendar-token")

    def test_market_timings_endpoint_and_date_validation(self):
        payload = {"status": "success", "data": [
            {"exchange": "NSE", "start_time": 1794127800000, "end_time": 1794133200000}
        ]}
        with mock.patch.object(upstox.urllib.request, "urlopen",
                               return_value=FakeResponse(payload)) as mocked:
            rows = upstox.fetch_market_timings("2026-11-08", token="calendar-token")
        self.assertEqual(rows[0]["exchange"], "NSE")
        self.assertIn("/v2/market/timings/2026-11-08", mocked.call_args.args[0].full_url)
        with self.assertRaisesRegex(upstox.UpstoxDataError, "YYYY-MM-DD"):
            upstox.fetch_market_timings("08-11-2026", token="x")

    def test_candle_parser_rejects_non_object_response_data(self):
        for data in (None, [], "bad", 123):
            with self.subTest(data=data):
                with self.assertRaisesRegex(upstox.UpstoxDataError, "data must be an object"):
                    upstox._parse_candles(data, "NSE", "NSE_EQ|INE002A01018")

    def test_non_finite_ohlc_is_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=bad):
                with self.assertRaisesRegex(upstox.UpstoxDataError, "non-finite"):
                    upstox._parse_candles(
                        {"candles": [["2026-12-24T09:15:00+05:30", bad, 102, 99, 101, 10]]},
                        "NSE", "NSE_EQ|INE002A01018"
                    )

    def test_fractional_or_non_finite_volume_is_rejected(self):
        for bad in (1.5, float("nan"), float("inf"), -1):
            with self.subTest(volume=bad):
                with self.assertRaisesRegex(upstox.UpstoxDataError, "volume"):
                    upstox._parse_candles(
                        {"candles": [["2026-12-24T09:15:00+05:30", 100, 102, 99, 101, bad]]},
                        "NSE", "NSE_EQ|INE002A01018"
                    )


    def test_large_integer_volume_is_preserved_without_float_rounding(self):
        exact_volume = 2 ** 53 + 1
        rows = upstox._parse_candles(
            {"candles": [["2026-12-24T09:15:00+05:30", 100, 102, 99, 101, exact_volume]]},
            "NSE", "NSE_EQ|INE002A01018"
        )
        self.assertEqual(rows[0]["volume"], exact_volume)


    def test_string_ohlc_is_rejected_instead_of_coerced(self):
        with self.assertRaisesRegex(upstox.UpstoxDataError, "JSON numbers"):
            upstox._parse_candles(
                {"candles": [["2026-12-24T09:15:00+05:30", "100", 102, 99, 101, 10]]},
                "NSE", "NSE_EQ|INE002A01018"
            )

    def test_malformed_candle_rejected(self):
        with self.assertRaises(upstox.UpstoxDataError):
            upstox._parse_candles(
                {"candles": [["2026-12-24T09:15:00", 100, 99, 101, 98, 10]]},
                "NSE", "NSE_EQ|INE002A01018"
            )


    def test_interval_rejects_boolean_float_and_string_coercion(self):
        for bad in (True, 5.0, "5"):
            with self.subTest(interval=bad):
                with self.assertRaises(upstox.UpstoxDataError):
                    upstox.fetch_intraday_candles(
                        "NSE_EQ|INE002A01018", "NSE", interval=bad, token="x"
                    )

    def test_dates_reject_non_strings_and_noncanonical_values(self):
        for bad in (True, 20261224, "2026-1-2", " 2026-12-24"):
            with self.subTest(date=bad):
                with self.assertRaises(upstox.UpstoxDataError):
                    upstox.fetch_market_timings(bad, token="x")
        with self.assertRaises(upstox.UpstoxDataError):
            upstox.fetch_historical_candles(
                "NSE_EQ|INE002A01018", "NSE", "2026-12-24", True, token="x"
            )

    def test_instrument_identity_and_token_types_are_not_coerced(self):
        for key, exchange in ((123, "NSE"), ("NSE_EQ|INE002A01018", None),
                              ("NSE_EQ|INE002A01018", 1)):
            with self.subTest(key=key, exchange=exchange):
                with self.assertRaises(upstox.UpstoxDataError):
                    upstox._instrument_key(key, exchange)
        with self.assertRaises(upstox.UpstoxDataError):
            upstox._token(123)
        with mock.patch.dict("os.environ", {"UPSTOX_ANALYTICS_TOKEN": "env-token"}):
            with self.assertRaises(upstox.UpstoxDataError):
                upstox._token("")

    def test_candles_sort_by_absolute_time_across_offsets(self):
        rows = upstox._parse_candles({"candles": [
            ["2026-12-24T09:20:00+05:30", 101, 103, 100, 102, 9],
            ["2026-12-24T03:48:00+00:00", 100, 102, 99, 101, 8],
            ["2026-12-24T09:15:00+05:30", 99, 101, 98, 100, 7],
        ]}, "NSE", "NSE_EQ|INE002A01018")
        self.assertEqual([x["volume"] for x in rows], [7, 8, 9])

    def test_request_rejects_malformed_json_shapes_and_timeout(self):
        for payload in ([], None, {"status": "success", "data": None},
                        {"status": "success", "data": "bad"}):
            with self.subTest(payload=payload):
                with mock.patch.object(upstox.urllib.request, "urlopen",
                                       return_value=FakeResponse(payload)):
                    with self.assertRaises(upstox.UpstoxDataError):
                        upstox._request_json("/test", token="x")
        for bad in (True, 0, -1, float("nan"), float("inf"), "20", 10 ** 10000):
            with self.subTest(timeout=bad):
                with self.assertRaises(upstox.UpstoxDataError):
                    upstox._request_json("/test", token="x", timeout=bad)


if __name__ == "__main__":
    unittest.main()

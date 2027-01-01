import datetime
import importlib.util
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "fetch_market_calendar", ROOT / "trader-india" / "fetch_market_calendar.py"
)
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


class FetchMarketCalendarTests(unittest.TestCase):
    def test_builds_exchange_specific_holidays_and_special_sessions(self):
        rows = [
            {"date": "2026-12-25", "description": "Christmas",
             "holiday_type": "TRADING_HOLIDAY",
             "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []},
            {"date": "2026-11-08", "description": "Muhurat",
             "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
             "open_exchanges": [{"exchange": "NSE"}]},
        ]
        timing_calls = []
        def timings(day):
            timing_calls.append(day)
            start = datetime.datetime(2026, 11, 8, 14, 20,
                                      tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
            end = datetime.datetime(2026, 11, 8, 15, 30,
                                    tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
            return [{"exchange": "NSE", "start_time": int(start.timestamp() * 1000),
                     "end_time": int(end.timestamp() * 1000)}]
        result = exporter.build_calendar(rows, timing_fetcher=timings, year=2026)
        self.assertEqual(result["provider_scope"],
                         "CURRENT_YEAR_ONLY_PER_UPSTOX_API_DOCUMENTATION")
        self.assertFalse(result["source_authority_verified"])
        self.assertFalse(result["calendar_completeness_verified"])
        self.assertIn("2026-12-25", result["exchanges"]["NSE"]["closed_dates"])
        self.assertIn("2026-12-25", result["exchanges"]["BSE"]["closed_dates"])
        special = result["exchanges"]["NSE"]["special_sessions"][0]
        self.assertEqual(special["date"], "2026-11-08")
        self.assertEqual(special["start_time"], "14:20")
        self.assertEqual(special["end_time"], "15:30")
        bse_special = result["exchanges"]["BSE"]["special_sessions"][0]
        self.assertEqual(bse_special["date"], "2026-11-08")
        self.assertIsNone(bse_special["start_time"])
        self.assertIn("timing unverified", bse_special["description"])
        self.assertEqual(timing_calls, ["2026-11-08"])

    def test_unresolved_special_timing_is_excluded_for_nonclosed_exchanges(self):
        rows = [{"date": "2026-11-08", "description": "Special session",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        result = exporter.build_calendar(rows, timing_fetcher=lambda day: [], year=2026)
        for exchange in ("NSE", "BSE"):
            with self.subTest(exchange=exchange):
                special = result["exchanges"][exchange]["special_sessions"]
                self.assertEqual(len(special), 1)
                self.assertEqual(special[0]["date"], "2026-11-08")
                self.assertIsNone(special[0]["start_time"])
                self.assertIsNone(special[0]["end_time"])
                self.assertIn("timing unverified", special[0]["description"])

    def test_marks_partial_special_session_timing_unverified(self):
        start = datetime.datetime(2026, 11, 8, 14, 20,
                                  tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        rows = [{"date": "2026-11-08", "description": "Partial timing",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        partial_results = [
            [{"exchange": "NSE", "start_time": int(start.timestamp() * 1000)}],
            [{"exchange": "NSE", "end_time": int(start.timestamp() * 1000)}],
        ]
        for timing_rows in partial_results:
            with self.subTest(timing_rows=timing_rows):
                result = exporter.build_calendar(
                    rows, timing_fetcher=lambda day: timing_rows, year=2026
                )
                special = result["exchanges"]["NSE"]["special_sessions"][0]
                self.assertIn("timing unverified", special["description"])
                self.assertIn("incomplete", special["description"])
                self.assertIsNone(special["start_time"])
                self.assertIsNone(special["end_time"])
                validated = exporter.importlib.util.spec_from_file_location(
                    "market_calendar_validation",
                    ROOT / "trader-india" / "market_calendar.py"
                )
                market_calendar = exporter.importlib.util.module_from_spec(validated)
                validated.loader.exec_module(market_calendar)
                self.assertIn(
                    "2026-11-08",
                    market_calendar.validate_calendar(result)["exchanges"]["NSE"]["special_sessions"]
                )

    def test_does_not_mark_closed_exchange_as_special(self):
        rows = [{"date": "2026-12-25", "description": "Closed",
                 "holiday_type": "SPECIAL_TIMING",
                 "closed_exchanges": ["NSE"], "open_exchanges": []}]
        result = exporter.build_calendar(rows, year=2026)
        self.assertEqual(result["exchanges"]["NSE"]["closed_dates"], ["2026-12-25"])
        self.assertEqual(result["exchanges"]["NSE"]["special_sessions"], [])

    def test_uses_open_exchange_timing_when_included_in_holiday_response(self):
        start = datetime.datetime(2026, 11, 8, 14, 20,
                                  tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        end = datetime.datetime(2026, 11, 8, 15, 30,
                                tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        rows = [{"date": "2026-11-08", "description": "Special",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": [{"exchange": "NSE",
                                     "start_time": int(start.timestamp() * 1000),
                                     "end_time": int(end.timestamp() * 1000)}]}]
        result = exporter.build_calendar(rows, year=2026)
        special = result["exchanges"]["NSE"]["special_sessions"][0]
        self.assertEqual((special["start_time"], special["end_time"]), ("14:20", "15:30"))

    def test_rejects_duplicate_exchange_timing_rows(self):
        rows = [{"date": "2026-11-08", "description": "Special",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        timings = [
            {"exchange": "NSE", "start_time": 1794127800000,
             "end_time": 1794133200000},
            {"exchange": "NSE", "start_time": 1794128400000,
             "end_time": 1794133800000},
        ]
        with self.assertRaisesRegex(
                exporter.upstox.UpstoxDataError, "duplicate exchange"):
            exporter.build_calendar(
                rows, timing_fetcher=lambda day: timings, year=2026
            )

    def test_rejects_malformed_market_timing_exchange_rows(self):
        rows = [{"date": "2026-11-08", "description": "Special",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        invalid_timings = [
            ["not-an-object"],
            [{"exchange": "NASDAQ", "start_time": 1794127800000,
              "end_time": 1794133200000}],
            [{"start_time": 1794127800000, "end_time": 1794133200000}],
        ]
        for timings in invalid_timings:
            with self.subTest(timings=timings):
                with self.assertRaisesRegex(
                        exporter.upstox.UpstoxDataError, "malformed exchange row"):
                    exporter.build_calendar(
                        rows, timing_fetcher=lambda day: timings, year=2026
                    )

    def test_rejects_non_integer_market_timing_timestamps(self):
        rows = [{"date": "2026-11-08", "description": "Special",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        invalid_values = (True, False, "1794127800000", 1794127800000.5)
        for value in invalid_values:
            with self.subTest(value=value):
                timings = [{"exchange": "NSE", "start_time": value,
                            "end_time": 1794133200000}]
                with self.assertRaisesRegex(
                        exporter.upstox.UpstoxDataError, "integer milliseconds"):
                    exporter.build_calendar(
                        rows, timing_fetcher=lambda day: timings, year=2026
                    )

    def test_rejects_non_chronological_market_timing(self):
        rows = [{"date": "2026-11-08", "description": "Special",
                 "holiday_type": "SPECIAL_TIMING", "closed_exchanges": [],
                 "open_exchanges": []}]
        timings = [{"exchange": "NSE", "start_time": 1794133200000,
                    "end_time": 1794127800000}]
        with self.assertRaisesRegex(
                exporter.upstox.UpstoxDataError, "start must be earlier"):
            exporter.build_calendar(
                rows, timing_fetcher=lambda day: timings, year=2026
            )

    def test_rejects_malformed_holiday_rows(self):
        invalid_dates = ("not-a-date", "20261225", 20261225, None,
                         datetime.date(2026, 12, 25))
        for value in invalid_dates:
            with self.subTest(value=value):
                with self.assertRaisesRegex(exporter.upstox.UpstoxDataError, "canonical YYYY-MM-DD"):
                    exporter.build_calendar([{"date": value}], year=2026)

    def test_rejects_duplicate_holiday_dates(self):
        rows = [
            {"date": "2026-12-25", "description": "Christmas",
             "holiday_type": "TRADING_HOLIDAY",
             "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []},
            {"date": "2026-12-25", "description": "Duplicate record",
             "holiday_type": "TRADING_HOLIDAY",
             "closed_exchanges": ["NSE", "BSE"], "open_exchanges": []},
        ]
        with self.assertRaisesRegex(
                exporter.upstox.UpstoxDataError, "duplicate date"):
            exporter.build_calendar(rows, year=2026)

    def test_rejects_invalid_calendar_year_values(self):
        for year in (True, False, "2026", 1999, 2201):
            with self.subTest(year=year):
                with self.assertRaises(exporter.upstox.UpstoxDataError):
                    exporter.build_calendar([], year=year)

    def test_rejects_unsupported_or_duplicate_closed_exchanges(self):
        invalid = [
            {"date": "2026-12-25", "closed_exchanges": ["NSE", "NSE"]},
            {"date": "2026-12-25", "closed_exchanges": ["NASDAQ"]},
        ]
        for row in invalid:
            with self.subTest(row=row):
                with self.assertRaises(exporter.upstox.UpstoxDataError):
                    exporter.build_calendar([row], year=2026)

    def test_rejects_falsey_non_list_exchange_collections(self):
        for field in ("closed_exchanges", "open_exchanges"):
            for invalid_value in (None, "", 0, False):
                with self.subTest(field=field, value=invalid_value):
                    row = {"date": "2026-12-25", field: invalid_value}
                    with self.assertRaisesRegex(
                            exporter.upstox.UpstoxDataError, "exchange lists are malformed"):
                        exporter.build_calendar([row], year=2026)

    def test_rejects_malformed_or_duplicate_open_exchange_rows(self):
        invalid = [
            {"date": "2026-11-08", "open_exchanges": ["NSE"]},
            {"date": "2026-11-08", "open_exchanges": [{"exchange": "NSE"},
                                                        {"exchange": "NSE"}]},
            {"date": "2026-11-08", "open_exchanges": [{"exchange": "NASDAQ"}]},
        ]
        for row in invalid:
            with self.subTest(row=row):
                with self.assertRaises(exporter.upstox.UpstoxDataError):
                    exporter.build_calendar([row], year=2026)

    def test_rejects_exchange_marked_both_closed_and_open(self):
        row = {"date": "2026-11-08", "closed_exchanges": ["NSE"],
               "open_exchanges": [{"exchange": "NSE"}]}
        with self.assertRaisesRegex(exporter.upstox.UpstoxDataError, "both closed and open"):
            exporter.build_calendar([row], year=2026)

    def test_cli_refuses_to_overwrite_existing_calendar(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "calendar.json"
            original = "keep the previous calendar\\n"
            output.write_text(original, encoding="utf-8")
            with mock.patch.object(exporter.upstox, "fetch_market_holidays", return_value=[]):
                with mock.patch.object(exporter.upstox, "fetch_market_timings", return_value=[]):
                    self.assertEqual(exporter.main(["--out", str(output)]), 1)
            self.assertEqual(output.read_text(encoding="utf-8"), original)

    def test_default_year_uses_india_local_date_not_host_timezone(self):
        class Clock:
            @staticmethod
            def now(tz):
                return datetime.datetime(2027, 1, 1, 0, 30, tzinfo=tz)

        class DateTimeModule:
            date = datetime.date
            datetime = Clock

        rows = [{"date": "2027-01-01", "description": "New Year",
                 "holiday_type": "TRADING_HOLIDAY",
                 "closed_exchanges": ["NSE"], "open_exchanges": []}]
        with mock.patch.object(exporter, "datetime", DateTimeModule):
            result = exporter.build_calendar(rows)
        self.assertEqual(result["year"], 2027)
        self.assertEqual(result["exchanges"]["NSE"]["closed_dates"], ["2027-01-01"])


if __name__ == "__main__":
    unittest.main()

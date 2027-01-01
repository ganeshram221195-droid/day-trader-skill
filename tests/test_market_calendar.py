import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "market_calendar", ROOT / "trader-india" / "market_calendar.py"
)
calendar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calendar)


class MarketCalendarTests(unittest.TestCase):
    def document(self):
        return {
            "schema_version": 1, "year": 2026,
            "exchanges": {
                "NSE": {"closed_dates": ["2026-12-25"],
                        "special_sessions": [{"date": "2026-11-08",
                                              "description": "Muhurat",
                                              "start_time": "14:20",
                                              "end_time": "15:30"}]},
                "BSE": {"closed_dates": ["2026-12-25"], "special_sessions": []},
            },
        }

    def test_rejects_boolean_schema_version_and_year(self):
        document = self.document()
        document["schema_version"] = True
        with self.assertRaisesRegex(calendar.MarketCalendarError, "schema"):
            calendar.validate_calendar(document)
        document = self.document()
        document["year"] = True
        with self.assertRaisesRegex(calendar.MarketCalendarError, "four-digit year"):
            calendar.validate_calendar(document)

    def test_validates_exchange_dates_and_classifies_holiday(self):
        loaded = calendar.validate_calendar(self.document())
        self.assertEqual(calendar.exclusion_reason(
            loaded, "NSE", datetime.date(2026, 12, 25)), "MARKET_HOLIDAY")

    def test_special_session_is_excluded(self):
        loaded = calendar.validate_calendar(self.document())
        self.assertEqual(calendar.exclusion_reason(
            loaded, "NSE", "2026-11-08"), "SPECIAL_SESSION_EXCLUDED")

    def test_weekends_are_excluded_without_calendar(self):
        self.assertEqual(calendar.exclusion_reason(
            None, "NSE", datetime.date(2026, 12, 27)), "NON_TRADING_WEEKEND")

    def test_weekday_is_not_assumed_holiday_without_calendar(self):
        self.assertIsNone(calendar.exclusion_reason(
            None, "NSE", datetime.date(2026, 12, 28)))

    def test_rejects_missing_exchange_calendar(self):
        document = self.document()
        del document["exchanges"]["BSE"]
        with self.assertRaisesRegex(calendar.MarketCalendarError, "missing BSE"):
            calendar.validate_calendar(document)

    def test_rejects_omitted_closed_or_special_session_collections(self):
        for field in ("closed_dates", "special_sessions"):
            with self.subTest(field=field):
                document = self.document()
                del document["exchanges"]["NSE"][field]
                with self.assertRaisesRegex(
                        calendar.MarketCalendarError, "explicitly provide"):
                    calendar.validate_calendar(document)

    def test_rejects_date_outside_calendar_year(self):
        document = self.document()
        document["exchanges"]["NSE"]["closed_dates"].append("2027-01-01")
        with self.assertRaisesRegex(calendar.MarketCalendarError, "calendar year"):
            calendar.validate_calendar(document)

    def test_rejects_duplicate_and_conflicting_dates(self):
        document = self.document()
        document["exchanges"]["NSE"]["special_sessions"].append(
            {"date": "2026-12-25", "start_time": "09:15", "end_time": "15:30"})
        with self.assertRaisesRegex(calendar.MarketCalendarError, "both closed"):
            calendar.validate_calendar(document)

    def test_rejects_non_string_calendar_dates_and_times(self):
        document = self.document()
        document["exchanges"]["NSE"]["closed_dates"] = [20261225]
        with self.assertRaisesRegex(calendar.MarketCalendarError, "YYYY-MM-DD string"):
            calendar.validate_calendar(document)

        document = self.document()
        document["exchanges"]["NSE"]["special_sessions"][0]["start_time"] = 1420
        with self.assertRaisesRegex(calendar.MarketCalendarError, "start_time must be a time string"):
            calendar.validate_calendar(document)

    def test_rejects_invalid_special_timing(self):
        document = self.document()
        document["exchanges"]["NSE"]["special_sessions"][0]["end_time"] = "13:00"
        with self.assertRaisesRegex(calendar.MarketCalendarError, "must follow"):
            calendar.validate_calendar(document)

    def test_rejects_timezone_offsets_in_special_session_times(self):
        for field in ("start_time", "end_time"):
            with self.subTest(field=field):
                document = self.document()
                document["exchanges"]["NSE"]["special_sessions"][0][field] = "09:15+05:30"
                with self.assertRaisesRegex(
                        calendar.MarketCalendarError, "without a timezone"):
                    calendar.validate_calendar(document)

    def test_rejects_incomplete_special_session_time_range(self):
        for field in ("start_time", "end_time"):
            with self.subTest(missing=field):
                document = self.document()
                del document["exchanges"]["NSE"]["special_sessions"][0][field]
                with self.assertRaisesRegex(
                        calendar.MarketCalendarError, "must be provided together"):
                    calendar.validate_calendar(document)

    def test_calendar_does_not_silently_cover_another_year(self):
        loaded = calendar.validate_calendar(self.document())
        with self.assertRaisesRegex(calendar.MarketCalendarError, "does not cover"):
            calendar.exclusion_reason(loaded, "NSE", "2027-01-04")


if __name__ == "__main__":
    unittest.main()

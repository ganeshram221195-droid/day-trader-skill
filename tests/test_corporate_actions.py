import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "corporate_actions", ROOT / "trader-india" / "corporate_actions.py"
)
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)


def action(**updates):
    value = {
        "event_id": "NSE:AAA:BONUS:2026-06-01",
        "exchange": "NSE", "symbol": "AAA", "isin": "INE000A01011", "action_type": "BONUS",
        "ex_date": "2026-06-01", "price_factor": 0.5,
        "verified": True, "source_url": "https://www.nseindia.com/corporates/corporateActions",
        "source_document_file": "official-notice.pdf",
        "source_document_sha256": "a" * 64,
    }
    value.update(updates)
    return value


def candle(day, symbol="AAA"):
    return {
        "timestamp": day + "T09:15:00+05:30", "exchange": "NSE",
        "symbol": symbol, "isin": "INE000A01011", "open": 100.0, "high": 110.0, "low": 90.0,
        "close": 105.0, "volume": 1000,
    }


class CorporateActionTests(unittest.TestCase):
    def test_rejects_boolean_or_non_integer_schema_version(self):
        for version in (True, False, 1.0, "1"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ca.CorporateActionError, "schema_version=1"):
                    ca.validate_actions({"schema_version": version, "events": []})

    def test_bonus_adjusts_only_pre_ex_date_ohlcv(self):
        bars = [candle("2026-05-29"), candle("2026-06-01")]
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            bars, {"schema_version": 1, "events": [action()]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["open"], 50.0)
        self.assertEqual(adjusted[0]["high"], 55.0)
        self.assertEqual(adjusted[0]["low"], 45.0)
        self.assertEqual(adjusted[0]["close"], 52.5)
        self.assertEqual(adjusted[0]["volume"], 2000)
        self.assertEqual(adjusted[1]["open"], 100.0)
        self.assertEqual(adjusted[1]["volume"], 1000)
        self.assertEqual(metadata["status"], "SPLIT_BONUS_ADJUSTED")
        self.assertEqual(metadata["adjusted_candle_count"], 1)
        self.assertEqual(metadata["dividend_adjustments"], "NOT_APPLIED")

    def test_metadata_reports_only_events_applied_to_matching_candles(self):
        bars = [candle("2026-05-29"), candle("2026-06-01")]
        unmatched = action(event_id="UNMATCHED", isin="INE999Z01011")
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            bars, {"schema_version": 1, "events": [action(), unmatched]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(metadata["event_count"], 2)
        self.assertEqual(metadata["adjusted_candle_count"], 1)
        self.assertEqual(metadata["adjusted_event_ids"], ["NSE:AAA:BONUS:2026-06-01"])
        self.assertEqual(adjusted[1]["open"], 100.0)

    def test_metadata_does_not_count_preexisting_unrelated_adjustment_ids(self):
        bar = candle("2026-05-29")
        bar["corporate_action_adjustments"] = ["PRIOR-EVENT"]
        _, metadata = ca.apply_split_bonus_adjustments(
            [bar], {"schema_version": 1, "events": []}, "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(metadata["event_count"], 0)
        self.assertEqual(metadata["adjusted_candle_count"], 0)
        self.assertEqual(metadata["adjusted_event_ids"], [])
        self.assertEqual(metadata["status"], "NO_APPLICABLE_SPLIT_BONUS_EVENTS")

    def test_adjusted_volume_remains_integer_and_rounds_to_nearest_share(self):
        bar = candle("2026-05-29")
        bar["volume"] = 1000
        # 1000 / 0.6 = 1666.66...; the backtester requires whole-share volume.
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            [bar], {"schema_version": 1, "events": [action(price_factor=0.6)]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["volume"], 1667)
        self.assertIs(type(adjusted[0]["volume"]), int)
        self.assertEqual(bar["volume"], 1000)  # Input is not mutated.
        self.assertEqual(metadata["adjusted_candle_count"], 1)

    def test_empty_event_document_is_not_reported_as_adjusted(self):
        _, metadata = ca.apply_split_bonus_adjustments(
            [candle("2026-05-29")], {"schema_version": 1, "events": []},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(metadata["status"], "NO_APPLICABLE_SPLIT_BONUS_EVENTS")
        self.assertEqual(metadata["adjusted_candle_count"], 0)

    def test_adjustment_refuses_unknown_or_already_adjusted_provider_data(self):
        for status in ("UNKNOWN", "SPLIT_BONUS_ADJUSTED"):
            with self.subTest(status=status):
                with self.assertRaisesRegex(ca.CorporateActionError, "UNADJUSTED_VERIFIED"):
                    ca.apply_split_bonus_adjustments(
                        [candle("2026-05-29")],
                        {"schema_version": 1, "events": [action()]}, status
                    )

    def test_unverified_or_unsupported_event_is_rejected(self):
        for event in (action(verified=False), action(action_type="DIVIDEND"),
                      action(price_factor=1.0), action(source_url=""), action(source_document_file=""),
                      action(source_document_sha256="not-a-hash")):
            with self.subTest(event=event):
                with self.assertRaises(ca.CorporateActionError):
                    ca.validate_actions({"schema_version": 1, "events": [event]})


    def test_rejects_missing_or_malformed_source_document_provenance(self):
        invalid = (
            action(source_url="http://example.com/notice"),
            action(source_url="https://example.com/notice\\\\evil"),
            action(source_document_file="../notice.pdf"),
            action(source_document_sha256="f" * 63),
            action(source_document_sha256="g" * 64),
            action(verified=False),
        )
        for event in invalid:
            with self.subTest(event=event):
                with self.assertRaisesRegex(ca.CorporateActionError, "source_url"):
                    ca.validate_actions({"schema_version": 1, "events": [event]})

    def test_rejects_malformed_corporate_action_source_urls(self):
        invalid_urls = (
            "http://example.com/notice",
            "https:///missing-host",
            "https://",
            "https://exa mple.com/notice",
            "https://example.com/white space",
            "https://example.com\\nnotice",
            "https://user:password@example.com/notice",
            "https://example.com:invalid/notice",
            "https://example.com/notice\\\\evil",
        )
        for source_url in invalid_urls:
            with self.subTest(source_url=source_url):
                with self.assertRaisesRegex(ca.CorporateActionError, "source_url"):
                    ca.validate_actions({
                        "schema_version": 1, "events": [action(source_url=source_url)]
                    })

    def test_rejects_non_string_candle_identity_fields(self):
        for field in ("exchange", "symbol", "isin"):
            with self.subTest(field=field):
                bar = candle("2026-05-29")
                bar[field] = 123
                message = "needs an ISIN" if field == "isin" else "string exchange"
                with self.assertRaisesRegex(ca.CorporateActionError, message):
                    ca.apply_split_bonus_adjustments(
                        [bar], {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_rejects_unsupported_or_empty_candle_identity(self):
        for field, value, message in (
            ("exchange", "OTHER", "supported NSE/BSE"),
            ("symbol", " ", "supported NSE/BSE"),
            ("isin", "", "needs an ISIN"),
        ):
            with self.subTest(field=field, value=value):
                bar = candle("2026-05-29")
                bar[field] = value
                with self.assertRaisesRegex(ca.CorporateActionError, message):
                    ca.apply_split_bonus_adjustments(
                        [bar], {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_rejects_non_array_or_empty_candle_collection(self):
        for bars in (None, {}, "not-candles", []):
            with self.subTest(bars=bars):
                with self.assertRaisesRegex(ca.CorporateActionError, "non-empty array"):
                    ca.apply_split_bonus_adjustments(
                        bars, {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_rejects_non_object_candle(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "candle must be an object"):
            ca.apply_split_bonus_adjustments(
                ["not-a-candle"], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_non_string_event_identity_fields(self):
        for field in ("event_id", "exchange", "symbol", "isin", "action_type"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ca.CorporateActionError, "must be a string"):
                    ca.validate_actions({
                        "schema_version": 1,
                        "events": [action(**{field: 123})],
                    })

    def test_rejects_non_string_event_source(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "identify its source"):
            ca.validate_actions({
                "schema_version": 1, "events": [action(source=123)]
            })

    def test_rejects_string_or_boolean_price_factor(self):
        for factor in ("0.5", True, False):
            with self.subTest(factor=factor):
                with self.assertRaisesRegex(ca.CorporateActionError, "JSON number"):
                    ca.validate_actions({
                        "schema_version": 1, "events": [action(price_factor=factor)]
                    })

    def test_rejects_integer_price_factor_too_large_for_float(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "finite JSON number"):
            ca.validate_actions({
                "schema_version": 1, "events": [action(price_factor=10 ** 10000)]
            })

    def test_duplicate_event_ids_are_rejected(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "Duplicate"):
            ca.validate_actions({"schema_version": 1, "events": [action(), action()]})

    def test_rejects_noncanonical_existing_adjustment_ids(self):
        for marker in (" " + action()["event_id"], action()["event_id"] + " "):
            with self.subTest(marker=marker):
                bar = candle("2026-05-29")
                bar["corporate_action_adjustments"] = [marker]
                with self.assertRaisesRegex(
                        ca.CorporateActionError, "canonical non-empty event IDs"):
                    ca.apply_split_bonus_adjustments(
                        [bar], {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_reapplication_to_same_candle_is_rejected(self):
        bar = candle("2026-05-29")
        bar["corporate_action_adjustments"] = ["NSE:AAA:BONUS:2026-06-01"]
        with self.assertRaisesRegex(ca.CorporateActionError, "already applied"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_action_does_not_cross_reused_symbol_with_different_isin(self):
        bar = candle("2026-05-29")
        bar["isin"] = "INE999Z01011"
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            [bar], {"schema_version": 1, "events": [action()]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["open"], 100.0)
        self.assertEqual(metadata["adjusted_candle_count"], 0)

    def test_event_and_candle_require_isin_identity(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "symbol and ISIN"):
            ca.validate_actions({"schema_version": 1, "events": [action(isin="")]})
        bar = candle("2026-05-29")
        del bar["isin"]
        with self.assertRaisesRegex(ca.CorporateActionError, "needs an ISIN"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_action_matches_same_isin_across_verified_ticker_rename(self):
        bar = candle("2026-05-29", symbol="OLD")
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            [bar], {"schema_version": 1, "events": [action(symbol="NEW")]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["open"], 50.0)
        self.assertEqual(adjusted[0]["corporate_action_adjustments"],
                         ["NSE:AAA:BONUS:2026-06-01"])
        self.assertEqual(metadata["adjusted_candle_count"], 1)

    def test_ex_date_is_interpreted_in_ist(self):
        # 2026-05-31 20:00 UTC is already 2026-06-01 in India.
        bar = candle("2026-05-31")
        bar["timestamp"] = "2026-05-31T20:00:00+00:00"
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            [bar], {"schema_version": 1, "events": [action()]},
            "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["open"], 100.0)
        self.assertEqual(metadata["adjusted_candle_count"], 0)

    def test_naive_candle_timestamp_is_rejected(self):
        bar = candle("2026-05-29")
        bar["timestamp"] = "2026-05-29T09:15:00"
        with self.assertRaisesRegex(ca.CorporateActionError, "timezone-aware"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_non_string_candle_timestamp_is_rejected(self):
        for value in (20260529091500, None):
            with self.subTest(value=value):
                bar = candle("2026-05-29")
                bar["timestamp"] = value
                with self.assertRaisesRegex(ca.CorporateActionError, "timezone-aware"):
                    ca.apply_split_bonus_adjustments(
                        [bar], {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_rejects_volume_integer_too_large_for_float_adjustment(self):
        bar = candle("2026-05-29")
        bar["volume"] = 10 ** 10000
        with self.assertRaisesRegex(ca.CorporateActionError, "invalid adjusted volume"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_action_does_not_cross_exchange_even_when_isin_matches(self):
        bar = candle("2026-05-29")
        bar["exchange"] = "BSE"
        adjusted, metadata = ca.apply_split_bonus_adjustments(
            [bar],
            {"schema_version": 1, "events": [action()]}, "UNADJUSTED_VERIFIED"
        )
        self.assertEqual(adjusted[0]["open"], 100.0)
        self.assertEqual(metadata["adjusted_candle_count"], 0)

    def test_rejects_boolean_ohlc_before_adjustment(self):
        bar = candle("2026-05-29")
        bar["open"] = True
        with self.assertRaisesRegex(ca.CorporateActionError, "OHLC values"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_invalid_ohlc_relationship_before_adjustment(self):
        bar = candle("2026-05-29")
        bar["high"] = 80.0
        with self.assertRaisesRegex(ca.CorporateActionError, "OHLC relationships"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_fractional_volume_without_rounding(self):
        bar = candle("2026-05-29")
        bar["volume"] = 1000.5
        with self.assertRaisesRegex(ca.CorporateActionError, "non-negative integer"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_boolean_volume(self):
        bar = candle("2026-05-29")
        bar["volume"] = True
        with self.assertRaisesRegex(ca.CorporateActionError, "non-negative integer"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_duplicate_action_identity_is_rejected_even_with_different_event_ids(self):
        duplicate = action(event_id="SECOND-SOURCE-ROW")
        with self.assertRaisesRegex(ca.CorporateActionError, "Duplicate corporate action"):
            ca.validate_actions({"schema_version": 1, "events": [action(), duplicate]})

    def test_noncanonical_ex_date_is_rejected(self):
        with self.assertRaisesRegex(ca.CorporateActionError, "valid ex_date"):
            ca.validate_actions({"schema_version": 1, "events": [action(ex_date="20260601")]})

    def test_non_string_ex_date_is_rejected(self):
        for value in (20260601, None, datetime.date(2026, 6, 1)):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ca.CorporateActionError, "valid ex_date"):
                    ca.validate_actions({"schema_version": 1, "events": [action(ex_date=value)]})

    def test_rejects_ohlc_integer_too_large_for_finite_float_check(self):
        bar = candle("2026-05-29")
        bar["open"] = 10 ** 10000
        with self.assertRaisesRegex(ca.CorporateActionError, "OHLC values"):
            ca.apply_split_bonus_adjustments(
                [bar], {"schema_version": 1, "events": [action()]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_malformed_existing_adjustment_metadata(self):
        for existing in ("NSE:AAA:BONUS:2026-06-01", [""],
                         ["EVENT-1", "EVENT-1"], ["EVENT-1", 7], None):
            with self.subTest(existing=existing):
                bar = candle("2026-05-29")
                bar["corporate_action_adjustments"] = existing
                with self.assertRaisesRegex(ca.CorporateActionError,
                                            "unique array of non-empty event IDs"):
                    ca.apply_split_bonus_adjustments(
                        [bar], {"schema_version": 1, "events": [action()]},
                        "UNADJUSTED_VERIFIED"
                    )

    def test_rejects_factor_that_overflows_adjusted_ohlc(self):
        extreme = action(action_type="SPLIT", price_factor=1e308)
        with self.assertRaisesRegex(ca.CorporateActionError, "adjusted OHLC"):
            ca.apply_split_bonus_adjustments(
                [candle("2026-05-29")],
                {"schema_version": 1, "events": [extreme]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_factor_that_overflows_adjusted_volume(self):
        extreme = action(price_factor=1e-308)
        with self.assertRaisesRegex(ca.CorporateActionError, "adjusted volume"):
            ca.apply_split_bonus_adjustments(
                [candle("2026-05-29")],
                {"schema_version": 1, "events": [extreme]},
                "UNADJUSTED_VERIFIED"
            )

    def test_rejects_factor_that_rounds_adjusted_ohlc_to_zero(self):
        tiny = action(price_factor=1e-13)
        with self.assertRaisesRegex(ca.CorporateActionError, "rounding produces"):
            ca.apply_split_bonus_adjustments(
                [candle("2026-05-29")],
                {"schema_version": 1, "events": [tiny]},
                "UNADJUSTED_VERIFIED"
            )


if __name__ == "__main__":
    unittest.main()

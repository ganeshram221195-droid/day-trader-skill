"""Verified split/bonus back-adjustment for private historical OHLCV research.

Adjustment factors use post-action price / pre-action price (normally < 1).
Only candles strictly before an event's ex-date are adjusted.
"""
import copy
import datetime
import math
import re
from urllib.parse import urlsplit


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class CorporateActionError(ValueError):
    pass


def _is_finite_number(value):
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def validate_actions(document):
    if (not isinstance(document, dict) or isinstance(document.get("schema_version"), bool)
            or not isinstance(document.get("schema_version"), int)
            or document.get("schema_version") != 1):
        raise CorporateActionError("Corporate-actions document must use schema_version=1")
    events = document.get("events")
    if not isinstance(events, list):
        raise CorporateActionError("Corporate-actions events must be an array")
    seen = set()
    seen_actions = set()
    normalized = []
    for event in events:
        if not isinstance(event, dict):
            raise CorporateActionError("Every corporate action must be an object")
        identity_fields = ("event_id", "exchange", "symbol", "isin", "action_type")
        if any(not isinstance(event.get(field), str) for field in identity_fields):
            raise CorporateActionError(
                "Every event identity field (event_id, exchange, symbol, ISIN and action_type) must be a string"
            )
        event_id = event["event_id"].strip()
        exchange = event["exchange"].strip().upper()
        symbol = event["symbol"].strip().upper()
        isin = event["isin"].strip().upper()
        action_type = event["action_type"].strip().upper()
        try:
            ex_date_value = event.get("ex_date")
            if not isinstance(ex_date_value, str):
                raise ValueError("ex_date must be a string")
            ex_date_text = ex_date_value
            ex_date = datetime.date.fromisoformat(ex_date_text)
            if ex_date.isoformat() != ex_date_text:
                raise ValueError("ex_date must use YYYY-MM-DD")
        except (TypeError, ValueError):
            raise CorporateActionError("Every event needs a valid ex_date and numeric price_factor")
        raw_factor = event.get("price_factor")
        if isinstance(raw_factor, bool) or not isinstance(raw_factor, (int, float)):
            raise CorporateActionError("price_factor must be a JSON number, not a string or boolean")
        try:
            factor = float(raw_factor)
        except (OverflowError, ValueError):
            raise CorporateActionError("price_factor must be a finite JSON number")
        if not event_id or exchange not in ("NSE", "BSE") or not symbol or not isin:
            raise CorporateActionError("Every event needs event_id, NSE/BSE exchange, symbol and ISIN")
        if action_type not in ("SPLIT", "BONUS"):
            raise CorporateActionError("Only SPLIT and BONUS events are supported for OHLC adjustment")
        if not math.isfinite(factor) or factor <= 0 or factor == 1:
            raise CorporateActionError("price_factor must be positive, finite and different from 1")
        if action_type == "BONUS" and factor >= 1:
            raise CorporateActionError("BONUS price_factor must be below 1")
        if "source" in event and not isinstance(event.get("source"), str):
            raise CorporateActionError("Every event must identify its source with a string")
        source_url = event.get("source_url")
        source_file = event.get("source_document_file")
        source_hash = event.get("source_document_sha256")
        valid_source_url = False
        if isinstance(source_url, str) and source_url and not any(
                char.isspace() or ord(char) < 32 or ord(char) == 127 or char == "\\"
                for char in source_url):
            try:
                parsed_source_url = urlsplit(source_url)
                parsed_source_url.port  # Reject malformed and out-of-range ports.
                valid_source_url = (
                    parsed_source_url.scheme.lower() == "https"
                    and bool(parsed_source_url.hostname)
                    and parsed_source_url.username is None
                    and parsed_source_url.password is None
                )
            except ValueError:
                valid_source_url = False
        if (event.get("verified") is not True
                or not valid_source_url
                or not isinstance(source_file, str)
                or not source_file.strip()
                or source_file.strip() in (".", "..")
                or "/" in source_file or "\\" in source_file
                or not isinstance(source_hash, str)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", source_hash)):
            raise CorporateActionError(
                "Every event requires verified=true, an HTTPS source_url, a source_document_file and a SHA-256 source_document_sha256"
            )
        if event_id in seen:
            raise CorporateActionError("Duplicate corporate-action event_id: %s" % event_id)
        seen.add(event_id)
        action_identity = (exchange, isin, action_type, ex_date)
        if action_identity in seen_actions:
            raise CorporateActionError(
                "Duplicate corporate action for %s:%s %s on %s"
                % (exchange, isin, action_type, ex_date.isoformat())
            )
        seen_actions.add(action_identity)
        normalized.append({
            "event_id": event_id, "exchange": exchange, "symbol": symbol, "isin": isin,
            "action_type": action_type, "ex_date": ex_date,
            "price_factor": factor, "source_url": source_url.strip(),
            "source_document_file": source_file.strip(), "source_document_sha256": source_hash.lower(),
        })
    return sorted(normalized, key=lambda item: (item["ex_date"], item["exchange"], item["symbol"], item["event_id"]))


def apply_split_bonus_adjustments(bars, document, source_price_adjustment_status):
    """Return adjusted copies; reject unknown/already-adjusted provider histories."""
    if source_price_adjustment_status != "UNADJUSTED_VERIFIED":
        raise CorporateActionError(
            "Split/bonus adjustment requires source_price_adjustment_status=UNADJUSTED_VERIFIED; "
            "UNKNOWN or already-adjusted provider data must not be adjusted again"
        )
    events = validate_actions(document)
    if not isinstance(bars, list) or not bars:
        raise CorporateActionError("Candles must be a non-empty array")
    output = []
    applied_event_ids = set()
    adjusted_candle_count = 0
    for raw in bars:
        if not isinstance(raw, dict):
            raise CorporateActionError("Every candle must be an object")
        item = copy.deepcopy(raw)
        try:
            timestamp_value = item["timestamp"]
            if not isinstance(timestamp_value, str):
                raise ValueError("timestamp must be a string")
            stamp = datetime.datetime.fromisoformat(timestamp_value)
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("timezone missing")
            day = stamp.astimezone(IST).date()
        except (KeyError, TypeError, ValueError):
            raise CorporateActionError("Every candle needs a valid timezone-aware ISO timestamp")
        try:
            prices = [item[field] for field in ("open", "high", "low", "close")]
        except (KeyError, TypeError):
            raise CorporateActionError("Every candle needs numeric OHLC values")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not _is_finite_number(value) or value <= 0 for value in prices):
            raise CorporateActionError("Candle OHLC values must be positive finite numbers")
        open_price, high_price, low_price, close_price = prices
        if high_price < max(open_price, low_price, close_price) or low_price > min(open_price, high_price, close_price):
            raise CorporateActionError("Candle has invalid OHLC relationships")
        if "volume" in item:
            volume_value = item["volume"]
            if isinstance(volume_value, bool) or not isinstance(volume_value, int) or volume_value < 0:
                raise CorporateActionError("Candle volume must be a non-negative integer")
        if (not isinstance(item.get("exchange"), str)
                or not isinstance(item.get("symbol"), str)):
            raise CorporateActionError(
                "Every candle needs string exchange and symbol identity fields"
            )
        if not isinstance(item.get("isin"), str) or not item["isin"].strip():
            raise CorporateActionError("Every candle needs an ISIN for corporate-action identity matching")
        exchange = item["exchange"].strip().upper()
        symbol = item["symbol"].strip().upper()
        isin = item["isin"].strip().upper()
        if exchange not in ("NSE", "BSE") or not symbol:
            raise CorporateActionError(
                "Every candle needs a supported NSE/BSE exchange and non-empty symbol"
            )
        existing_adjustments = item.get("corporate_action_adjustments", [])
        if (not isinstance(existing_adjustments, list)
                or any(not isinstance(value, str) or not value.strip()
                       or value != value.strip() for value in existing_adjustments)
                or len(existing_adjustments) != len(set(existing_adjustments))):
            raise CorporateActionError(
                "corporate_action_adjustments must be a unique array of non-empty event IDs with no surrounding whitespace"
            )
        applied = []
        for event in events:
            # Tickers can change while the security identity (ISIN) remains stable.
            # Keep symbol in the event for provenance, but match by exchange + ISIN.
            if (event["exchange"], event["isin"]) != (exchange, isin) or day >= event["ex_date"]:
                continue
            if event["event_id"] in item.get("corporate_action_adjustments", []):
                raise CorporateActionError("Corporate action already applied: %s" % event["event_id"])
            factor = event["price_factor"]
            adjusted_prices = {
                field: item[field] * factor
                for field in ("open", "high", "low", "close")
            }
            if any(not math.isfinite(value) or value <= 0 for value in adjusted_prices.values()):
                raise CorporateActionError(
                    "Corporate-action factor produces non-finite or non-positive adjusted OHLC values"
                )
            adjusted_volume = None
            if "volume" in item:
                try:
                    adjusted_volume_value = item["volume"] / factor
                except (OverflowError, ZeroDivisionError):
                    raise CorporateActionError(
                        "Corporate-action factor produces invalid adjusted volume"
                    )
                if not _is_finite_number(adjusted_volume_value) or adjusted_volume_value < 0:
                    raise CorporateActionError(
                        "Corporate-action factor produces invalid adjusted volume"
                    )
                adjusted_volume = int(round(adjusted_volume_value))
            rounded_prices = {
                field: round(value, 10)
                for field, value in adjusted_prices.items()
            }
            if any(not math.isfinite(value) or value <= 0 for value in rounded_prices.values()):
                raise CorporateActionError(
                    "Corporate-action rounding produces non-finite or non-positive adjusted OHLC values"
                )
            for field, value in rounded_prices.items():
                item[field] = value
            if adjusted_volume is not None:
                item["volume"] = adjusted_volume
            applied.append(event["event_id"])
        if applied:
            item["corporate_action_adjustments"] = list(item.get("corporate_action_adjustments", [])) + applied
            adjusted_candle_count += 1
            applied_event_ids.update(applied)
        output.append(item)
    return output, {
        "status": ("SPLIT_BONUS_ADJUSTED" if applied_event_ids
                   else "NO_APPLICABLE_SPLIT_BONUS_EVENTS"),
        "event_count": len(events),
        "adjusted_candle_count": adjusted_candle_count,
        "adjusted_event_ids": sorted(applied_event_ids),
        "dividend_adjustments": "NOT_APPLIED",
    }

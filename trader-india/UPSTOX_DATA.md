# Upstox read-only market data adapter

The India prototype can use Upstox's free Analytics Token for private,
read-only market-data research. The token is valid for one year and cannot
place, modify, or cancel orders. Market-data endpoints do not require a
whitelisted static IP.

## Configure the token

Set the environment variable on your local machine or in Render:

```text
UPSTOX_ANALYTICS_TOKEN=<your-private-analytics-token>
```

Do not put the token in Git, JSON config files, screenshots, logs, or chat.
If it is exposed, revoke it and generate a replacement. Only one Analytics
Token can be active per Upstox account.

## Instrument keys

Use Upstox's current JSON instrument master or Instrument Search API and store
the verified `instrument_key` in each listing record. Cash-equity keys use
`NSE_EQ|...` for NSE and `BSE_EQ|...` for BSE. Do not guess keys from symbols
or ISINs. Keep NSE and BSE listings as separate records even when they share
an ISIN.

Example registry fields:

```json
{
  "exchange": "NSE",
  "symbol": "RELIANCE",
  "isin": "INE002A01018",
  "instrument_key": "NSE_EQ|INE002A01018"
}
```

## Current adapter functions

`trader-india/upstox_data.py` provides:

- `fetch_historical_candles(...)`: V3 historical candles for a date range.
- `fetch_intraday_candles(...)`: V3 current-session candles.
- Exchange/key validation and timestamp/OHLCV validation.
- No order or account-management endpoints.

For 1-15 minute historical intervals, Upstox allows a maximum one-month
range per request. Split longer backtests into month-sized requests and obey
the published rate limits. The current implementation supports 1, 2, 3, 5,
10 and 15 minute intervals; ORB uses 5-minute bars.

## Live feed

The live Market Data Feed V3 uses WebSocket and Protobuf. It is intentionally
not included in this first adapter commit. Before using it for live signals,
we will implement and test the official V3 authorization flow, protobuf
decoder, reconnect/heartbeat handling, subscription limits, and candle
aggregation. Until then, this adapter only fetches REST candles.

## ORB scanner with manual trade plans

The Upstox scanner can attach a trade plan to each confirmed ORB signal:

```bash
python3 trader-india/scan_upstox.py \
  --registry trader/instruments.json \
  --config trader/india_config.json \
  --exchange BOTH --strategy orb --interval 5
```

Use a private copy of the example config. Before plans can be calculated,
populate all of the following from your own documented assumptions:

- `capital_inr`
- `risk_limits.max_loss_per_trade_inr`
- `trade_plan_cost_estimates.estimated_round_trip_cost_inr`
- `trade_plan_cost_estimates.slippage_per_share_inr`
- `instrument_tick_sizes`, keyed exactly as `EXCHANGE:ISIN` (for example,
  `NSE:INE002A01018`). The scanner resolves this key from the registry ISIN
  and verified instrument key; it does not fall back to ticker-based keys.
  This prevents a reused or renamed ticker from inheriting another
  instrument's tick-size assumption.

An optional `risk_limits.max_position_value_inr` caps the position value.
If any required value or a verified tick size is missing, a triggered signal
is labelled `CONFIG_REQUIRED`; the scanner will not invent defaults. The
risk and cost values are configuration assumptions, not broker-verified
quotes. Review each plan manually; actual fills and losses can differ.

The scanner enforces `paper: true` and `live_trading_enabled: false`. It only
reads market data and creates informational plans. It contains no order
placement, modification or cancellation calls.

## Initial paper risk and cost assumptions

The example configuration currently starts with these paper-only controls:
- Maximum planned loss per trade: INR 250.
- Maximum daily planned loss: INR 500.
- Maximum trade ideas per day: 2.
- Maximum position value: INR 25,000.
- Estimated round-trip cost reserve: INR 50.
- Slippage assumption: INR 0.05 per share per side.

The INR 50 cost reserve and INR 0.05/share slippage are conservative
simulation assumptions, not a live fee quote or guarantee. Upstox's published
equity intraday brokerage is up to INR 20 per executed order (or 0.1%,
whichever is lower), with additional statutory and exchange charges. Charges
vary by exchange, turnover and the applicable fee schedule. Recalculate using
the broker's current calculator once the account and product type are known.
See the official [Upstox brokerage schedule](https://upstox.com/brokerage-charges/).

## Instrument tick sizes

The Upstox BOD instrument JSON includes `instrument_key`, `trading_symbol`,
`instrument_type`, and `tick_size`. Use only cash-equity records
(`NSE_EQ` / `BSE_EQ`, equity type) and preserve the tick size from the
current instrument master in each registry row. The scanner accepts a row-level `tick_size` only when the registry also sets
`tick_size_verified: true`; otherwise that value is ignored. The current
registry builder emits native-unit fields with `tick_size_verified: false`,
so they are not consumed by the trade planner. If no independently verified
rupee-denominated row-level value exists, the scanner requires an explicit
`EXCHANGE:ISIN` value in `instrument_tick_sizes`. It never falls back to
ticker-based mappings or a universal default. Upstox refreshes its BOD
instrument files daily.
See the [official instrument documentation](https://upstox.com/developer/api-documentation/instruments/).

## Safety

This adapter is read-only and is intended for the account owner's private
analysis and backtesting. Do not redistribute Upstox market data or expose it
to other users. Live trading and broker order execution remain disabled.

## Build the Nifty 50 Upstox registry

From the repository root, run:

```bash
python3 trader-india/build_upstox_registry.py --out trader-india/instruments.nifty50.json
```

The builder downloads the current Nifty 50 constituent CSV from NSE and the
NSE BOD JSON.GZ from Upstox. You can optionally pass a dated NSE CM MII
Security File downloaded from NSE All Reports using `--nse-mii-security-gz`. It requires exactly 50 EQ constituents, matches
each symbol to an NSE_EQ / EQ instrument, checks ISINs where NSE publishes
them, and writes the instrument key and source metadata. It fails closed if
the universe is incomplete or any symbol is missing. Do not commit a daily
generated registry unless you intend to publish a dated snapshot; regenerate
it before each session.

**Tick-size caution:** Upstox documents `tick_size` as the minimum price
movement but its examples do not clearly state the unit convention. The
builder therefore stores it as `tick_size_native` and marks its unit
unverified. The optional NSE MII parser reads the named `TickSz` field (or
recognized legacy header aliases), joins records by ISIN, checks the symbol,
and stores the value as `nse_mii_tick_size_native`. It deliberately does not
convert that value to rupees or mark it verified. A dated daily CM MII
security file is available from [NSE All Reports](https://www.nseindia.com/all-reports);
NSE says the CM MII file is disseminated daily. The published master-data
specification states that CM price fields are in paise, but we have not yet
proven that this rule applies to the MII `TickSz` field. Until the field's
unit is verified against an actual downloaded file and a separate authoritative
tick-size reference, populate `instrument_tick_sizes` only with independently
verified rupee values. A missing mapping blocks a plan.

Example with a locally downloaded dated NSE file:

```bash
python3 trader-india/build_upstox_registry.py \\
  --nse-mii-security-gz /path/to/NSE_CM_security_ddmmyyyy.csv.gz \\
  --out trader-india/instruments.nifty50.json
```

The MII parser requires a header containing ISIN, symbol, and TickSz fields.
It fails closed on missing columns, invalid/non-positive tick sizes, duplicate
ISINs, missing Nifty 50 ISIN matches, or symbol mismatches. No MII value is
currently emitted as the rupee-denominated `tick_size` consumed by the trade
planner.

The Nifty 50 constituent page is maintained by NSE:
https://www.nseindia.com/static/products-services/indices-nifty50-index
Upstox instrument file documentation:
https://upstox.com/developer/api-documentation/instruments/


## Paper ledger

The manual paper ledger is stored locally at `trader-india/paper_ledger.json` (keep this file private and back it up). It records manually confirmed paper entries and exits, calculates realized P&L, and exposes a daily gate using `max_trades_per_day` and `max_daily_loss_inr`. Use `paper_ledger.py` to inspect the current daily snapshot. Only a `PLAN_READY` plan marked `MANUAL_ONLY` can be recorded; the ledger never sends broker orders. The user must enter actual simulated fills and close prices. Do not treat a scanner-generated plan as an executed trade.

## Nifty 50 registry builder

Run `python3 trader-india/build_upstox_registry.py --out trader-india/instruments.nifty50.json` to download the current official NSE constituent CSV and Upstox NSE BOD JSON.GZ, then match all 50 EQ symbols to NSE_EQ/EQ instrument records. The script fails closed if it cannot match exactly 50 listings. It stores instrument keys and native tick-size values, but deliberately does not mark the tick-size unit as verified. Until the unit is confirmed, supply rupee-denominated tick sizes separately in `instrument_tick_sizes`; no plan is generated for a missing mapping.


## Intraday data-quality audit

After collecting a dataset, run `audit_intraday_data.py` to produce a
per-symbol/per-session report of expected regular-session intervals, observed
intervals, missing timestamps, and zero-volume timestamps. Example:

```bash
python3 trader-india/audit_intraday_data.py \
  --input trader-india/history.json \
  --interval 5 \
  --calendar trader-india/market-calendar-2026.json \
  --out trader-india/history-audit.json
```

The calendar is optional; without it the audit excludes weekends only and
cannot verify exchange holidays. The collector records the requested instruments and date range so the audit
can also flag a weekday with no candles at all; otherwise, a completely absent
session would not appear in a candle-grouped report. Such a date is labelled
as a possible closed day or data gap, not a confirmed missing trading session.
Without an independently verified exchange calendar, weekday-only enumeration
can include exchange holidays. A supplied calendar is schema-validated only;
its source authority and completeness remain unverified. The audit does not
impute bars or attribute a gap to no trading, a suspension, a halt, or a
provider omission. The utility reads local JSON only and makes no broker/API
requests.

## Zero-volume candles and missing intervals

Upstox documents candle volume as the quantity traded during the interval, but
its public V3 documentation does not define whether zero-volume intraday bars
are synthetic, whether no-trade intervals are omitted, or how to interpret a
missing timestamp. The collector therefore preserves zero-volume bars and
counts them; it does not fabricate candles or convert missing timestamps into
zero-volume bars. In ORB backtests, a candidate is rejected if a zero-volume
bar affects the opening range, breakout/signal, entry, or holding-period exit.
Missing or misaligned timestamps continue to invalidate a candidate. This is
deliberately conservative until provider semantics are confirmed.

## Corporate-action adjustment (disabled by default)

The historical runner now has an opt-in split/bonus adjustment path. Keep
`corporate_actions_adjustment.enabled` set to `false` and the provider
adjustment status at `UNKNOWN` until Upstox's historical-price treatment is
verified. Enabling the path requires all three: an independently verified
`UNADJUSTED_VERIFIED` source-price status, a supplied corporate-actions JSON
file, and individually verified event records. The runner fails closed if
any prerequisite is missing or if the source may already be adjusted.

The event file uses schema version 1. Each event identifies exchange, symbol,
ISIN, action type, ex-date, a verified source, and `price_factor`, defined as
post-action price divided by pre-action price. The ISIN is mandatory. Events match candles by exchange + ISIN, not ticker,
so a verified ticker rename does not break continuity of the same security;
the event symbol remains provenance metadata. A different ISIN never matches,
even if a ticker is reused. Ex-dates are compared using the candle date in IST,
and timezone-naive candle timestamps are rejected. For a 1:1 bonus, the factor is
0.5; for a 1:2 split (one old share becomes two), it is also 0.5. The engine
adjusts only candles before the ex-date, scales OHLC by the factor, and scales
historical volume by its reciprocal. Dividends are deliberately not applied
to intraday OHLC; they require a separate total-return methodology.

Example event file:

```json
{
  "schema_version": 1,
  "events": [{
    "event_id": "NSE:RELIANCE:BONUS:2026-06-01",
    "exchange": "NSE",
    "symbol": "RELIANCE",
    "isin": "INE002A01018",
    "action_type": "BONUS",
    "ex_date": "2026-06-01",
    "price_factor": 0.5,
    "verified": true,
    "source": "Official NSE corporate-action notice"
  }]
}
```

After verifying that the provider data is unadjusted, set
`corporate_actions_adjustment.enabled` to `true`, set
`source_price_adjustment_status` to `UNADJUSTED_VERIFIED`, and pass the event
file with `--corporate-actions`. The report records adjustment status, event
IDs and the number of adjusted candles. Never infer factors from a price gap
alone. The current feature is a guarded research path, not an assertion that
Upstox data is unadjusted or that a complete corporate-action archive is
already available.

## Historical adjustment and universe caveats

The adapter does not verify whether Upstox historical OHLC prices are adjusted
for splits, bonuses, dividends or other corporate actions. The public V3
candle documentation specifies the returned OHLCV fields but does not state
the adjustment policy. Treat adjustment status as UNKNOWN. Do not interpret
a backtest spanning a corporate action as split-/bonus-adjusted evidence
unless Upstox confirms the treatment or an independently validated adjustment
process is applied.

The supplied instrument registry is a snapshot, not a point-in-time universe.
If generated from today's Nifty 50 constituents, a historical backtest using
that same list is exposed to survivorship and index-reconstitution bias. It
does not reconstruct historical index membership.

The historical collector rejects duplicate candle timestamps for the same
exchange, symbol and timezone-aware timestamp. It records the duplicate as a
failed symbol/month request; the command-line collector refuses to save a
dataset if any request or data-validation error occurred.


## Historical exchange-calendar source assessment

The Upstox holidays endpoint is documented as returning the current year's
holiday list. Its date-specific timings endpoint does not provide evidence
that a historical holiday archive is complete. Calendar exports from this
adapter are therefore explicitly tagged as current-year-only, with source
authority and completeness unverified; they must not be promoted to a
historical authoritative calendar.

NSE's official Market Timings & Holidays page provides a year selector and
lists equity holidays, while NSE circulars publish the formal annual
Capital Market holiday list and special-session notices. The 2026 page also
lists a Maharashtra municipal-election holiday on 15 January that is absent
from the original 12 December 2025 annual holiday circular. This demonstrates
why the annual circular alone is insufficient: later exchange notices and
segment-specific updates must be reconciled into the calendar. Weekend
Muhurat sessions require their own date-specific timings and cannot be
treated as ordinary weekdays or silently ignored.

BSE publishes its own segment-specific annual holiday notices/circulars.
NSE and BSE calendars must be assembled and verified separately; do not copy
one exchange's holiday list to the other. The source register for every
calendar year must preserve the original annual notice, all subsequent
holiday/special-session amendments, segment applicability, source URLs,
publication/effective dates, downloaded bytes and SHA-256 hashes. An
independent reconciliation must confirm that all expected notices for the
covered year have been reviewed before the calendar can be marked complete.

Until this evidence package exists, calendar_schema_validated means only
that the JSON shape and dates are internally valid. It does not establish
source authority, completeness, or correct session hours.

## Exchange calendar export

The optional `fetch_market_calendar.py` utility uses the read-only
`/v2/market/holidays` and `/v2/market/timings/{date}` endpoints. It writes
exchange-specific closed dates and exact timing metadata for special sessions.
The current-year Upstox holiday response is not a substitute for historical
holiday archives. The ORB backtester excludes special sessions until their
date-specific candle grid and close rules have dedicated tests.


## Point-in-time universe and survivorship-bias control

The default registry is a current snapshot. A historical backtest without a verified point-in-time membership archive is explicitly labelled as exposed to survivorship and index-reconstitution bias.

The runner accepts an optional --universe JSON file using schema version 1. The file must declare the universe name, exchange, inclusive coverage dates, a verified coverage assertion and an HTTPS source URL. Each membership row must include exchange, symbol, ISIN, inclusive effective dates, a verified flag and its own HTTPS source URL. A verified Upstox instrument key is optional in the membership archive because delisted securities may no longer have a current broker key; the Upstox backtester will refuse to run if a selected member has no verified key. Membership records are not generated from today's constituents. Do not mark coverage or records verified unless the complete historical constituent archive has been checked against authoritative source material.

Example structure (placeholder values only; not a real constituent record):

```json
{
  "schema_version": 1,
  "universe_name": "NIFTY 50",
  "exchange": "NSE",
  "coverage_from": "YYYY-MM-DD",
  "coverage_to": "YYYY-MM-DD",
  "coverage_verified": true,
  "coverage_source": "https://www.niftyindices.com/reports/historical-data",
  "memberships": [{
    "exchange": "NSE",
    "symbol": "SYMBOL",
    "isin": "ISIN",
    "instrument_key": "NSE_EQ|VERIFIED_IDENTIFIER",
    "instrument_key_verified": true,
    "effective_from": "YYYY-MM-DD",
    "effective_to": "YYYY-MM-DD",
    "verified": true,
    "source": "https://official-source.example/record"
  }]
}
```

Run with --universe path/to/verified-memberships.json. The requested backtest dates must be fully within the declared coverage. The validator rejects unverified records, wrong exchange keys, malformed dates, overlapping identity intervals and coverage gaps at the document boundary. Backtest reports only clear the index-reconstitution warning when the builder's source manifest, document hashes and provenance structure are present; this does not independently authenticate source documents or guarantee price-history completeness. Candles are excluded outside each symbol's effective membership dates. Each historical member still needs a separately verified rupee tick size in instrument_tick_sizes, keyed by exchange and ISIN.

Important limitations: the coverage flag is an operator assertion, not independent proof that the archive is complete. Current Upstox instrument keys may not resolve delisted or renamed securities; ticker reuse and instrument-key changes require identity-specific historical handling. The current runner fails closed when a ticker has multiple instrument identities in the requested period rather than pretending a single key is valid for all dates. Point-in-time membership alone does not solve missing delisted price history, corporate-action adjustment, IPO availability, liquidity filters or survivorship in the underlying price database.


## Building the historical NIFTY 50 membership archive

The repository now includes `build_historical_universe.py`. It builds a point-in-time archive from two independent evidence streams: consecutive month-end constituent snapshots and effective-dated index change announcements. NSE Indices exposes monthly archive reports, including an `Indices Market Capitalisation & Weightage` ZIP, and a historical-data archive. The NIFTY 50 methodology says ordinary reviews are semi-annual, while exceptional reconstitution can also occur; therefore the builder never infers an effective date from a month-to-month membership difference. Every transition needs a verified ADD, REMOVE or RENAME event with its own official source URL.

Official source entry points:
- NSE Indices monthly reports: https://www.niftyindices.com/reports/monthly-reports
- NSE Indices historical data: https://www.niftyindices.com/reports/historical-data
- NIFTY 50 methodology: https://archives.nseindia.com/content/indices/Method_NIFTY_Equity_Indices.pdf
- NSE Indices reconstitution calendar: https://www.niftyindices.com/resources/index-rebalancing-schedule

### Input preparation

Save each full month-end constituent list as `snapshots/YYYY-MM.csv`. Each CSV must have these columns:

```csv
Symbol,ISIN,Source_URL,Evidence_File,Verified
AAA,INE001A01018,https://official-source.example/monthly-report,../evidence/monthly-report.zip,true
```

The example row is a placeholder, not a real constituent. The file name identifies the snapshot month; the snapshot date is its calendar month-end. Preserve the original official ZIP/PDF/CSV alongside your working evidence archive, and use the exact source-document URL in `Source_URL`. A row is only `Verified=true` after a human has checked it against the source document. The builder does not OCR or guess names from PDFs.

Create `changes.csv` from official effective-dated change announcements:

```csv
Index_Name,Effective_Date,Action,Symbol,Old_Symbol,ISIN,Source_URL,Evidence_File,Verified
NIFTY 50,2025-02-10,REMOVE,OLDCO,,INE001A01018,https://official-source.example/change-notice,evidence/change-notice.pdf,true
NIFTY 50,2025-02-10,ADD,NEWCO,,INE002A01018,https://official-source.example/change-notice,evidence/change-notice.pdf,true
NIFTY 50,2025-06-02,RENAME,NEWNAME,OLDNAME,INE003A01018,https://official-source.example/rename-notice,evidence/rename-notice.pdf,true
```

The Index_Name field is mandatory and must match the --universe-name argument (case and repeated spaces are normalized). This prevents a release covering several indices from accidentally adding NIFTY 500 or sector-index events to the NIFTY 50 archive. These are illustrative rows only. ADD starts membership on the effective date; REMOVE ends membership on the preceding calendar date; RENAME closes the old symbol and opens the new symbol for the same ISIN on the effective date. Use the exchange-published effective date, not the press-release publication date. If a corporate event changes the ISIN, represent the old security as REMOVE and the new security as ADD, backed by the relevant official notices. Do not use RENAME when the legal security identity changes.

### Build command

```bash
python3 trader-india/build_historical_universe.py \\
  --snapshots-dir trader-india/historical-universe/snapshots \\
  --changes-csv trader-india/historical-universe/changes.csv \\
  --universe-name "NIFTY 50" \\
  --out trader-india/historical-universe/nifty50-membership.json
```

The builder requires consecutive monthly snapshots of exactly 50 constituents by default (use --expected-members 0 only for a deliberately different index size), verified rows and source URLs, a local Evidence_File path for each original source document, verified effective-dated events, unique symbol/ISIN identities, and exact reconciliation of the reconstructed active set against every month-end snapshot. It fails closed on missing months, undocumented membership differences, conflicting identities, duplicate events or invalid event sequences. The output records SHA-256 hashes of every normalized snapshot, the change-event CSV, and every referenced original source document, along with source URLs, event provenance and membership interval start/end evidence.

### Instrument keys and delisted companies

Membership history is independent from broker instrument identifiers. The archive can retain a historically valid member even when Upstox no longer supplies a current instrument key for a delisted or renamed security. An optional mapping CSV can be passed using `--instrument-map` with columns `Symbol,ISIN,Instrument_Key,Instrument_Key_Verified`; only verified NSE_EQ keys are accepted. The builder never fabricates a key. The existing Upstox backtest refuses to run if any selected historical member lacks a verified key, because current Upstox history cannot be assumed to contain a delisted security's price series. A separate delisted-security price source and identity reconciliation are required before that part of the historical universe can be backtested.

The resulting `coverage_verified` flag means the supplied monthly snapshots and change events reconciled successfully for the stated period; it is not an NSE certification or a guarantee that the input documents were transcribed correctly. Keep original source documents for audit. The current archive does not claim coverage before its first supplied month-end snapshot or after its last supplied month-end snapshot. Never extrapolate today's constituents backwards.


## Historical cash-equity price coverage

Use `audit_historical_price_coverage.py` to compare a verified
point-in-time membership archive against locally collected/imported candles.
The report separates no observed candles, missing current broker mappings,
ISIN/key mismatches, candles outside a member's effective dates, and symbols
not represented in the archive. It never assigns a cause to missing data.
Historical membership completeness and historical price completeness are
separate checks; price-history survivorship bias remains possible even when
membership evidence is complete.

Upstox's public Historical Candle Data V3 documentation states that minute
and hour candles are available from January 2022; minute intervals of 1–15
have a one-month maximum retrieval window per request. Larger date ranges
must be fetched in chunks and independently reconciled. Its expired-instrument
historical endpoint is documented for expired derivative contracts and must
not be treated as a delisted cash-equity history solution. An invalid cash
equity instrument key is not proof that the security has no historical price
record. For older or unavailable cash-equity history, use an independently
verified licensed source/import process and preserve the source, identity,
time zone, interval, adjustment policy and original file hashes.

NSE Data & Analytics lists paid historical-data products and 1-minute/5-minute
snapshot products. These are potential vendor/source routes, not proof that
a specific historical equity OHLCV archive, symbol coverage, licence or
retention period is included. Confirm the product specification and rights
directly before acquisition. No external price history is bundled or
fabricated by this repository.

 
## Provider-neutral historical price CSV import

Normalize a licensed or otherwise appropriately authorized vendor CSV into
the common candle JSON format used by the coverage auditor:

```bash
python3 trader-india/import_historical_prices.py \
  --input vendor-export.csv \
  --provider "Vendor Name" \
  --interval 5 \
  --adjustment-status UNKNOWN \
  --rights-status UNKNOWN \
  --source-url https://vendor.example/product \
  --out trader-india/historical-prices.json
```

Required CSV columns (common aliases are accepted): timestamp, exchange,
symbol, ISIN, open, high, low, close and volume. Instrument_Key is optional.
Timestamps must be ISO-8601 with an explicit UTC offset. Each row must have
NSE/BSE, a 12-character Indian ISIN, positive consistent OHLC and a
non-negative integer volume. Duplicate exchange/ISIN/timestamp rows are
rejected. A symbol mapping to multiple ISINs in one file is rejected; split
ticker-reuse/security-identity periods into separate files and reconcile them
against effective-dated membership evidence. No timestamp, price, volume,
ISIN or instrument key is inferred.

The output includes source-file SHA-256, provider, interval, source URL,
price-adjustment status, rights status and normalized candles. Statuses are
operator-supplied metadata, not independently certified by the importer.
Keep adjustment status UNKNOWN unless the provider's exact adjustment policy
is documented. Keep rights status UNKNOWN until the licence/terms are checked;
PUBLIC_DATA is not a blanket grant of redistribution or commercial-use rights.
The importer does not download data, adjust prices, repair gaps, or certify
coverage. It is local-only and paper/research-only.

Run the resulting JSON through both `audit_historical_price_coverage.py`
and `audit_intraday_data.py` (with the appropriate interval and verified
calendar) before considering any research use. The former compares observed
candles to membership/identity records; the latter reports intraday interval
gaps and zero-volume observations. Neither audit proves completeness or
vendor authenticity.


## Point-in-time price identity gate

After importing a vendor CSV, validate every candle against the verified
effective-dated universe before allowing the normalized file into research:

```bash
python3 trader-india/validate_historical_price_identity.py \
  --universe trader-india/historical-universe/nifty50-membership.json \
  --input trader-india/historical-prices.json \
  --out trader-india/validated-historical-prices.json \
  --report reports/price-identity-validation.json
```

The gate checks exchange, symbol, ISIN and local IST membership date. It
supports a verified ticker rename because the old and new symbols are mapped
to the same ISIN on their respective effective dates. It rejects unknown
symbols, observations outside membership, ISIN mismatches, conflicting
verified instrument keys, ambiguous membership and duplicate identity/time
rows. It does not infer ISIN from a ticker or map an unrecognized security.

The output dataset is written only if every input candle passes. If any row
fails, a report is written and the command exits non-zero without emitting a
partially filtered dataset. A matching ISIN is sufficient for historical
identity when a current broker key is unavailable; any supplied key is checked
against the archive when the archive has a verified key.

A successful identity gate is not backtest approval: it explicitly keeps
`backtest_ready=false`, price completeness unverified and survivorship bias
possible. Run the intraday gap auditor and price coverage audit as separate
checks. A complete authoritative session calendar and independently verified
corporate-action/source treatment are still required.


## Historical data acquisition decision

See [HISTORICAL_DATA_ACQUISITION.md](HISTORICAL_DATA_ACQUISITION.md) for the
official-source findings, vendor questions, sample acceptance gates and
acquisition sequence. In particular, NSE's published 1-minute/5-minute
snapshot description is a real-time feed specification and must not be
mistaken for proof of a multi-year historical 5-minute OHLCV archive. The
historical/EOD page likewise does not, on its own, establish inactive-stock
intraday retention. Obtain written product coverage, sample data and licence
terms before relying on or purchasing a feed.


## Date-bounded historical price datasets

Use `slice_historical_prices.py` to split a larger imported dataset into an
inclusive IST-local date range before identity validation and one-calendar-year
offline replay:

```bash
python3 trader-india/slice_historical_prices.py \
  --input trader-india/historical-prices.json \
  --from-date 2025-01-01 --to-date 2025-12-31 \
  --out trader-india/historical-prices-2025.json
```

The slicer converts each timezone-aware timestamp to IST before comparing its
local calendar date. It preserves source and adjustment metadata, records the
input dataset SHA-256 and selected row count, and rejects nested slicing or
empty output. It deliberately removes any prior identity-validation marker:
run `validate_historical_price_identity.py` again against the exact
date-bounded dataset before passing it to `backtest_imported_prices.py`.
Slicing does not validate price coverage, repair gaps, adjust corporate
actions, or certify source/licensing. Use a single-year slice and a matching
calendar for the current offline ORB replay.


## Private-use historical candle downloader

A read-only downloader is now available at
`fetch_upstox_historical_prices.py`. It retrieves only verified
NSE_EQ/BSE_EQ instrument keys, splits the requested date range into calendar
month requests, waits between requests, and writes the canonical imported
OHLCV dataset schema. It has no order endpoints.

Prepare a manifest from authoritative security identity evidence using
`templates/upstox-instrument-manifest.example.json`. Do not set
`verified=true` until the symbol, ISIN, key and effective-date interval have
been independently checked. The downloader rejects overlapping identity
periods for a symbol and records the manifest SHA-256.

Example (after replacing the manifest with verified entries and setting the
Analytics Token only in the local environment):

```bash
export UPSTOX_ANALYTICS_TOKEN="your-token"
python3 trader-india/fetch_upstox_historical_prices.py \
  --manifest trader-india/upstox-instrument-manifest.json \
  --exchange NSE --from-date 2022-01-01 --to-date 2026-12-28 \
  --interval 5 --sleep-seconds 1 --confirm-private-use \
  --out trader-india/upstox-history.json
```

The downloader defaults to a one-second delay between requests and stops on
provider errors rather than retrying aggressively. The API documents minute
history from January 2022 and a one-month maximum request window for 1–15
minute candles. A verified current instrument key is required; this does not
guarantee that delisted cash-equity keys remain retrievable.

The output deliberately sets `price_adjustment_status=UNKNOWN`: Upstox's
historical candle documentation describes OHLCV fields but does not establish
whether the series is adjusted for splits, bonuses, dividends or other
corporate actions. The output therefore cannot pass the offline backtest's
adjustment gate until provider treatment is independently verified.

Upstox's API Usage Policy permits local storage and backtesting only for the
account holder's own private use and prohibits display to other users or
redistribution. The CLI requires `--confirm-private-use`; do not use this
feed in a public or multi-user application. Never commit the Analytics Token.

# Historical ORB backtesting

Run from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

The reusable engine is `trader-india/backtest_orb.py`. It accepts a list of
completed, timezone-aware OHLCV candles (5-minute candles by default) and
operator-supplied assumptions:

- 15-minute opening range from the first three completed 5-minute bars.
- Long-only breakout signal at the first later completed candle close
  strictly above both the opening-range high and the running session VWAP;
  entry is simulated at the next candle's opening price, not the signal
  candle's close.
- Stop at the opening-range low; target defaults to 2R.
- Position sizing uses the per-trade risk budget, estimated round-trip costs,
  per-side slippage, capital and optional position-value cap.
- Stop/target evaluation includes the entry candle because the simulated
  position begins at its open. If that candle touches both levels, stop-first
  handling is used. If a later candle opens below the long stop, the simulation
  uses that adverse open; if it opens above the target, it uses the better
  opening price for the target exit. Trades without a next entry candle are
  skipped.
- For every triggered trade, timestamps must be continuous from the first
  post-opening-range candle through the simulated exit. Missing/misaligned
  candles invalidate that candidate. A session-close exit additionally requires
  the final regular-session candle (15:25 for 5-minute data), so an early final
  candle is never treated as the market close.
- At most one ORB trade per symbol per day; the configured daily trade cap is
  enforced across the input universe. Equal-time candidates are processed in
  deterministic exchange/symbol order.

The result includes each simulated trade, skipped candidates and summary
metrics: win rate, gross/net P&L, profit factor, max drawdown, expectancy,
average R and maximum consecutive losses. It also includes separate
performance summaries grouped by symbol and trading day, using the same
metrics so concentration and day-to-day variability can be inspected.
Drawdown is measured on the ordered trade-level realized-equity curve, not
intraday mark-to-market equity.

## Important research limits

Upstox's public V3 candle documentation does not specify whether historical
OHLC prices are adjusted for splits, bonuses, dividends or other corporate
actions. The default adjustment status is UNKNOWN. The runner includes a
disabled-by-default, verified split/bonus adjustment path; it refuses to
apply adjustments unless the source is independently confirmed
UNADJUSTED_VERIFIED and a validated event file is supplied. Dividend
adjustments remain separate and are not applied to intraday OHLC.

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
cannot verify exchange holidays. The audit intentionally does not impute bars
or attribute a gap to no trading, a suspension, a halt, or a provider omission.
It reports gaps as observations requiring investigation. The utility reads
local JSON only and makes no broker/API requests.

### Corporate-action adjustment

The optional adjustment path is disabled in the example configuration.
When provider treatment is verified as unadjusted, an operator can enable
`corporate_actions_adjustment.enabled`, set
`source_price_adjustment_status` to `UNADJUSTED_VERIFIED`, and supply a
verified schema-version-1 event file using `--corporate-actions`. Factors
represent post-action price / pre-action price. Historical OHLC is multiplied
by the factor and volume by its reciprocal for candles strictly before the
ex-date. The engine supports split and bonus events only; dividends are
reported as not applied. Unknown or already-adjusted provider histories are
rejected to prevent double adjustment. See UPSTOX_DATA.md for the event schema.

The registry is a snapshot of the supplied universe. A registry built from
current Nifty 50 constituents and applied to earlier years creates
survivorship and index-reconstitution bias; historical index membership is
not reconstructed by this runner.

The ORB engine currently assumes the regular NSE session grid of 09:15 to
15:30 IST and requires the final 15:25 five-minute candle for a session-close
exit. Special, Muhurat, weekend, and shortened sessions are not calendar-aware
and must be excluded from research until their date-specific session timings
are applied. Upstox exposes date-specific market holidays and exchange timings,
including special timing categories, but this backtester does not yet consume
those endpoints. The collector preserves and counts zero-volume candles, but the ORB engine
rejects a candidate if a zero-volume bar affects its opening range, signal,
entry or holding-period exit. Missing/misaligned timestamps remain a separate
candidate-rejection condition. Upstox has not documented the semantics of
zero-volume intraday bars or omitted no-trade intervals.

The backtest report records zero-volume candle counts and its conservative
candidate-rejection policy. Do not interpret an omitted timestamp as a
zero-volume candle or synthesize OHLC values to fill it.

This module is a deterministic historical simulation, not a live scanner,
broker integration, or profitability claim. It does not place, modify or
cancel orders. Input candles must be complete and correctly adjusted for the
chosen research period. It does not currently model corporate actions,
survivorship bias, market impact, queue position, partial fills, circuit
limits, taxes/fees beyond the supplied estimates, or intrabar price paths.
The stop-first rule is a conservative approximation when both levels trade
inside one candle; the actual sequence is unknowable from OHLC data.

Use verified per-instrument rupee tick sizes. Do not pass Upstox native tick
size values until their unit convention is independently verified. Cost and
slippage values in the example config are conservative research assumptions,
not a live fee engine or a substitute for the broker contract note.

The example config uses a ₹65 fixed round-trip cost buffer plus ₹0.05 per
share per side for slippage. The buffer is calibrated against a single-order
NSE equity intraday round trip with ₹25,000 buy and sell turnover using the
Upstox published schedule available on 28 December 2026: brokerage up to
₹20 per executed order (or 0.1% of order value, whichever is lower), STT
0.025% on sell turnover, NSE transaction charges 0.00307% on both sides,
SEBI turnover fees of ₹10/crore, stamp duty 0.003% on buy turnover and GST
18% on brokerage, exchange transaction and SEBI charges. This gives an
illustrative statutory-and-brokerage total of about ₹56.07 before slippage;
₹65 is a rounded buffer above that amount. Partial fills, multiple executed
orders, fee changes, and individual contract-note rounding can change the
actual total. Verify current charges in the Upstox calculator and contract
note before relying on the estimate:
https://upstox.com/brokerage-charges/

Split historical data chronologically into development and untouched
out-of-sample periods; do not tune parameters on the test period. Review
paper-trading results before considering any real-money use.

## Upstox historical-data runner

The optional `backtest_upstox.py` runner fetches 5-minute historical candles
using the read-only Upstox Analytics Token and runs a chronological split:

```bash
export UPSTOX_ANALYTICS_TOKEN="..."
python3 trader-india/backtest_upstox.py \
  --from-date 2026-07-01 --to-date 2026-12-26 \
  --split-date 2026-10-31 --out reports/orb-validation.json
```

The split date is the final development date; later dates form the untouched
out-of-sample period. Upstox requests are batched into calendar-month chunks
and paced between requests. Any failed request aborts the report rather than
silently presenting partial-universe results. Use `--limit` only for a
deliberately smaller research run.

The report also includes a cost-sensitivity section for both development
and out-of-sample periods. It replays the same candles and unchanged ORB/risk
rules at the configured baseline cost, 1.5x costs and 2x costs. Both the
estimated round-trip cost and per-share slippage are multiplied; the report
shows scenario assumptions, trade records and metrics. These multipliers are
stress-test assumptions, not broker fee quotes. Do not select a strategy or
tune parameters based on the out-of-sample scenarios; use them only to assess
how sensitive the fixed strategy is to higher execution costs.

The report includes a validation section comparing development and out-of-sample win rate, profit factor, expectancy, average R, drawdown and maximum losing streak. It flags an empty or small holdout, negative holdout net P&L/expectancy, and profit factor below 1. These are descriptive diagnostics, not pass/fail acceptance criteria or a strategy score. Fewer than 30 holdout trades is marked as a small sample. Do not tune the strategy to remove these flags using the holdout period.

The runner requires verified instrument keys and a separately verified rupee
tick size for every exchange row in the registry. It fails closed if any row
for the selected exchange has a missing/unverified key, duplicate symbol, or
missing/invalid tick size; it does not silently drop incomplete constituents.
Add tick sizes to `instrument_tick_sizes` using keys such as
`NSE:RELIANCE`; native Upstox tick-size values are not assumed to be rupees.
A deliberate `--limit` is applied only after the registry has passed these
checks. It applies the configured portfolio-wide daily trade cap and daily
loss cap in deterministic exchange/symbol order. Before each entry, the
backtester reserves that candidate's full estimated planned risk against the
remaining daily loss budget after realized net P&L. A candidate is skipped
with `DAILY_LOSS_LIMIT_RISK_RESERVE` when the planned loss could take the
day beyond the configured cap. This is more conservative than a realized-loss
gate alone, but it does not model intraday mark-to-market exposure and is not
a hard daily maximum-loss guarantee. A stop gap, slippage, or execution-cost
overrun can make a single trade exceed its planned risk budget. Each trade
reports `risk_budget_exceeded` and `risk_budget_excess_inr` when its realized
net loss breaches that budget; the report's `risk_controls` section records
that planned-risk reservation is enabled while the daily cap remains
unguaranteed.

### Portfolio sequencing

The portfolio replay processes eligible ORB signals in chronological signal-time order across the selected symbols. It permits only one open simulated position at a time: a later signal is skipped with `PORTFOLIO_POSITION_ALREADY_OPEN` when the preceding simulated trade has not yet exited. This conservative single-position assumption makes daily trade-count and realized daily-loss checks sequential rather than applying future trade outcomes to earlier signals. It is a simulation constraint, not a claim that the live market cannot produce overlapping signals.



## Manual paper-ledger integrity

The manual paper ledger serializes entry and close read-modify-write operations
with an exclusive operating-system lock on a sidecar `.lock` file, then writes
the updated JSON through an atomic replacement. This prevents concurrent local
CLI processes from independently passing the same exposure or daily-risk gate
and overwriting each other's ledger updates. Keep the ledger and its lock file
on a local filesystem with working file-lock semantics; network filesystems
may not provide equivalent guarantees. This remains a manual paper journal and
does not coordinate with broker orders or external execution systems.

## Exchange calendar integration

Upstox exposes the current-year Market Holidays endpoint and a date-specific
Market Timings endpoint. Export a calendar with the read-only Analytics Token:

```bash
export UPSTOX_ANALYTICS_TOKEN="..."
python3 trader-india/fetch_market_calendar.py --out trader-india/market-calendar-2026.json
```

Use it in the historical runner:

```bash
python3 trader-india/backtest_upstox.py \
  --from-date 2026-01-01 --to-date 2026-12-31 \
  --split-date 2026-06-30 --calendar trader-india/market-calendar-2026.json
```

The exporter records exchange-specific closed dates and fetches exact timings
for special-timing sessions. The ORB engine currently excludes special sessions
rather than applying a standard 09:15 opening range to them. It also excludes
weekend candles. A supplied calendar is validated for both NSE and BSE and
must cover the complete backtest year. Upstox's holiday endpoint is documented
for the current year; historical-year calendars require an independently
verified source and must not be extrapolated from the current-year response.
If no calendar is supplied, the runner marks holiday-calendar verification as
false; weekday holiday data is not inferred from missing candles.


## Point-in-time universe requirement

By default, backtest_upstox.py uses the supplied registry snapshot and marks survivorship_bias_possible: true. For historical index-universe research, pass a verified membership archive with --universe. Its schema-version-1 document must explicitly assert complete coverage for the requested dates and include per-member exchange, symbol, ISIN, verified instrument key, inclusive effective dates and authoritative HTTPS source. The validator rejects unverified coverage/memberships, wrong-exchange keys, overlapping identities and periods outside declared coverage. Candles are filtered so a constituent contributes only while it belonged to the historical universe.

Do not create this file by copying today's Nifty 50 constituents backwards. NSE Indices provides historical reports through its archive, but the membership archive must be assembled and checked from the source records; this repository does not bundle invented or unverified historical members. The coverage_verified field is an operator assertion and does not itself prove completeness. Current instrument keys may not represent delisted, renamed or ticker-reused securities, and historical price coverage remains a separate requirement. Tick sizes must still be verified for every selected member. Without --universe, all reports retain the snapshot/survivorship warning. See UPSTOX_DATA.md for the schema and limitations.


## Historical price coverage audit

After building a verified point-in-time membership archive and importing the
historical candles available to you, run the local coverage audit:

```bash
python3 trader-india/audit_historical_price_coverage.py \
  --universe trader-india/historical-universe/nifty50-membership.json \
  --input trader-india/historical-prices.json \
  --from-date 2022-01-01 --to-date 2026-12-28 \
  --out reports/historical-price-coverage.json
```

The audit compares every membership interval overlapping the requested period
with observed candles, reports members with no observed candles, members
without a verified current Upstox key, out-of-membership observations, unknown
symbols and ISIN/instrument-key mismatches. Candle identity fields
(`isin`, `instrument_key`) are optional in the input schema, but a candle
without either is counted as identity-unverified and prevents a safe-use
result. A verified membership interval does not prove that prices exist for
the full interval. No expected trading-session count is fabricated: without
a complete authoritative historical exchange calendar, absent dates remain
unclassified observation gaps.

The audit always sets `price_history_completeness_verified=false` and
`price_history_survivorship_bias_possible=true`. A member with no candles
is not thereby classified as delisted, suspended, halted, illiquid, or omitted
by a provider. Even a clean report does not prove intraday interval continuity,
corporate-action adjustment, source authenticity, or the absence of
survivorship bias. Resolve identity mismatches and obtain independently
verified historical prices before backtesting. This tool is local JSON-only;
it makes no broker/API requests and does not place orders.


## Provider-neutral historical price CSV import

Use `trader-india/import_historical_prices.py` to normalize a vendor export
without tying the project to a single provider:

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

Required fields are timestamp, exchange, symbol, ISIN, OHLC and volume;
instrument key is optional. Timestamps need explicit timezone offsets. The
importer rejects duplicate candles, invalid OHLC, invalid volumes, malformed
identities, and symbol-to-multiple-ISIN ambiguity in one file. It records the
input file SHA-256 and source metadata. It does not fetch, repair, adjust,
authenticate, or certify data. Keep adjustment and rights status UNKNOWN
until independently verified. See UPSTOX_DATA.md for field aliases, metadata
semantics, and the follow-up audit commands.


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


## Offline backtest from imported vendor prices

After importing, validating identity against the point-in-time archive, and
running the data-quality audits, an offline ORB replay can be run without
broker credentials or network access:

```bash
python3 trader-india/backtest_imported_prices.py \
  --dataset trader-india/validated-historical-prices.json \
  --universe trader-india/historical-universe/nifty50-membership.json \
  --config trader-india/india_config.json \
  --calendar trader-india/market-calendar-2026.json \
  --from-date 2026-01-01 --to-date 2026-12-28 \
  --split-date 2026-06-30 \
  --out reports/imported-price-orb.json
```

The runner currently accepts only 5-minute data and a single-year exchange calendar that passes schema validation. The schema
check does not independently authenticate the source or prove that every
holiday/session exception is present; the report keeps calendar-source
authenticity and calendar completeness explicitly unverified. It revalidates every candle against the point-in-time
archive, checks the archive covers the full requested period, requires
verified rupee tick sizes for every observed symbol, and enforces the project
ceilings (₹25,000 capital/exposure, ₹250 per-trade risk, ₹500 daily loss).
Unknown price-adjustment status is rejected. Provider-adjusted prices require
operator-verified adjustment metadata; verified unadjusted prices require the
existing split/bonus adjustment path and event file. Dividend adjustment is
not supported.

The output contains development and out-of-sample simulations plus cost
sensitivity at baseline, 1.5x and 2x assumptions. This is an exploratory
offline simulation, not a live trading facility or profitability claim. Even
when identity and calendar checks pass, the report explicitly retains
`price_history_completeness_verified=false` and
`survivorship_bias_possible=true`. Run the historical price coverage and
intraday gap audits separately; neither can be replaced by this runner.

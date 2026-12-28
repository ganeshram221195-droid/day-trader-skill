# Historical market-data acquisition specification

Status: vendor requirements prepared; no dataset purchased or downloaded.
Scope: private research and paper-trading only. Live orders remain disabled.

## 1. Required datasets

### A. Point-in-time NIFTY 50 membership

Request from NSE Indices Limited:

- Full monthly NIFTY 50 constituent snapshots, with effective/as-of dates.
- Historical membership intervals or every official addition/removal/replacement notice.
- Company name, exchange symbol, ISIN/security identifier, effective date, weight and free-float market-cap fields where licensed.
- Coverage requested: 2010-01-01 through the latest available month-end (extend earlier if available).
- Original report files and data dictionary, including field definitions and timezone/date conventions.
- Written permission for local storage, private quantitative research, backtesting and retention.
- Confirmation whether delisted, merged, renamed and suspended constituents remain represented in historical files.
- Confirmation whether snapshots are point-in-time as published or restated retrospectively.

Official entry points:
- Monthly report archive: https://www.niftyindices.com/reports/monthly-reports
- Data subscription: https://www.niftyindices.com/offerings/data-subscription
- Contact shown by NSE Indices for end-of-day index constituent data: indices@nseids.co.in

The monthly reports page lists Indices Market Capitalisation & Weightage (ZIP) and Market Capitalisation, Weightage, Beta (ZIP). The data-subscription page says index constituent data includes company names, identifiers, market capitalisation, weights and prices. Do not assume that a web page's current constituent download is a historical membership archive; ask the vendor to confirm the exact historical product and period.

### B. Historical cash-equity OHLCV for ORB replay

Request a separate quote from NSE Data & Analytics or an exchange-authorised vendor:

- NSE cash-market EQ-series 5-minute OHLCV candles.
- Coverage requested: 2022-01-01 through latest available date, subject to vendor retention.
- Include open, high, low, close, traded volume, timestamp, exchange, symbol, ISIN, instrument/security identifier and corporate-action adjustment status.
- Include delisted, suspended, renamed, merged and otherwise inactive securities over the requested period.
- Include all historical NIFTY 50 members, not merely today's constituents.
- Ask whether pre-open, auction, block-deal and post-close trades are included or excluded.
- Ask how zero-trade intervals are represented: explicit zero-volume candle or omitted timestamp.
- Ask whether bars are exchange-generated or vendor-aggregated, and the exact timestamp convention (bar start/end, timezone).
- Ask whether prices are raw or adjusted for splits, bonuses, rights, demergers and dividends; request adjustment factors and effective dates if adjusted.
- Request sample files, schema, data dictionary, history depth, delivery time, revision/correction policy and source provenance.
- Obtain written permission for private local storage, historical backtesting, model research and retention. No redistribution or multi-user display unless explicitly licensed.

NSE Data & Analytics' official historical-data page describes paid EOD bhavcopy and historical trade-data products and directs subscription enquiries to marketdata@nse.co.in. The published EOD product is not evidence that five-minute OHLCV or delisted-equity coverage is included. Obtain a separate written quote and specification for intraday candles.

Official entry points:
- NSE paid EOD / historical data: https://betanseapi.nseindia.com/static/market-data/eod-historical-data-subscription
- NSE data and information vending: https://betanseapi.nseindia.com/static/nse-data-and-analytics/data-information-vending
- NSE data sharing and usage policy: https://betanseapi.nseindia.com/static/market-data/nse-data-policy
- Contact shown on the paid historical-data page: marketdata@nse.co.in

## 2. Upstox option and hard limitations

Upstox Historical Candle Data V3 documents minute/hour history from January 2022. For minute intervals from 1 through 15 minutes, each request is limited to one month; longer histories require chunked requests. The documented candle includes OHLC, volume and open interest.

Upstox's current API Usage Policy permits fetching, local long-term storage, backtesting and paper trading with market data for the user's own private use. It prohibits showing Upstox market data to other users or redistributing it. Therefore:
- Use Upstox history only if this remains a private, single-user research tool.
- Do not use Upstox data to power a public website, multi-user product, client-facing dashboard or data-sharing service.
- If the product becomes multi-user, obtain a separately licensed feed from an exchange-authorised data vendor before displaying or serving data.
- The Upstox expired-instruments API is not a substitute for historical delisted cash-equity instruments.
- API availability and documentation do not prove full historical cash-equity coverage or completeness for every delisted symbol.

Official references:
- Historical Candle Data V3: https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/
- API Usage Policy: https://upstox.com/developer/api-documentation/api-usage-policy/
- Rate limits: https://upstox.com/developer/api-documentation/rate-limiting/

## 3. Quote comparison and purchase gate

Do not purchase based only on a product name or headline price. Before any payment, obtain written answers for each item below:

1. Exact coverage start/end dates and whether the vendor can supply historical constituents and price bars for inactive/delisted securities.
2. Exact interval granularity (5-minute bars) and number of symbols.
3. ISIN/security identity continuity through ticker changes and corporate events.
4. Raw versus adjusted prices and corporate-action factor availability.
5. Timestamp, timezone, trading-session and zero-volume/missing-bar semantics.
6. Completeness guarantees, correction/revision policy and sample data for independent validation.
7. Licence permitting private storage, quantitative research, backtesting and the intended retention period.
8. Restrictions on derivative works, reports, screenshots, app display, sharing and redistribution.
9. One-time historical backfill price, annual subscription, taxes, minimum commitment and renewal terms.
10. Delivery method, format, support SLA and refund/credit policy if agreed coverage is not supplied.

No purchase, paid subscription, vendor account creation or licence acceptance is performed by this repository.

## 4. Technical acceptance before data enters research

A vendor sample is not accepted merely because it parses. It must pass:

- Source-document hash and vendor manifest capture.
- Schema and field-level validation using import_historical_prices.py.
- Point-in-time symbol/ISIN validation using validate_historical_price_identity.py.
- Date slicing with slice_historical_prices.py where a single calendar year is required; revalidate each slice.
- Intraday continuity, session-grid, duplicate and zero-volume audit using audit_intraday_data.py.
- Historical membership reconciliation with original month-end source files and effective-dated notices.
- Price-history coverage audit using audit_historical_price_coverage.py.
- Corporate-action adjustment verification and calendar provenance checks.
- A small, manually reviewed sample covering an active security, a renamed security, a removed/delisted security and at least one corporate action.

The current backtest intentionally retains price_history_completeness_verified=false and survivorship_bias_possible=true until independent completeness and historical-universe evidence is established.

## 5. Project safety

- Paper trading and research only.
- No automatic order placement, modification or cancellation.
- Capital ceiling ₹25,000; maximum risk per trade ₹250; daily loss limit ₹500.
- No real-money trade recommendation is produced by this data-acquisition work.


## 6. Official monthly archive navigation

The NSE Indices historical-data page exposes an "Archives of Daily/ Monthly
Reports" section, separate from the historical index-value query. Use this
official page:

https://www.niftyindices.com/reports/historical-data

For each month being collected:
1. Open "Archives of Daily/ Monthly Reports".
2. Select the report that explicitly contains constituent membership or
   constituent market-capitalisation/weightage data.
3. Select the target month and download the original file without editing it.
4. Record the exact report label, selected month, download date and original
   filename in the source manifest.
5. Preserve the original file and SHA-256 before normalizing its rows.
6. Check the NIFTY 50 section specifically; do not mix other indices present
   in the same report.

Do not use the "Historical Index Data" OHLC page as a substitute for
constituent membership. That section returns index-level open, high, low and
close, not the component securities.

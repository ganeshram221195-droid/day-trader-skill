# Historical data acquisition plan

Status: source research complete; no licensed historical intraday price archive has
been acquired or loaded into this repository.

## Objective

Build an evidence-backed NIFTY 50 ORB research dataset that includes stocks
which later left the index, changed ticker, merged, or delisted. Keep two
separate source layers:

1. Point-in-time index membership and effective-dated identity evidence.
2. Individual cash-equity OHLCV candles at 5-minute resolution (plus any
   required daily reference data).

A current constituent list paired with today's tradable instruments is not an
acceptable historical universe.

## Official source findings

### NIFTY Indices membership evidence

- Historical reports portal:
  https://www.niftyindices.com/reports/historical-data
- Monthly reports portal:
  https://www.niftyindices.com/reports/monthly-reports
- The monthly reports page lists "Indices Market Capitalisation & Weightage
  (zip)" and "Market Capitalisation, Weightage, Beta (Zip)", with an archive
  entry. These are promising sources for dated constituent snapshots.
- Preserve each original monthly ZIP/PDF/CSV. Record the report month, exact
  publication/effective date, source URL, download date and SHA-256.
- Use dated index-change notices/press releases to establish effective dates
  between snapshots. A press-release publication date is not automatically
  the effective date.
- Do not assume all indices or all years are present in every monthly archive.
  Measure coverage month by month and fail closed on unreconciled gaps.

### NSE Data & Analytics price products

- Product overview:
  https://www.nse.in/static/market-data/real-time-data-subscription
- Historical/EOD overview:
  https://www.nse.in/static/market-data/eod-historical-data-subscription
- NSE describes 1-minute and 5-minute snapshot feeds as quote/trade-related
  data generated at regular intervals and distributed as binary files over
  SFTP. This is a real-time snapshot product description; it does **not**
  establish that a multi-year historical 5-minute OHLCV archive is included.
- NSE separately lists paid EOD data and historical order/trade data. The
  published page describes EOD files and historical order/trade information,
  but does not by itself prove that the required multi-year per-security
  5-minute OHLCV product, coverage, delisted-security retention or usage
  rights are included.
- Treat NSE Data & Analytics as the first official vendor to ask for a written
  specification and quote, not as a confirmed source until those details are
  supplied.

## Exact requirements to send to a data provider

Request a written answer and a sample file before purchase:

1. NSE cash-equity 5-minute OHLCV for every security in the NIFTY 50 historical
   membership period requested; identify earliest and latest dates.
2. Retention for delisted, suspended, merged, renamed and otherwise inactive
   securities. Confirm whether old symbols remain queryable.
3. Stable security identity: ISIN, exchange, historical symbol, and effective
   dates for ticker/security changes. Explain how symbol reuse is represented.
4. Candle timestamp convention and timezone (must be unambiguous), interval
   boundary convention, session coverage, and treatment of opening/closing
   auctions and special sessions.
5. Whether no-trade intervals are emitted, omitted, or represented by
   zero-volume candles. Define volume units and corrections.
6. Whether OHLC prices are adjusted for splits, bonuses, rights, dividends,
   mergers or other corporate actions. Require a dated adjustment policy and
   corporate-action event file.
7. Treatment of corrected trades, cancelled trades, bad ticks, duplicate
   timestamps, exchange halts and missing files.
8. Delivery format, sample data, API/SFTP access, request limits, historical
   backfill process and update/correction SLA.
9. Licence scope: personal research, internal use, non-display use, derived
   data, storage duration, redistribution and use in a hosted application.
10. Full price, taxes, minimum term, per-exchange/per-security charges and
    whether a small pilot sample can be purchased first.

Suggested request size: ask for one liquid active stock, one former NIFTY 50
constituent that later left the index, and one renamed/merged/delisted case,
covering at least 20 consecutive trading sessions at 5-minute resolution.
This sample is a schema/quality/rights test, not a strategy backtest.

## Acceptance gates before purchase or use

- The provider supplies a sample whose fields map to
  `import_historical_prices.py` without guessing or data fabrication.
- The sample has exchange, symbol, ISIN, timezone-aware timestamps, OHLC,
  volume and interval. If ISIN is absent, do not infer it from ticker alone.
- We can reconcile the sample to effective-dated membership and corporate
  action evidence.
- The vendor documents historical coverage for inactive/delisted securities.
- Price adjustment status and licensing are explicit and supported by
  contractual/product documentation.
- The sample passes the importer, point-in-time identity gate, intraday data
  auditor and historical price coverage auditor.
- Missing bars remain missing; no synthetic candles are introduced.
- Keep source files immutable and hash them before normalization.

## Current decision

1. Build point-in-time NIFTY 50 membership from official monthly reports and
   effective-dated index notices, preserving original evidence.
2. Obtain a written NSE Data & Analytics quote/specification for historical
   5-minute cash-equity OHLCV, specifically including inactive/delisted
   securities.
3. Compare any authorized vendor sample against the acceptance gates above.
4. Only then populate the archive and run exploratory backtests.

Do not purchase a feed, sign up for a paid plan, or represent a product as
suitable until its coverage, sample format and licence are verified. No price
history is currently bundled or claimed complete.

## Project safety boundary

All tools remain offline research / paper-only. No broker order placement,
modification or cancellation is implemented. Existing capital and risk limits
remain in force. Even a clean import or backtest does not establish future
profitability, complete historical coverage or absence of survivorship bias.


## Effective-dated index-change evidence

Use the official NSE Indices press-release archive in addition to monthly
snapshots:

- Press-release archive: https://www.niftyindices.com/press-release
- Year-filtered archive example:
  https://www.niftyindices.com/press-release?date=2026
- Index reconstitution calendar:
  https://www.niftyindices.com/resources/index-rebalancing-schedule
- Equity index methodology:
  https://www.niftyindices.com/Methodology/Method_NIFTY_Equity_Indices.pdf

The current calendar says NIFTY 50 ordinary reviews are semi-annual, with
changes effective on the last working day of March and September. The
methodology describes the review data windows and also allows additional
reconstitution for events such as merger, demerger, delisting, capital
restructuring or suspension. Therefore, do not generate events by assuming
only two changes per year: inspect the press-release archive for exceptional
changes too.

For each candidate release:
- Save the original PDF unchanged in the evidence directory.
- Record the archive publication date separately from the effective date.
- Record the exact index name and whether it is an addition, deletion,
  replacement, rename, or a non-membership corporate-action notice.
- Use the stated effective date (including the stated close-of-day convention)
  to populate `Effective_Date`; do not use the PDF publication date.
- Parse only the NIFTY 50 section. A release may list changes for many other
  indices; events for NIFTY 500 or another index must not enter this archive.
- Preserve the source URL and evidence filename on every event row.
- If the PDF names a company but omits a ticker or ISIN, resolve identity only
  with a separate authoritative security-identity source and retain that
  evidence. Do not infer ISIN from a company name.
- A ticker rename is a `RENAME` only when the same security identity is
  evidenced. A merger, demerger or replacement involving different ISINs
  must be modelled as the appropriate `REMOVE` and `ADD` events.

Official examples demonstrate why publication and effective dates must be
separate: the February 23, 2026 release states that changes in its listed
indices would take effect March 30, 2026 (close of March 27). It also says
there was no NIFTY 50 replacement in that particular review. Do not create
NIFTY 50 change rows from a release that only changes other indices.

### Archive coverage and limitations

The official monthly reports page exposes both "Indices Market
Capitalisation & Weightage" and "Market Capitalisation, Weightage, Beta"
archives. The official historical-data page separately offers historical
index values and archives of daily/monthly reports; historical index OHLC
is not constituent membership.

The official press-release archive is searchable and year-filtered in its web
interface. The page may paginate or load records dynamically. A manual or
browser-assisted archive collection must record which years/pages were
reviewed and the last result date. Absence of a search result is not evidence
that no exceptional index event occurred.

No official consolidated point-in-time NIFTY 50 membership file has yet been
downloaded into this repository. The builder still requires manually
normalized monthly snapshots and effective-dated event rows, each linked to
original source evidence. The repository's archive remains unpopulated.


## First official event-review queue entry

A first candidate batch has been transcribed into
`historical-universe/review-queue/nifty50-candidate-events.csv` from the
official NSE Indices release published February 21, 2025:

https://nsearchives.nseindia.com/web/sites/default/files/2025-02/ind_prs21022025.pdf

The release states that the changes take effect March 28, 2025 (close of
March 27): BPCL and BRITANNIA are excluded; JIOFIN and ZOMATO are included.
The official PDF has now been reviewed directly: it identifies the NIFTY 50
section, names all four symbols, and states the effective date as March 28,
2025 (close of March 27). The release content and effective date are therefore
verified, but the original PDF has not yet been stored and hashed in the repo.
An independent NSE circular dated February 24, 2025 (ref. NSE/FAOP/66817)
also confirms the same four symbols and March 28 effective date. Its URL is
recorded in the review queue as a cross-check, not as a substitute for the
original index-provider release or for security-identity evidence.
The four queue rows remain not-ready builder input until the original evidence
is preserved, each symbol-to-ISIN identity is independently verified for the
effective date, and the event stream is reconciled against monthly snapshots.


The review queue has since been enriched with NSE-hosted corporate filing
references for the four security identities (BPCL, Britannia, JIOFIN and
ZOMATO). The identity references are not substitutes for the original
reconstitution release. They are recorded separately so the event provenance
and security-identity provenance remain distinct. Original PDFs have not yet
been copied and hashed locally, and the events have not been reconciled to
month-end snapshots; consequently every row remains explicitly not ready for
the builder. For the underlying filing references, see the
`Identity_Source_URL` column in the review queue.

The queue status remains conservative: the release's four symbols and
March 28, 2025 effective date are verified from the original official online
PDF, while the local original-file hash and effective-date identity evidence
are still pending. The NSE corporate filings identify the symbols and ISINs,
but some identity filings post-date the index effective date. The rows are
therefore marked
`NSE_RELEASE_SYMBOL_AND_EFFECTIVE_DATE_VERIFIED_IDENTITY_CROSSCHECK_PENDING`,
not fully verified membership evidence. Before promoting an event, preserve
and hash the original release and obtain an identity record covering the
relevant effective date or corroborate unchanged security identity across the
period.


## Vendor acquisition decision (28 December 2026)

A separate procurement specification is now maintained in
`DATA_VENDOR_REQUIREMENTS.md`, with two ready-to-send official enquiries in
`DATA_VENDOR_ENQUIRY_TEMPLATE.md` and a response/quote tracker in
`data-vendor-quote-matrix.csv`.

The acquisition is deliberately split into two products:

1. NSE Indices point-in-time NIFTY 50 constituent snapshots and effective-dated
   changes, requested from January 2010 onward.
2. NSE cash-equity 5-minute OHLCV, requested from January 2022 onward,
   including inactive/delisted securities and security identifiers.

The public NSE Indices monthly-report page lists both the
`Indices Market Capitalisation & Weightage` ZIP and
`Market Capitalisation, Weightage, Beta` ZIP. Its data-subscription page
states that constituent data includes names, identifiers, market
capitalisation, weights and prices, and provides
`indices@nseids.co.in` for end-of-day constituent data. This does not itself
confirm that the downloadable archives provide a complete point-in-time
membership history for every requested month; obtain samples and written
coverage confirmation.

NSE Data & Analytics' paid historical-data page lists EOD bhavcopy and
historical trade-data products and gives `marketdata@nse.co.in` for
subscription enquiries. It does not establish that 5-minute OHLCV or
delisted-equity coverage is included. The request therefore asks for a
separate intraday product specification and sample.

Upstox V3 documents 1–15 minute historical candles from January 2022 with a
maximum one-month retrieval range per request. Its current API usage policy
permits private local storage and backtesting for the account holder's own
private use, but prohibits displaying or redistributing the market data to
other users. Upstox is therefore not an acceptable feed for a multi-user
public product; use only for private single-user research unless written
permission changes.

No automated scraping or bulk downloading of exchange reports is part of
this acquisition workflow. Do not accept a quote or purchase a data package
until its exact symbol universe, inactive-security coverage, interval,
licence, adjustment semantics, zero-volume policy, price and retention terms
are documented in the quote matrix.


## Original NSE release downloaded and hashed (28 December 2026)

The original NSE Indices release dated 21 February 2025 was downloaded by the
user from the official NSE archive URL and then uploaded into this conversation.
The SHA-256 was independently recomputed from the uploaded PDF bytes and
matched the user's PowerShell output exactly:

`1B3A52ABF5954F4B213F5B555EE8776FF596F0ADDE0612CFDD5409B109195370`

The hash is recorded in every row for this release in the review queue. The
uploaded PDF is 775,528 bytes and its verified SHA-256 is
`1B3A52ABF5954F4B213F5B555EE8776FF596F0ADDE0612CFDD5409B109195370`.
The binary original is not yet committed to this Git repository; the review
queue records `VERIFIED_USER_UPLOAD_NOT_COMMITTED`. The repository's current
GitHub integration supports text-file updates and blob creation, but does not
provide a direct binary-file upload action in this workflow. Do not claim the
PDF is repository-held until it is actually committed and its hash is
recomputed from the committed bytes. Security identity cross-checks and
reconciliation against monthly constituent snapshots remain pending.


## Independent monthly constituent cross-checks: February–March 2025

SEBI monthly bulletin PDFs expose component-stock tables attributed to NSE:
- February 2025: SEBI March 2025 Bulletin, Table 25, "Component Stocks: Nifty 50 Index".
  https://www.sebi.gov.in/sebi_data/commondocs/mar-2025/SEBI_Bulletin_Annexure_Tables_p.pdf
- March 2025: SEBI April 2025 Bulletin, Table 23, "Component Stocks: Nifty 50 Index".
  https://www.sebi.gov.in/sebi_data/commondocs/apr-2025/Annexure%20Tables_April_2025_p.pdf

The web-rendered tables show 50 entries each. February includes BPCL and Britannia; March includes Jio Financial Services and Eternal (formerly Zomato), consistent with the NSE release's NIFTY 50 replacements effective 28 March 2025. These are independent cross-check records, not substitutes for obtaining and hashing the original monthly NSE archive files. Source URLs and acquisition status are tracked in
`historical-universe/evidence/sebi-crosscheck-source-register.csv`.

The original SEBI PDFs have not yet been downloaded into repository evidence storage and no SHA-256 is claimed for them. Do not promote these records to accepted primary monthly snapshots until original bytes are downloaded, hashed, reviewed, and reconciled against the NSE monthly archive and effective-date notices.

## NSE monthly archives downloaded and reviewed (28 December 2026)

The user downloaded and uploaded the official monthly archive ZIPs for February
and March 2025. Both uploaded ZIPs were readable, passed the ZIP integrity
test (no corrupt member), and were independently SHA-256 hashed. Each contains
a NIFTY 50 PDF as well as other index reports. The exact archive and NIFTY 50
PDF hashes, sizes, report dates, and review status are recorded in
`historical-universe/evidence/nse-monthly-archive-source-register.csv`.

The February report is titled "Constituents of NIFTY 50" and is dated
February 28, 2025. It contains 50 constituents, including BPCL and BRITANNIA,
and excludes JIOFIN and ZOMATO.

The March report is dated March 28, 2025. It contains 50 constituents,
including JIOFIN and ZOMATO, and excludes BPCL and BRITANNIA. The constituent
set difference between the two reviewed reports is exactly the four expected
replacements: BPCL and BRITANNIA leave; JIOFIN and ZOMATO enter. This matches
the NSE Indices press release dated February 21, 2025, which states that the
changes are effective March 28, 2025 (close of March 27).

These reports provide primary NSE month-end constituent cross-checks for this
specific transition. They do not by themselves provide a complete historical
membership archive, nor do they resolve every effective-date symbol-to-ISIN
identity requirement. The four event rows remain review-queue records, not
accepted builder input, until security identity evidence is validated and
the original files are preserved in repository evidence storage.

Important storage distinction: the ZIPs and PDFs were verified from user-
uploaded bytes in this session, and their hashes are committed in the text
source register. The binary ZIP/PDF files themselves have not been committed
to GitHub. Do not label them repository-stored or claim the full monthly
snapshot archive is populated. No 5-minute price history was acquired.


## Exchange calendar evidence register

The initial NSE/BSE annual calendar source register is maintained in `historical-universe/evidence/exchange-calendar-source-register.csv`, with methodology and known gaps in `historical-universe/evidence/EXCHANGE_CALENDAR_SOURCE_REGISTER.md`. The reviewed official online records cover NSE Capital Market Equity 2024 and 2025, and BSE Equity 2025. These are research leads only: original bytes have not yet been preserved and hashed, later amendments and special sessions are not exhaustively reconciled, and no year is marked complete. Do not use these entries to unlock historical backtesting.

**Audit and replay enforcement:** `audit_intraday_data.py` and
`backtest_imported_prices.py` validate a supplied calendar's structure but
do not use its unverified holiday or special-session entries to suppress
possible missing-session candidates or alter the replay's session selection.
A historical candle falling on a date listed as closed or special by that
unverified calendar is rejected rather than silently included or skipped.
Reports explicitly keep calendar source authenticity, calendar completeness,
and price-history completeness unverified. Consequently, a weekday listed as
a holiday may still appear as a possible missing session; this is intentional
and conservative, not a claim that the exchange was open. Do not manually
override these gates based only on a provider-exported calendar or a source
register.


## Expanded exchange calendar source research

The historical NSE/BSE calendar register now includes NSE Capital Market annual circulars for 2022–2025, the 2023 NSE Muhurat special-session circular, and BSE annual/master-circular references for 2023–2025 where identified. A material BSE 2023 conflict is recorded: the annual notice reproduction lists Bakri Id on 28 June, while the 30 June Equity Segment Master Circular lists 29 June. This must be resolved from primary notice history; no date is selected. See `historical-universe/evidence/EXCHANGE_CALENDAR_SOURCE_REGISTER.md`. Original bytes and hashes, exhaustive amendments, and independent completeness review remain outstanding; calendar readiness stays false.


Calendar amendment reconciliation update: the 2023 Bakri Id date discrepancy is explained by NSE circular NSE/CMTR/57285 and BSE notice 20230627-2, both dated 27 June 2023, moving the trading holiday from 28 June to 29 June. BSE's 30 June 2023 Equity Segment Master Circular lists the revised date and identifies the BSE change notice. The source register now tracks both amendments; original primary notice bytes and SHA-256 verification remain outstanding. This is not a full-year completeness sign-off.


Calendar source coverage has been extended to 2021: NSE Capital Market Circular NSE/CMTR/46623 (11-Dec-2020) and BSE Notice 20201210-7 (10-Dec-2020) are now listed. BSE primary notice bytes and later amendments/special-session evidence remain pending. See `historical-universe/evidence/EXCHANGE_CALENDAR_SOURCE_REGISTER.csv`.


Further source additions: NSE 2019 annual Capital Market holiday Circular 115/2018 and its Muhurat schedule chain (NSE/CMTR/42403, then revised timings in NSE/CMTR/42483); NSE 2020 Muhurat special-session Circular NSE/CMTR/46230; and BSE 2020 annual holiday Notice 20191211-2. The 2019 Muhurat revision is an explicit supersession example and is recorded as such. Original bytes and hashes remain outstanding.


Calendar scope note: the 2021 NSE Muhurat special-session circular NSE/CMTR/50050 is registered. NSE Clearing 2021 settlement circular NCL/CMPT/46687 and SLBS transaction holiday circular NCL/CMPT/46642 are also registered as separate non-equity-trading calendars; they must not be unioned into exchange equity trading closures. See `historical-universe/evidence/exchange-calendar-source-register.csv` and the scope-separation rules in `EXCHANGE_CALENDAR_SOURCE_REGISTER.md`.


Calendar research extended to 2018: NSE Capital Market Equity annual holiday Circular NSE/CMTR/36475 (Circular 71/2017, dated 12-Dec-2017) has been added to the source register. BSE 2018 coverage, later amendments and special-session timing evidence remain incomplete. See `historical-universe/evidence/exchange-calendar-source-register.csv`.


Additional historical evidence: NSE 2018 annual Capital Market Circular NSE/CMTR/36475 and Muhurat schedule Circular NSE/CMTR/39216; BSE 2019 annual Notice 20181207-13 and additional 29-Apr-2019 Mumbai Lok Sabha election closure Notice 20190325-42. The BSE election notice explicitly partially modifies the annual notice for the Equity segment. Original notice bytes and SHA-256 preservation remain outstanding.

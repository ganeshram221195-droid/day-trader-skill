# Historical index membership evidence workspace

Keep downloaded original NSE Indices ZIP/PDF/CSV documents in a private evidence directory and preserve their original filenames. Do not commit licensed or redistributed source data unless its terms permit it.

Prepare one normalized month-end snapshot per month as `snapshots/YYYY-MM.csv`, using `templates/monthly-snapshot-template.csv`. Every row must be checked against its source report and carry the exact official HTTPS URL, relative `Evidence_File` path to the original downloaded document, and `Verified=true`.

Prepare `changes.csv` using `templates/change-events-template.csv`. Record only effective-dated ADD, REMOVE and RENAME events confirmed by an official NSE Indices announcement or exchange notice, and point `Evidence_File` to the original local notice/PDF. `Effective_Date` is the membership effective date, not the press-release date. `RENAME` must retain the same ISIN; a new legal security identity is a REMOVE plus ADD.

Run the builder from the repository root:

```bash
python3 trader-india/build_historical_universe.py \
  --snapshots-dir trader-india/historical-universe/snapshots \
  --changes-csv trader-india/historical-universe/changes.csv \
  --out trader-india/historical-universe/nifty50-membership.json
```

The builder requires consecutive monthly snapshots and exact reconciliation of every snapshot against the dated event stream. It will not infer event dates from snapshots. The generated JSON includes SHA-256 hashes for normalized inputs and source URL provenance. Historical membership does not guarantee a current Upstox key or historical price availability; those are separate gates.

Official source entry points:
- https://www.niftyindices.com/reports/monthly-reports
- https://www.niftyindices.com/reports/historical-data
- https://www.niftyindices.com/resources/index-rebalancing-schedule
- https://archives.nseindia.com/content/indices/Method_NIFTY_Equity_Indices.pdf

## Original monthly report inventory

Before normalizing a monthly constituent snapshot, record the downloaded
original in `templates/monthly-source-manifest-template.csv`. Maintain one
manifest row per source file and month. Capture the exact report selector/name,
official HTTPS download URL, original filename, UTC download time, byte size,
SHA-256, whether the report actually contains a NIFTY 50 constituent section,
the observed constituent count, format, reviewer and verification status.

Do not assume a ZIP contains NIFTY 50 merely because it is labelled as a
market-capitalisation/weightage report. Inspect the archive contents and record
the actual indices and row counts. Keep the original archive unchanged; derive
normalized CSVs separately. A missing month, missing NIFTY 50 section, or
unexpected constituent count must remain an explicit gap for review, not be
filled from a current constituent list or inferred from adjacent months.

For a reproducible month-end collection, use the historical-data portal's
"Archives of Daily/Monthly Reports" selector and preserve the exact report
download URL returned by the official site. Direct filename patterns found in
community posts are discovery hints only; they are not proof that a file
exists, is official, or covers the requested index/month.

## Current review checkpoint: February–March 2025

The February and March 2025 NIFTY 50 monthly source archives have been inspected
and their uploaded-byte SHA-256 hashes, sizes, PDF hashes and 50-member counts
are recorded in `evidence/nse-monthly-archive-source-register.csv`. The
February-to-March transition is cross-checked against the NSE index-change
release and effective-date circular, with a secondary SEBI constituent-table
cross-check recorded in `evidence/sebi-crosscheck-source-register.csv`.

The four transition rows in `review-queue/nifty50-candidate-events.csv`
currently represent the two removals (BPCL, BRITANNIA) and two additions
(JIOFIN, ZOMATO), effective 2025-03-28. Their symbol/ISIN identities and
effective date have been cross-checked against official NSE/issuer records.
This is a reviewed candidate transition, **not yet a buildable archive**:
the original evidence uploads remain outside the repository, the SEBI PDFs
have not been downloaded and hashed locally, and the normalized monthly
snapshot CSVs plus local evidence-file references have not yet been prepared.
Do not set any archive coverage or membership verification flag to true on
the strength of these review notes alone.

ZOMATO is the historical symbol for the March 2025 membership record. Any
later symbol rename (including the later ETERNAL name) must be represented as
a separately sourced, effective-dated RENAME event with the same ISIN; do not
rewrite the 2025 historical snapshot to the current symbol.

The current source register intentionally says
`USER_UPLOAD_VERIFIED_NOT_COMMITTED`: uploaded source bytes were checked in
the working session, but originals are not committed to Git. Preserve the
originals in the private evidence workspace unless redistribution rights are
confirmed. A source URL, a hash recorded in a register, and a reviewed web
page are not substitutes for the local evidence files required by the builder.


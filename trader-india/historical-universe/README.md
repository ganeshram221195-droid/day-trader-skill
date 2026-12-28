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

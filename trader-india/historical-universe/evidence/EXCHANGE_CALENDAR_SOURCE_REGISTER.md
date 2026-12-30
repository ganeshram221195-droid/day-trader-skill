# Historical NSE/BSE calendar source register

Status: initial official online source references reviewed; no year is certified complete.

This register tracks source documents, not a ready-to-use authoritative calendar. A holiday list alone is insufficient: historical session reconstruction must also capture exchange-specific segment applicability, subsequent amendments, special/shortened sessions, Muhurat timings, unscheduled closures and weekend trading sessions.

## Reviewed official source records

| Exchange / segment | Year | Source | Review status |
|---|---:|---|---|
| NSE Capital Market Equity | 2024 | [NSE Circular 154/2023](https://nsearchives.nseindia.com/content/circulars/CMTR59722.pdf) | Online content reviewed; original bytes/hash pending |
| NSE Capital Market Equity | 2025 | [NSE Circular 170/2024](https://nsearchives.nseindia.com/content/circulars/CMTR65587.pdf) | Online content reviewed; original bytes/hash pending |
| BSE Equity | 2025 | [BSE Equity Segment Master Circular, notice 20250429-51](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=8a7fec3a-95bc-4bd2-82de-76e2a84e2915&id=20250429-51) | Page 38 holiday table reviewed; original bytes/hash pending |

Machine-readable register: `historical-universe/evidence/exchange-calendar-source-register.csv`.

## Evidence handling rules

1. Download each original circular/PDF directly from the exchange and preserve its exact bytes.
2. Record publication date, circular/notice number, exchange, segment, source URL, acquisition timestamp, byte size and SHA-256.
3. Collect later amendments, special-session notices, unscheduled closures and timing updates. A source list is not complete merely because the annual circular is present.
4. Reconcile NSE and BSE independently. Never assume the two exchanges or all segments share identical sessions.
5. Treat weekend special sessions as trading days only when supported by a dated official notice and exact session hours.
6. Keep source authority and completeness false until an independent year-by-year reconciliation is signed off.
7. Preserve an explicit unresolved list for missing years, inaccessible circulars, ambiguous applicability and conflicting notices.

## Known coverage gaps

- No complete annual source set is yet registered for all requested years.
- The 2024 BSE Equity annual notice has not yet been added to this initial register.
- Subsequent amendments and exceptional/special trading sessions have not been exhaustively enumerated for the reviewed years.
- Original bytes have not yet been committed and hashed for the three listed records.
- The Upstox current-year holiday endpoint is not historical source evidence.

## Fail-closed status

All records currently have `Downloaded_Bytes_Preserved=false` and `Completeness_Status=INCOMPLETE...`. Do not convert this register into a calendar JSON marked verified. The backtest calendar gate remains closed.

Register maintenance note: the initial records are discovery-stage references only. CI validates repository behavior, not the authenticity or completeness of external exchange-calendar evidence.

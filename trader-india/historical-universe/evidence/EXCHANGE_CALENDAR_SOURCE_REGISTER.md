# Historical NSE/BSE calendar source register

Status: discovery and initial content-review stage. No calendar year is certified complete.

This register tracks source documents, not a ready-to-use authoritative calendar. A holiday list alone is insufficient: historical session reconstruction must also capture exchange-specific segment applicability, subsequent amendments, special/shortened sessions, Muhurat timings, unscheduled closures and weekend trading sessions.

Machine-readable records: `exchange-calendar-source-register.csv`.

## Current source coverage

| Exchange / segment | Year | Source records identified | Status |
|---|---:|---|---|
| NSE and BSE Equity | 2020 | [NSE Capital Market Budget session Circular 05/2020](https://www.steelcitynettrade.com/Circulars/NSE%20Live%20Trading%20Session%20on%20February%2001%202020.pdf); [BSE Budget session Notice 20200121-47](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20200121-47); [NSE Muhurat Circular 98/2020](https://nsearchives.nseindia.com/content/circulars/CMTR46230.pdf) | Saturday Budget session and Muhurat session identified; BSE Muhurat primary notice reference pending |
| NSE Capital Market Equity | 2018 | [NSE Circular 71/2017](https://nsearchives.nseindia.com/content/circulars/CMTR36475.pdf) | Annual holidays reviewed online; amendments and Muhurat session timings incomplete |
| NSE Capital Market Equity | 2019 | [NSE Circular 115/2018](https://nsearchives.nseindia.com/content/circulars/CMTR39612.pdf); [Muhurat initial schedule 42403](https://nsearchives.nseindia.com/content/circulars/CMTR42403.pdf); [revised schedule 42483](https://nsearchives.nseindia.com/content/circulars/CMTR42483.pdf) | Revised Muhurat timings identified; original bytes pending |
| NSE Capital Market Equity | 2020 | [NSE Circular 98/2020](https://nsearchives.nseindia.com/content/circulars/CMTR46230.pdf) | Special Saturday session schedule identified; original bytes pending |
| BSE Equity / Equity Derivatives / SLB | 2020 | [BSE Notice 20191211-2](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20191211-2) | Annual notice reproduced and reviewed; special-session amendment evidence pending |
| NSE Capital Market Equity | 2021 | [NSE Circular 113/2020](https://archives.nseindia.com/content/circulars/CMTR46623.pdf); [Muhurat Circular 109/2021](https://nsearchives.nseindia.com/content/circulars/CMTR50050.pdf) | Annual holidays and separate 4-Nov-2021 special session identified; amendments and bytes pending |
| NSE Clearing Capital Market Settlement | 2021 | [NCL Circular 394/2020](https://archives.nseindia.com/content/circulars/CMPT46687.pdf) | Settlement-only dates tracked separately; not an exchange trading calendar |
| NSE Clearing SLBS | 2021 | [NCL Circular 088/2020](https://nsearchives.nseindia.com/content/circulars/CMPT46642.pdf) | SLBS transaction holidays tracked separately; not an equity trading calendar |
| BSE Equity / Equity Derivatives / SLB | 2021 | [Notice 20201210-7](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20201210-7) | Notice reference and reproduced content reviewed; primary bytes and later notices pending |
| NSE Capital Market Equity | 2022 | [NSE Circular 117/2021](https://archives.nseindia.com/content/circulars/CMTR50560.pdf) | Annual circular content reviewed online; amendments and special-session evidence incomplete |
| NSE Capital Market Equity | 2023 | [NSE Circular 150/2022](https://nsearchives.nseindia.com/content/circulars/CMTR54757.pdf); [holiday amendment NSE/CMTR/57285](https://nsearchives.nseindia.com/content/circulars/CMTR57285.pdf); [Muhurat Circular 139/2023](https://archives.nseindia.com/content/circulars/CMTR59124.pdf) | Annual date amended from 28-Jun to 29-Jun; one special-session notice identified; primary amendment bytes pending |
| BSE Equity / Equity Derivatives / SLB | 2023 | [Notice 20221208-31](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20221208-31); [change Notice 20230627-2](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20230627-2); [Equity Segment Master Circular 20230630-19](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=cb125690-a0f8-452a-ba6b-86cab98004bc&id=20230630-19) | 28-Jun annual date superseded by 27-Jun amendment to 29-Jun; primary amendment bytes pending |
| BSE Equity / Equity Derivatives / SLB | 2024 | [Notice 20231212-40](https://www.bseindia.com/markets/MarketInfo/DispNewNoticesCirculars.aspx?page=20231212-40) | Official notice reference identified; reproduced content reviewed, primary bytes pending |
| NSE Capital Market Equity | 2024 | [NSE Circular 154/2023](https://nsearchives.nseindia.com/content/circulars/CMTR59722.pdf) | Annual circular content reviewed online; amendments and special sessions incomplete |
| BSE Equity | 2025 | [BSE Equity Segment Master Circular 20250429-51](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=8a7fec3a-95bc-4bd2-82de-76e2a84e2915&id=20250429-51) | Holiday table reviewed; amendments and special sessions incomplete |
| NSE Capital Market Equity | 2025 | [NSE Circular 170/2024](https://nsearchives.nseindia.com/content/circulars/CMTR65587.pdf) | Annual circular content reviewed online; amendments and special sessions incomplete |

## Material discrepancy requiring resolution

For 2023, BSE's annual notice reference 20221208-31 is reproduced as listing Bakri Id on 28-Jun-2023, while the BSE Equity Segment Master Circular dated 30-Jun-2023 lists 29-Jun-2023. The discrepancy is now explained by a later amendment: BSE's master circular index lists Notice 20230627-2, dated 27-Jun-2023, specifically as the change in trading holiday for Equity, Equity Derivatives and SLB; the same master circular's holiday table shows 29-Jun-2023. NSE separately issued Circular NSE/CMTR/57285 on 27-Jun-2023 changing its date to 29-Jun-2023. The initial 28-Jun entries are superseded. The original BSE amendment bytes and original NSE-hosted amendment bytes still need preservation and hash verification, so this resolves the date logic but not the evidence-byte sign-off.

NSE's 2023 Muhurat circular separately specifies a live Sunday session on 12-Nov-2023. This is a special session with its own hours, not a regular weekday session. Preserve the original notice and model the exact session schedule separately.


## Additional closure example

BSE Notice 20190325-42, dated 25-Mar-2019, partially modifies annual Notice 20181207-13 by adding a trading holiday on 29-Apr-2019 for Lok Sabha elections in Mumbai constituencies. This is an exchange/segment-specific additional closure and must not be assumed to apply to NSE or other BSE segments without their own notices.

## Special-session supersession example

NSE's 2019 Muhurat session demonstrates why notice chains matter: Circular NSE/CMTR/42403 dated 15-Oct-2019 set the initial Sunday 27-Oct schedule, and Circular NSE/CMTR/42483 dated 23-Oct-2019 explicitly revised those timings. The revised schedule supersedes the earlier schedule for the affected fields. Keep both documents in the evidence chain; do not overwrite the original notice.

## Calendar scope separation

The register deliberately includes some non-trading calendar documents to document their exclusion from the equity trading calendar. NSE Clearing Capital Market settlement holidays and SLBS transaction holidays are distinct operational calendars. For example, the 2021 settlement list includes 19-Feb, 01-Apr, 13-Apr and 26-May, while the NSE Capital Market Equity holiday circular does not list those as equity trading holidays. Never union settlement or SLBS dates into equity exchange closures.

Muhurat trading is a real special trading session. NSE Circular 109/2021 specifies the 04-Nov-2021 session, including normal market 18:15–19:15 IST; it must be represented with its own date and intraday schedule rather than a normal weekday grid.


## Weekend live-session examples

The 2020 Union Budget produced a live Saturday equity session on 01-Feb-2020. NSE Capital Market Circular NSE/CMTR/43290 and BSE Notice 20200121-47 specify the exchange sessions. This must be represented as a trading session, not a holiday, even though it fell on a Saturday. NSE's separate 2020 Muhurat Circular NSE/CMTR/46230 specifies another Saturday evening session on 14-Nov-2020. BSE Muhurat session details are corroborated by contemporaneous secondary sources, but the exact primary BSE notice reference is still outstanding; do not mark it primary-source verified.

## Evidence handling rules

1. Download each original circular/PDF directly from the exchange and preserve its exact bytes.
2. Record publication date, circular/notice number, exchange, segment, source URL, acquisition timestamp, byte size and SHA-256.
3. Collect later amendments, special-session notices, unscheduled closures and timing updates. A source list is not complete merely because the annual circular is present.
4. Reconcile NSE and BSE independently. Never assume the two exchanges or all segments share identical sessions.
5. Treat weekend special sessions as trading days only when supported by a dated official notice and exact session hours.
6. Keep source authority and completeness false until an independent year-by-year reconciliation is signed off.
7. Preserve an explicit unresolved list for missing years, inaccessible circulars, ambiguous applicability and conflicting notices.
8. Distinguish equity trading holidays from settlement holidays and from holidays for derivatives, currency, debt or other segments.

## Known coverage gaps

- No complete annual source set is yet registered for all requested years; 2021 is only at initial source-identification stage.
- BSE primary notice bytes have not yet been preserved for the 2023 and 2024 annual notices.
- Original bytes have not yet been committed and hashed for the listed records.
- Subsequent amendments and exceptional/special trading sessions have not been exhaustively enumerated for any year.
- The 2023 Bakri Id date change is now reconciled at notice-reference level (28-Jun superseded by 29-Jun); original amendment bytes and hash verification remain pending.
- 2018 has NSE annual source identified, but BSE 2018 primary annual notice and NSE/BSE special-session chains remain incomplete. 2019 has NSE annual and Muhurat sources identified, but BSE 2019 primary annual notice has not yet been located. Years before 2018 remain outside the current register.
- The Upstox current-year holiday endpoint is not historical source evidence.

## Fail-closed status

All records currently have `Downloaded_Bytes_Preserved=false` and incomplete reconciliation status. Do not convert this register into a calendar JSON marked verified. The backtest calendar gate remains closed. CI passing validates repository tests, not the authenticity or completeness of external exchange-calendar evidence.

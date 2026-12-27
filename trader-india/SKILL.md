---
name: trader-india
description: India market conventions and selectable NSE/BSE configuration.
---

# India market foundation

The exchange is a user-selectable setting: `NSE`, `BSE`, or `BOTH`.

- `NSE` scans NSE cash-equity listings only.
- `BSE` scans BSE cash-equity listings only.
- `BOTH` scans both exchanges.
- Each listing must retain its exchange identity. Never merge NSE and BSE OHLCV candles or treat similarly named symbols as the same instrument.
- Where the same company is listed on both exchanges, link listings using a verified ISIN or stable company identifier. Alert grouping may consolidate the company-level notification, but retain the exchange-specific signal, price, volume, and instrument details.
- Yahoo Finance suffixes are provider-specific conventions: `.NS` for NSE and `.BO` for BSE. They are not canonical exchange identifiers. A provider ticker must be explicitly mapped and verified for each listing; do not assume every BSE symbol can be formed by appending `.BO`.
- Regular cash-market hours are 09:15–15:30 Asia/Kolkata. Load each exchange's current official holiday calendar separately.
- Currency is INR. Risk limits must be explicitly configured; null limits mean the system must refuse to generate an order proposal.
- Paper mode is enabled and live trading is disabled. This foundation does not connect to a broker or place orders.

The included symbol examples are illustrative only, not a verified current index or exchange universe.

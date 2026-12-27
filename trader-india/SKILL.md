---
name: trader-india
description: India market conventions and configuration for the NSE adaptation.
---

# Trader India foundation

This folder establishes India-specific market conventions without changing the original US-focused skills.

- Store cash-equity symbols as NSE symbols, for example RELIANCE.
- The Yahoo Finance symbol convention is .NS, for example RELIANCE.NS. Yahoo Finance is unofficial and is not an exchange-authoritative feed.
- Regular NSE cash-market hours are 09:15–15:30 Asia/Kolkata.
- Supply exchange holidays from the current official NSE calendar; do not assume every weekday is a trading day.
- Currency is INR. Risk limits must be explicitly configured; null limits mean the system must refuse to generate an order proposal.
- Paper mode is enabled and live trading is disabled. This foundation does not connect to a broker or place orders.

The sample symbol file is illustrative, not a verified current index constituent list. Refresh it against official index data before use.

# India market data adapter

This page describes the original Yahoo Finance adapter. The India project has
since grown beyond this initial prototype: use the current scanner and
Upstox-specific documentation for the supported workflows.

## Current development and paper-research paths

- `scan_india.py` is the registry-based Yahoo data-availability / ORB
  research scanner. See [SCANNER.md](SCANNER.md) for registry preparation,
  validation rules and commands.
- `upstox_data.py` provides read-only Upstox REST candle retrieval and
  validation. See [UPSTOX_DATA.md](UPSTOX_DATA.md) for token handling,
  instrument-key requirements, collection and scanner commands.
- `scan_upstox.py` integrates the Upstox adapter with the India scanner and
  manual paper trade-plan workflow.
- Historical import, identity, coverage and data-quality gates are documented
  in [UPSTOX_DATA.md](UPSTOX_DATA.md) and
  [HISTORICAL_DATA_ACQUISITION.md](HISTORICAL_DATA_ACQUISITION.md).

## Instrument identity

Keep NSE and BSE listings as separate records, even when they share an ISIN.
Use an explicitly verified provider symbol or broker instrument key from a
current authoritative instrument master. Never infer a BSE symbol by
appending a suffix to an NSE ticker, and never use ticker-name similarity as
proof that two listings are the same security.

## Yahoo Finance adapter

`data.py` is an unofficial, development-only Yahoo Finance adapter. Yahoo
Finance may lag, rate-limit or change its response format. Its data must not
be treated as exchange-authoritative or used to establish provider volume
semantics, tick-size units, historical adjustment policy or production
readiness.

The registry-based Yahoo scanner is invoked from the repository root:

```bash
python3 trader-india/scan_india.py --registry trader/instruments.json \
  --exchange NSE --strategy orb --interval 5m --period 1d
```

Use only verified instrument mappings. The scanner is for manual-review paper
research; it does not place, modify or cancel orders. Do not enable live
trading.

## Upstox read-only adapter

For Upstox setup and supported REST operations, see
[UPSTOX_DATA.md](UPSTOX_DATA.md). Keep the Analytics Token private and outside
Git, configuration files, screenshots, logs and chat. The adapter is
read-only; it has no broker order-management workflow.

## Safety and research limitations

A successful data fetch is not evidence that the data is complete,
exchange-authoritative or suitable for a backtest. Keep unresolved provider
semantics explicitly UNKNOWN and fail closed when required identity,
calendar, coverage, adjustment or tick-size evidence is missing. All India
strategy outputs remain informational manual-review paper plans only.

# India market data adapter

This adapter is an additive India-specific data path; it does not alter the
original US scanner. It supports NSE and BSE listings independently and keeps
each bar tagged with its exchange.

## Instrument registry

Each instrument must include an explicitly verified `provider_symbol`.
Example format (illustrative only):

```json
[
  {"exchange":"NSE","symbol":"RELIANCE","provider_symbol":"RELIANCE.NS","isin":"INE002A01018"},
  {"exchange":"BSE","symbol":"500325","provider_symbol":"500325.BO","isin":"INE002A01018"}
]
```

Do not assume that appending `.BO` to an NSE ticker yields a valid BSE
instrument. Populate mappings from a verified exchange/broker instrument
master before scanning.

## Python use

Run from the repository root:

```python
from trader_india_data import fetch_bars
```

For this initial module, load `trader-india/data.py` as a file module or
place the folder on the import path; the next integration step will provide a
CLI and registry loader.

Yahoo Finance is unofficial and may lag, rate-limit, or change its response.
Use this only for development and paper research, and verify market data with
your broker. No orders are placed.

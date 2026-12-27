# Upstox read-only market data adapter

The India prototype can use Upstox's free Analytics Token for private,
read-only market-data research. The token is valid for one year and cannot
place, modify, or cancel orders. Market-data endpoints do not require a
whitelisted static IP.

## Configure the token

Set the environment variable on your local machine or in Render:

```text
UPSTOX_ANALYTICS_TOKEN=<your-private-analytics-token>
```

Do not put the token in Git, JSON config files, screenshots, logs, or chat.
If it is exposed, revoke it and generate a replacement. Only one Analytics
Token can be active per Upstox account.

## Instrument keys

Use Upstox's current JSON instrument master or Instrument Search API and store
the verified `instrument_key` in each listing record. Cash-equity keys use
`NSE_EQ|...` for NSE and `BSE_EQ|...` for BSE. Do not guess keys from symbols
or ISINs. Keep NSE and BSE listings as separate records even when they share
an ISIN.

Example registry fields:

```json
{
  "exchange": "NSE",
  "symbol": "RELIANCE",
  "isin": "INE002A01018",
  "instrument_key": "NSE_EQ|INE002A01018"
}
```

## Current adapter functions

`trader-india/upstox_data.py` provides:

- `fetch_historical_candles(...)`: V3 historical candles for a date range.
- `fetch_intraday_candles(...)`: V3 current-session candles.
- Exchange/key validation and timestamp/OHLCV validation.
- No order or account-management endpoints.

For 1-15 minute historical intervals, Upstox allows a maximum one-month
range per request. Split longer backtests into month-sized requests and obey
the published rate limits. The current implementation supports 1, 2, 3, 5,
10 and 15 minute intervals; ORB uses 5-minute bars.

## Live feed

The live Market Data Feed V3 uses WebSocket and Protobuf. It is intentionally
not included in this first adapter commit. Before using it for live signals,
we will implement and test the official V3 authorization flow, protobuf
decoder, reconnect/heartbeat handling, subscription limits, and candle
aggregation. Until then, this adapter only fetches REST candles.

## Safety

This adapter is read-only and is intended for the account owner's private
analysis and backtesting. Do not redistribute Upstox market data or expose it
to other users. Live trading and broker order execution remain disabled.

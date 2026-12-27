# India instrument registry and scanner

## Registry

Copy `instruments.example.json` to a private working file such as
`trader/instruments.json`. Maintain one record per exchange listing.
Required fields are `exchange`, `symbol`, and an explicitly verified
`provider_symbol`. Add an ISIN or stable company ID to associate cross-listed
securities. Never use ticker-name similarity as proof that two listings are
the same company.

The two records in the example are format demonstrations only. Verify the
provider mapping and listing status before using them. The Yahoo endpoint is
unofficial; prefer a broker/exchange-authoritative instrument master and data
feed for operational use.

## Run

From the repository root:

```bash
python3 trader-india/scan_india.py --exchange NSE
python3 trader-india/scan_india.py --exchange BSE
python3 trader-india/scan_india.py --exchange BOTH
```

If `--exchange` is omitted, the value in
`trader-india/india_config.example.json` is used. Override the registry with
`--registry PATH`, select a timeframe with `--interval 5m`, and optionally
write the JSON report with `--out trader/india_scan.json`.

This first scanner milestone verifies that selected listings return regular
session bars. It deliberately does not generate trade signals, place orders,
or enable live trading. Paper-only research remains the default.

## Build a registry from official exchange CSV files

Download the current equity-segment securities CSV from the
[NSE securities available for trading page](https://www.nseindia.com/market-data/securities-available-for-trading).
For BSE, obtain the current equity Scrip Master / SCRIP.ZIP through the
[BSE member information resources](https://www.bseindia.com/), then extract
the equity master CSV. The BSE standard master identifies the scrip code,
instrument code, scrip name, ISIN and security type.

Create a provider mapping CSV with exactly these columns:

```csv
exchange,symbol,provider_symbol
NSE,RELIANCE,RELIANCE.NS
BSE,500325,500325.BO
```

The sample mappings above illustrate the format; verify each mapping with
your chosen provider. The loader does not generate or guess BSE tickers.

Build the normalized registry:

```bash
python3 trader-india/universe.py \
  --nse-csv /path/to/NSE_equity.csv \
  --bse-csv /path/to/BSE_equity_master.csv \
  --provider-map-csv /path/to/provider_map.csv \
  --out trader/instruments.json
```

Omit either exchange CSV if you only want one exchange. By default, the NSE
loader keeps the EQ series. BE (trade-to-trade) is excluded from intraday
scanning unless you explicitly pass `--include-trade-to-trade`. Rows without
a provider mapping remain in the registry with `provider_symbol_verified`
false and are skipped by the data scanner.

## Run the ORB candidate scan

```bash
python3 trader-india/scan_india.py --registry trader/instruments.json \
  --exchange NSE --strategy orb --interval 5m --period 1d
python3 trader-india/scan_india.py --registry trader/instruments.json \
  --exchange BSE --strategy orb --interval 5m --period 1d
python3 trader-india/scan_india.py --registry trader/instruments.json \
  --exchange BOTH --strategy orb --interval 5m --period 1d
``

The evaluator uses the first three completed five-minute bars from 09:15
through 09:30 IST as the opening range. A candidate is marked TRIGGERED only
when a later completed five-minute candle closes strictly above that range's
high. An intrabar wick alone is not a trigger. This is an initial deterministic
rule, not a validated profitable strategy. It does not place orders.

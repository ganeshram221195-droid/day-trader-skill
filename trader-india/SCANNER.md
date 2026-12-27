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

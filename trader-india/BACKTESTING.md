# Historical ORB backtesting

Run from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

The reusable engine is `trader-india/backtest_orb.py`. It accepts a list of
completed, timezone-aware OHLCV candles (5-minute candles by default) and
operator-supplied assumptions:

- 15-minute opening range from the first three completed 5-minute bars.
- Long-only entry at the first later completed candle close strictly above the
  opening-range high.
- Stop at the opening-range low; target defaults to 2R.
- Position sizing uses the per-trade risk budget, estimated round-trip costs,
  per-side slippage, capital and optional position-value cap.
- Exit evaluation begins only on the candle after the entry signal candle.
  A candle touching both stop and target exits at the stop (conservative
  stop-first assumption). Trades with no later completed candle are skipped.
- At most one ORB trade per symbol per day; the configured daily trade cap is
  enforced across the input universe. Equal-time candidates are processed in
  deterministic exchange/symbol order.

The result includes each simulated trade, skipped candidates and summary
metrics: win rate, gross/net P&L, profit factor, max drawdown, expectancy,
average R and maximum consecutive losses. Drawdown is measured on the ordered
trade-level realized-equity curve, not intraday mark-to-market equity.

## Important research limits

This module is a deterministic historical simulation, not a live scanner,
broker integration, or profitability claim. It does not place, modify or
cancel orders. Input candles must be complete and correctly adjusted for the
chosen research period. It does not currently model corporate actions,
survivorship bias, market impact, queue position, partial fills, circuit
limits, taxes/fees beyond the supplied estimates, or intrabar price paths.
The stop-first rule is a conservative approximation when both levels trade
inside one candle; the actual sequence is unknowable from OHLC data.

Use verified per-instrument rupee tick sizes. Do not pass Upstox native tick
size values until their unit convention is independently verified. Current
cost and slippage values in the example config are provisional assumptions,
not broker quotes. Split historical data chronologically into development and
untouched out-of-sample periods; do not tune parameters on the test period.
Review paper-trading results before considering any real-money use.

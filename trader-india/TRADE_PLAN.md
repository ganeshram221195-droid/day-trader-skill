# India trade-plan engine

The ORB trade-plan engine converts a completed `TRIGGERED` signal into a
long-only plan. It does not place, modify or cancel orders.

## Current calculation

- Entry: completed breakout candle close, rounded up to the configured tick.
- Stop: opening-range low, rounded down to the configured tick.
- Target: entry plus the configured risk/reward multiple (default 2R).
- Quantity: the lower of the risk-budget quantity and capital/position-cap quantity.
- A plan is rejected if fewer than one share can be funded.

Example from the repository root:

```python
from trader_india_trade_plan import build_orb_trade_plan
```

The script is currently imported by file path in tests; integrate it with the
scanner only after instrument-specific tick sizes, risk limits and cost
estimates are configured and validated.

## Important limitations

The plan reports **gross price risk only**. Brokerage, exchange charges, taxes,
spread, slippage, gaps and partial fills are not included. The breakout close
is a reference price, not a guaranteed manual fill. The default tick size in
the function is a placeholder; verify the current tick size for each listing.
This is a deterministic rule engine, not a trained AI model or a validated
profitable strategy. Keep paper mode enabled and validate with historical
testing and paper trading before considering any real-money use.

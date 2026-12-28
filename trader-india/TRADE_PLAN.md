# India trade-plan engine

The ORB trade-plan engine converts a completed `TRIGGERED` signal into a
long-only plan. It does not place, modify or cancel orders.

## Calculation

- Entry: completed breakout candle close, rounded up to the configured tick.
- Stop: opening-range low, rounded down to the configured tick.
- Target: entry plus the configured risk/reward multiple (default 2R).
- Quantity: the lower of the risk-budget quantity and capital/position-cap quantity.
- A plan is rejected if fewer than one share can be funded.

## Risk and cost model

The engine accepts two operator-supplied estimates:
- `estimated_round_trip_cost_inr`: fixed estimated total costs for entry and exit.
- `slippage_per_share_inr`: estimated slippage per share on each side; the model
  counts it twice for a round trip.

The quantity calculation reserves the fixed cost first, then sizes shares using
price risk plus round-trip slippage. The output separates gross price risk,
estimated costs and total planned loss. It also reports gross and estimated-net
reward/risk ratios.

The example config uses a provisional ₹65 round-trip cost buffer and
₹0.05 per-share slippage per side for NSE equity intraday research. The fixed
buffer is calibrated against an illustrative ₹25,000 buy / ₹25,000 sell Upstox
round trip and is intentionally above the published brokerage-and-statutory
estimate; it is not a dynamic fee calculator or a broker quote. See
`BACKTESTING.md` for the assumptions and published-rate references. The
instrument tick-size map remains empty and must be populated only with verified
rupee tick sizes. Replace the cost and slippage assumptions with current
broker-specific values before relying on the plan. A zero cost input is treated
as an explicit assumption of zero, not as a broker quote.

## Important limitations

Costs and slippage are estimates, not guaranteed charges. Actual gaps, partial
fills and adverse execution can exceed planned loss. The breakout close is a
reference price, not a guaranteed manual fill. Tick size must be verified for
each listing. This deterministic rule engine is not a trained AI model or a
validated profitable strategy. Keep paper mode enabled and validate with
historical testing and paper trading before considering real-money use.

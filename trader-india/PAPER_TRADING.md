# Manual paper-trade ledger

The ledger records fills that **you entered manually**. It is local JSON storage.
It has no broker connection and cannot place, modify, or cancel orders.

## Prepare local files

    cp trader-india/india_config.example.json trader-india/india_config.json

Keep paper set to true and live_trading_enabled set to false. Confirm the
risk_limits values before use. The ledger defaults to
trader-india/paper_ledger.json and is created on the first recorded fill.

## Inspect the daily risk snapshot

    python trader-india/paper_ledger.py snapshot
    python trader-india/paper_ledger.py snapshot --date 2026-12-28

Daily loss is realized net losses plus planned risk reserved by currently open
ledger trades. The trade count includes open and closed trades recorded that day.

## Record a manually entered trade

Save a scanner-generated PLAN_READY / MANUAL_ONLY plan as JSON. Only after
you have manually entered the trade and know the actual fill, run:

    python trader-india/paper_ledger.py open --plan my-plan.json --entry-fill 125.40

The command reads risk_limits from trader-india/india_config.json. It rejects
non-manual plans, plans over the configured per-trade risk, and entries blocked
by the daily trade-count or loss gate. It records the actual entry fill and
prints a trade ID.

## Record a manually entered exit

After you manually exit, use the trade ID printed by open:

    python trader-india/paper_ledger.py close --trade-id YOUR-TRADE-ID --exit-fill 128.10 --estimated-costs 50

Costs are an operator-entered estimate in INR. Realized P&L is calculated as
(exit fill - entry fill) x quantity - estimated costs for this long-only strategy.

## Safety and limitations

- These commands only read/write a local JSON ledger; they never call Upstox.
- Do not record an entry before you have actually placed it manually.
- The ledger is not a broker statement and does not reconcile fills or holdings.
- Back up the ledger; do not edit it while a command is running.
- Planned-risk reservation is an estimate, not a guaranteed maximum loss.

## Monitor open paper trades (read-only)

After manually recording an entry with the `open` command, the monitor can
check the latest Upstox intraday candle against the recorded stop and target:

    python trader-india/monitor_trades.py --interval 1

It reads the local paper ledger and the verified instrument registry, then
reports `IN_RANGE`, `STOP_TOUCHED`, `TARGET_TOUCHED`, or
`BOTH_LEVELS_TOUCHED_AMBIGUOUS`. The last status means one candle's high/low
crossed both levels, so candle data cannot establish which was reached first.

The monitor does not close ledger trades and does not place, modify, or cancel
orders. Verify the live quote and decide/manage any exit manually. It requires
`UPSTOX_ANALYTICS_TOKEN` in the environment and a generated verified registry.

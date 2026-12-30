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
ledger trades. The trade count includes open and closed trades recorded that day. The configured `max_portfolio_exposure_inr` also caps the combined entry value of all currently open paper positions, including positions opened on earlier dates. A stale open trade from a prior date blocks new entries until it is manually reconciled and closed; this strategy is intraday-only. Every ledger record's date and status is validated before daily limits are calculated. Date arguments must be valid ISO calendar dates (`YYYY-MM-DD`); invalid dates are rejected.
Both daily limits must be configured as positive finite values; the maximum trade count must be a positive integer. Invalid settings are rejected rather than treated as unlimited.


## Record a manually entered trade

Save a scanner-generated PLAN_READY / MANUAL_ONLY plan as JSON. Only after
you have manually entered the trade and know the actual fill, run:

    python trader-india/paper_ledger.py open --plan my-plan.json --entry-fill 125.40

The command reads risk_limits from trader-india/india_config.json. It rejects
non-manual plans, plans over the configured per-trade risk, and entries blocked
by the daily trade-count or loss gate. Plan and risk values must be JSON numbers;
numeric strings and booleans are rejected. The planned entry must be a finite
price strictly between the stop-loss and target. A plan must also identify a
valid NSE or BSE listing symbol. The verified ISIN is retained when present so
the monitor can resolve the security independently of a later ticker rename.
It records the actual entry fill and prints a trade ID.

## Record a manually entered exit

After you manually exit, use the trade ID printed by open:

    python trader-india/paper_ledger.py close --trade-id YOUR-TRADE-ID --exit-fill 128.10

By default, the close command deducts the round-trip cost estimate saved with
the opening plan. This prevents a close without an explicit cost argument from
silently recording zero costs. If you have a better actual/updated cost figure,
override the saved estimate with `--estimated-costs 50` (INR). The ledger
records whether the cost came from the opening-plan estimate or a manual
override. Realized P&L is calculated as (exit fill - entry fill) x quantity -
deducted costs for this long-only strategy.

## Safety and limitations

- These commands only read/write a local JSON ledger; they never call Upstox.
- Do not record an entry before you have actually placed it manually.
- The ledger is not a broker statement and does not reconcile fills or holdings.
- Back up the ledger; do not edit it while a command is running. Each record must be an object with a unique non-empty trade ID; duplicate IDs and malformed records are rejected to prevent ambiguous trade updates.
- Exit fills and estimated costs must be finite positive/non-negative numeric values; invalid values are rejected without closing the ledger trade. Daily snapshots also reject malformed statuses, non-finite realized P&L, or invalid open-trade risk values rather than calculating risk from corrupt records. Closing a trade validates its stored entry and whole-share quantity before updating it.
- Planned-risk reservation is an estimate, not a guaranteed maximum loss.

## Review paper-trading performance

Generate a read-only performance report from closed trades in the local ledger:

    python trader-india/paper_analytics.py
    python trader-india/paper_analytics.py --ledger trader-india/paper_ledger.json --out reports/paper-performance.json

The report includes win/loss/breakeven counts, net realized P&L, average win/loss,
profit factor, expectancy, chronological realized-equity drawdown, and breakdowns
by trading day, strategy and symbol. Open trades are counted but excluded from
performance calculations until manually closed in the ledger.

All calculations use manually entered fills and operator-entered estimated
costs. Drawdown is based on cumulative closed-trade P&L, not intraday
mark-to-market equity. Treat the output as a descriptive paper-trading sample,
not a forecast or proof of a durable trading edge. The tool is read-only and
does not contact the broker or send orders.

## Record ORB scanner observations

After an ORB scan has been saved to a JSON report, append its signal
observations to a local JSONL journal:

    python trader-india/scan_upstox.py --registry trader-india/instruments.nifty50.json --config trader-india/india_config.json --exchange NSE --strategy orb --interval 5 --out reports/orb-scan.json --journal trader-india/signal_journal.jsonl

The optional `--journal` flag appends observations automatically after a
successful complete-universe ORB scan. If any symbol returns a data error,
the scanner refuses to journal the partial scan. You can still use the
standalone command below to import a previously saved complete report:

    python trader-india/signal_journal.py --report reports/orb-scan.json

The journal records timestamped ORB observations, including triggered and
no-breakout results, opening-range levels and any generated trade-plan status.
Repeated scans of the same symbol, candle and status are deduplicated. The
journal result reports true duplicate observations separately from records
skipped because a candle timestamp was unavailable. It accepts only paper
reports with live trading disabled and does not place, modify or cancel orders.

The default journal path is `trader-india/signal_journal.jsonl`; it is local
state and is ignored by Git. Back it up privately if you want to retain the
research history. The scanner report itself is saved separately and should
also be kept private if it contains account-specific research.


## Telegram alerts for validated ORB paper signals

The scanner can optionally send Telegram messages for `PLAN_READY` ORB trade
plans. It sends no alert for missing configuration, rejected plans, risk-blocked
plans, or a scan containing data errors. Telegram is notification-only: it does
not place, modify, or cancel orders and does not change the strategy or risk
decision.

1. Create a Telegram bot using Telegram's official `@BotFather` and keep its
   bot token private.
2. Open the bot and send it `/start`. Obtain your private chat ID using a
   trusted Telegram bot/API method. Do not post either value in GitHub or chat.
3. Set the environment variables `TELEGRAM_BOT_TOKEN` and
   `TELEGRAM_CHAT_ID` in the machine/environment running the scanner.
4. Run a complete-universe ORB scan with Telegram enabled:

       python trader-india/scan_upstox.py --registry trader-india/instruments.nifty50.json --config trader-india/india_config.json --exchange NSE --strategy orb --interval 5 --telegram-alerts --out reports/orb-scan.json

The notification deduplication state is stored locally in
`trader-india/alert_state.json` by default (already Git-ignored). Override it
with `--notification-state` if a separate private state file is preferred.
The scanner refuses Telegram alerts when `--limit` is used, when the strategy
is not ORB, or when any symbol has a data error. Delivery errors are reported
separately and do not change scan results or risk decisions.

Messages contain the exchange/symbol, signal time, entry, stop, target,
quantity, capital required, planned loss, risk budget, gross reward/risk and
the deterministic ORB reasons. They are labelled paper/manual-review only.
The signal requires a completed breakout candle to close above session VWAP;
the alert includes the VWAP value supplied by the signal. Telegram delivery is not guaranteed, and
a message is not a fill or an instruction to place an order.

A `PLAN_READY` notification also requires a verified tick size and complete
risk/cost configuration. The example config intentionally has an empty
`instrument_tick_sizes` map, so it will not produce a ready plan until the
operator populates verified values. Keep credentials out of source control.

## Evaluate every recorded ORB signal

Use a private JSON candle dataset containing completed OHLCV bars with
`timestamp`, `exchange`, `symbol`, `open`, `high`, `low`, `close`
and optional `volume` fields. Each timestamp must include its timezone. Duplicate
timestamps for the same exchange and symbol are rejected rather than silently
choosing one candle for outcome evaluation.
The evaluator reads the signal JSONL journal and subsequent candles only:

    python trader-india/evaluate_signal_outcomes.py --journal trader-india/signal_journal.jsonl --candles data/nifty50-5m.json --config trader-india/india_config.json --out reports/orb-signal-outcomes.json

Only symbols with an explicitly configured rupee tick size in
`instrument_tick_sizes` are evaluated. Missing tick sizes are reported as
`CONFIG_REQUIRED`; the evaluator never guesses a tick size from an unverified
provider field.

For a triggered signal, the hypothetical entry is the trigger candle close
rounded up to the configured tick. The stop is the opening-range low rounded
down, and the target uses the selected risk/reward multiple (2R by default).
Only candles strictly later than the signal candle are considered. The first
later candle touching stop or target determines the outcome; if both are
touched in one candle, stop-first is assumed and ambiguity is flagged. If
neither level is touched, the last supplied regular-session candle close is
used only when session coverage can be checked. Collector datasets include
`interval_minutes`; the evaluator carries that metadata through
journal-level evaluation and requires the expected final regular-session
candle (15:30 minus the interval). It also checks every expected
interval candle between the signal and the hypothetical exit, so a missing or
misaligned intraday candle invalidates the outcome instead of being treated as
continuous price history. Otherwise the result is `INCOMPLETE_SESSION_DATA`
and is excluded from performance metrics. A plain
candle array without interval metadata retains legacy behaviour, so its
session completeness cannot be verified automatically. Non-triggered
observations are retained as `NOT_TRIGGERED`.

The report also records maximum favourable/adverse excursion per share,
measured only through the hypothetical exit candle (later candles are excluded
to avoid post-exit look-ahead). Its aggregate performance section includes
wins/losses, win rate, average and total realised R, average MFE/MAE, and
stop/target/session-close exit counts. Non-triggered or unevaluable signals
are excluded from those trade-performance calculations.

These are hypothetical candle-based outcomes, not actual fills: fees,
slippage, liquidity, gaps and intrabar price paths are not inferred. If a
dataset is incomplete, a session-close exit may reflect the last supplied
candle rather than the actual market close; verify dataset coverage before
interpreting results. Keep source candle data and reports private. This
evaluator is research-only and cannot place, modify or cancel orders.

## Generate a local trading journal dashboard

Create a self-contained HTML dashboard from the local paper ledger:

    python trader-india/paper_journal.py
    python trader-india/paper_journal.py --ledger trader-india/paper_ledger.json --out reports/paper-trading-journal.html

Open the generated HTML file in a browser. It shows summary performance,
open paper trades, recent closed trades, and day/strategy/symbol breakdowns.
The report is generated locally and does not send ledger data to a server.
Scanner signals are not yet persisted, so this first dashboard covers ledger
trades and performance only. It is read-only and cannot place or manage orders.

## Monitor open paper trades (read-only)

After manually recording an entry with the `open` command, the monitor can
check the latest Upstox intraday candle against the recorded stop and target:

    python trader-india/monitor_trades.py --interval 1

It reads the local paper ledger and the verified instrument registry, then
reports `IN_RANGE`, `STOP_TOUCHED`, `TARGET_TOUCHED`, or
`BOTH_LEVELS_TOUCHED_AMBIGUOUS`. The last status means one candle's high/low
crossed both levels, so candle data cannot establish which was reached first.

New scanner-generated plans carry the verified security ISIN into
the paper ledger. The monitor resolves those trades against the registry by
exchange and ISIN, so a ticker rename does not silently redirect monitoring
to a different security. Legacy ledger records without an ISIN retain
symbol-based lookup.

The monitor requires continuous candles from the interval containing
the recorded manual entry through the latest returned candle. If the entry
overlap candle is missing or any interval has a gap, it reports an error and
does not issue an `IN_RANGE` result that could conceal an earlier stop/target
touch. It rejects malformed numeric price fields rather than coercing strings.
During regular market hours, the latest candle must not be timestamped in the
future and must have ended no more than two minutes before the monitor check;
otherwise monitoring reports stale data instead of an `IN_RANGE` result.

The monitor does not close ledger trades and does not place, modify, or cancel
orders. Verify the live quote and decide/manage any exit manually. It requires
`UPSTOX_ANALYTICS_TOKEN` in the environment and a generated verified registry.

## Optional Telegram alerts

The monitor prints JSON only. To receive a Telegram message for stop/target
alerts, first create a Telegram bot with BotFather, start a private chat with
that bot, and obtain the chat ID. Keep both values private and set them only
in your local environment:

    export TELEGRAM_BOT_TOKEN="your_bot_token"
    export TELEGRAM_CHAT_ID="your_chat_id"

Run the monitor and save its report, then dispatch notifications:

    python trader-india/monitor_trades.py --interval 1 --out monitor-report.json
    python trader-india/alerts.py --report monitor-report.json

The dispatcher sends only actionable stop/target/ambiguous alerts, not
`IN_RANGE` updates. It deduplicates by trade ID, status and candle timestamp,
so a new candle can produce a fresh alert. Confirmed deliveries are recorded
in the local `trader-india/alert_state.json` file. A failed delivery is not
marked as sent, allowing a retry. Keep this state file private and backed up.

Telegram is an optional third-party delivery channel: message contents include
symbol, trade ID, stop, target and candle range. Do not enable it if you do not
want those details sent to Telegram. Notifications are informational only;
verify the live quote and make any trade decision manually. No orders are sent.

## Run continuous market-hours monitoring

For a bounded polling loop during the configured NSE/BSE cash session, use:

    python trader-india/watch_trades.py --poll-seconds 60 --interval 1

The watcher reads the exchange selection and holiday list from
`trader-india/india_config.json`. It waits through pre-open time, polls only
during regular market hours, and exits after the session or on a configured
non-trading day. Use `--once` to run a single cycle (useful for a manual
check or scheduler). The minimum polling interval is 15 seconds; 60 seconds
is the default to limit REST API load.

Telegram credentials remain optional until an actionable alert is generated.
If Telegram delivery fails or credentials are absent, the watcher reports the
notification error and continues polling; because failed deliveries are not
marked as sent, the next cycle can retry. Keep the terminal/process running
during the session. This is not a guaranteed real-time feed: REST candles can
be delayed, incomplete, unavailable or rate-limited. Verify the live quote and
make all trade decisions and exits manually. No order endpoints are used.


## Collect private historical candles from Upstox

After generating the verified Nifty 50 instrument registry and setting
`UPSTOX_ANALYTICS_TOKEN` locally, collect historical candles for the
signal-outcome evaluator:

    python trader-india/collect_upstox_history.py --registry trader-india/instruments.nifty50.json --config trader-india/india_config.json --exchange NSE --from-date 2026-11-01 --to-date 2026-12-26 --interval 5 --out data/nifty50-5m.json

The collector requires every selected registry row to have a verified
exchange-specific instrument key. It does not require tick-size configuration,
because candle collection is independent of trade-plan sizing. Requests are
split into calendar-month chunks to respect the provider's historical API
range. The collector attaches the registry symbol to each candle, validates
timestamps and OHLCV, removes duplicate symbol/timestamp rows and sorts the
dataset chronologically.

If any symbol/month request fails or returns invalid candles, the command
refuses to save a partial-universe dataset. Use `--limit 2` for a small
connectivity test before requesting the full Nifty 50. The output format is
accepted directly by `evaluate_signal_outcomes.py`.

Historical market data and derived reports should remain private. Keep the
Analytics Token in your local environment only; never commit it or the
collected candle dataset. The collector is read-only and has no order
placement, modification or cancellation functionality.


Analytics integrity checks reject duplicate or missing trade IDs, unsupported statuses, invalid open-trade risk, and closed trades without timezone-aware close timestamps matching their recorded trade date.

## Verify the end-to-end paper workflow

Run the deterministic integration tests for the complete simulated day:

    python -m unittest tests.test_paper_trade_day_integration -v

The test uses synthetic five-minute candles to generate an ORB signal, builds a
risk-checked MANUAL_ONLY plan, records a simulated entry and exit in a temporary
ledger, and verifies the read-only performance report. It also checks that an
oversized actual fill and an entry beyond the daily trade-count limit are
rejected. No broker credentials, network calls or order endpoints are used.


The end-to-end integration suite also exercises competing symbol signals against
aggregate open exposure and carries an open position across a trading-date
boundary. It verifies that closing the earlier position releases exposure for
a later-day entry, while the analytics report keeps closed and open positions
separate by trading date.

The integration suite also mocks the read-only Upstox candle provider and
exercises the scanner's actual ORB orchestration. It verifies that a triggered
signal becomes a manual-only plan when the daily gate is open, and is marked
`RISK_LIMIT_BLOCKED` when the daily gate is closed. The tests use synthetic
candles and make no network requests.

The end-to-end integration suite also checks competing symbol signals, open exposure carried across trading dates, exposure released after a manual close, daily trade-count gating, and that the daily realised-loss gate is evaluated per trading date while the portfolio exposure cap continues to apply across dates.


### Portfolio limits in historical simulation

The historical ORB backtester applies the configured `max_portfolio_exposure_inr` as an additional position-size ceiling, alongside capital and per-position limits. The current portfolio replay is deliberately conservative: it permits only one open portfolio position at a time, so it does not model simultaneous holdings or capital allocation across overlapping positions. It orders competing signals by their actual trigger time and applies daily trade-count and realized-loss gates across symbols. Fractional daily trade limits are rejected.

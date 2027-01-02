#!/usr/bin/env python3
"""Read-only analytics for manually recorded paper trades. No broker execution."""
import argparse
import datetime
import importlib.util
import json
import math
import pathlib
import sys
from collections import defaultdict

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("paper_ledger", HERE / "paper_ledger.py")
ledger_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger_module)


class AnalyticsError(ValueError):
    pass


def _number(value, field, trade_id):
    # Ledger accounting fields must be JSON numbers, not booleans or numeric strings.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnalyticsError("Trade %s has invalid %s" % (trade_id, field))
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise AnalyticsError("Trade %s has invalid %s" % (trade_id, field))
    if not math.isfinite(result):
        raise AnalyticsError("Trade %s has non-finite %s" % (trade_id, field))
    return result


def _closed_trade_rows(ledger):
    try:
        ledger_module.validate_ledger_document(ledger)
    except ledger_module.PaperLedgerError as exc:
        raise AnalyticsError("Invalid paper ledger: %s" % exc)
    rows = []
    seen_ids = set()
    allowed_statuses = {"OPEN", "CLOSED"}
    for trade in ledger["trades"]:
        if not isinstance(trade, dict):
            raise AnalyticsError("Ledger contains a malformed trade record")
        trade_id = trade.get("trade_id")
        if not isinstance(trade_id, str) or not trade_id.strip():
            raise AnalyticsError("Ledger trade has a missing or invalid trade_id")
        if trade_id in seen_ids:
            raise AnalyticsError("Ledger contains duplicate trade ID: %s" % trade_id)
        seen_ids.add(trade_id)
        status = trade.get("status")
        if status not in allowed_statuses:
            raise AnalyticsError("Trade %s has unsupported status" % trade_id)
        date = trade.get("trade_date")
        try:
            parsed_date = datetime.date.fromisoformat(date)
        except (TypeError, ValueError):
            raise AnalyticsError("Trade %s has invalid trade_date" % trade_id)
        if parsed_date.isoformat() != date:
            raise AnalyticsError("Trade %s trade_date must use YYYY-MM-DD" % trade_id)
        if status == "OPEN":
            planned_risk = _number(trade.get("planned_risk_inr"), "planned_risk_inr", trade_id)
            if planned_risk < 0:
                raise AnalyticsError("Trade %s has negative planned_risk_inr" % trade_id)
            continue
        pnl = _number(trade.get("realized_pnl_inr"), "realized_pnl_inr", trade_id)
        closed_at = trade.get("closed_at")
        try:
            parsed_close = datetime.datetime.fromisoformat(closed_at)
        except (TypeError, ValueError):
            raise AnalyticsError("Trade %s has invalid closed_at" % trade_id)
        if parsed_close.tzinfo is None or parsed_close.utcoffset() is None:
            raise AnalyticsError("Trade %s closed_at must include a timezone" % trade_id)
        rows.append({
            "trade_id": trade_id, "trade_date": date, "closed_at": closed_at,
            "exchange": str(trade.get("exchange") or "UNKNOWN"),
            "symbol": str(trade.get("symbol") or "UNKNOWN"),
            "strategy": str(trade.get("strategy") or "UNKNOWN"),
            "pnl": round(pnl, 2),
        })
    rows.sort(key=lambda t: (t["trade_date"], t["closed_at"], t["trade_id"]))
    return rows


def _group_stats(rows):
    values = [r["pnl"] for r in rows]
    wins = [v for v in values if v > 0]
    losses = [v for v in values if v < 0]
    gross_profit = sum(wins)
    gross_loss_total = sum(losses)
    net = sum(values)
    if not all(math.isfinite(value) for value in (
            gross_profit, gross_loss_total, net)):
        raise AnalyticsError(
            "Aggregate paper-trade P&L exceeds the supported numeric range"
        )
    gross_loss = abs(gross_loss_total)
    return {
        "trade_count": len(values),
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": sum(v == 0 for v in values),
        "net_pnl_inr": round(net, 2),
        "win_rate_pct": round(len(wins) / len(values) * 100, 2) if values else 0.0,
        "average_pnl_inr": round(net / len(values), 2) if values else 0.0,
        "average_win_inr": round(gross_profit / len(wins), 2) if wins else 0.0,
        "average_loss_inr": round(-gross_loss / len(losses), 2) if losses else 0.0,
        "gross_profit_inr": round(gross_profit, 2),
        "gross_loss_inr": round(gross_loss, 2),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else "INF"),
        "expectancy_inr": round(net / len(values), 2) if values else 0.0,
    }


def _drawdown(rows):
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for row in rows:
        equity += row["pnl"]
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return round(max_dd, 2)


def build_report(ledger):
    rows = _closed_trade_rows(ledger)
    summary = _group_stats(rows)
    summary["max_drawdown_inr"] = _drawdown(rows)
    summary["open_trade_count"] = sum(
        isinstance(t, dict) and t.get("status") == "OPEN" for t in ledger["trades"]
    )
    summary["closed_trade_count"] = len(rows)
    def grouped(key):
        buckets = defaultdict(list)
        for row in rows:
            buckets[row[key]].append(row)
        return {name: _group_stats(buckets[name]) for name in sorted(buckets)}
    by_day = grouped("trade_date")
    by_strategy = grouped("strategy")
    by_symbol = grouped("symbol")
    return {
        "report_type": "PAPER_TRADE_PERFORMANCE",
        "execution": "READ_ONLY_ANALYTICS",
        "summary": summary,
        "by_day": by_day,
        "by_strategy": by_strategy,
        "by_symbol": by_symbol,
        "methodology": {
            "included": "Closed ledger trades only; realized P&L after operator-entered costs.",
            "excluded": "Open trades are counted but excluded from P&L and drawdown.",
            "drawdown": "Peak-to-trough drawdown on cumulative closed-trade realized P&L, in chronological close order; not intraday mark-to-market drawdown.",
            "profit_factor": "Gross winning P&L divided by absolute gross losing P&L; INF means no recorded losing trades.",
            "expectancy": "Mean realized net P&L per closed trade; historical sample statistic, not a forecast.",
        },
        "warning": "Paper-ledger results depend on manually entered fills and cost estimates. Small samples, selection bias and execution differences can make results misleading; this is not a profitability forecast.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only paper-trade performance analytics")
    parser.add_argument("--ledger", default="trader-india/paper_ledger.json")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        report = build_report(ledger_module.load_ledger(args.ledger))
        rendered = json.dumps(report, indent=2)
        if args.out:
            target = pathlib.Path(args.out)
            source = pathlib.Path(args.ledger)
            if target.resolve() == source.resolve():
                raise AnalyticsError("Output path must differ from ledger input")
            if target.exists() or target.is_symlink():
                raise AnalyticsError("Output path already exists; refusing to overwrite analytics report")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as handle:
                handle.write(rendered + "\n")
        print(rendered)
        return 0
    except (ledger_module.PaperLedgerError, AnalyticsError, OSError) as exc:
        print("paper_analytics.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

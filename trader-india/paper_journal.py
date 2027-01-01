#!/usr/bin/env python3
"""Generate a local, read-only HTML journal from the paper ledger."""
import argparse
import datetime
import html
import importlib.util
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("paper_analytics", HERE / "paper_analytics.py")
analytics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analytics)
ledger_module = analytics.ledger_module


def money(value):
    return "₹{:,.2f}".format(float(value or 0))


def cell(value):
    return html.escape(str(value if value is not None else "N/A"))


def render_dashboard(ledger):
    report = analytics.build_report(ledger)
    summary = report["summary"]
    open_trades = [t for t in ledger["trades"] if isinstance(t, dict) and t.get("status") == "OPEN"]
    closed = [t for t in ledger["trades"] if isinstance(t, dict) and t.get("status") == "CLOSED"]
    closed.sort(key=lambda t: (t.get("closed_at") or "", t.get("trade_id") or ""), reverse=True)

    def trade_table(rows, is_open=False):
        if not rows:
            return '<p class="muted">No records yet.</p>'
        body = []
        for t in rows:
            pnl = "Open" if is_open else money(t.get("realized_pnl_inr", 0))
            status = t.get("status", "N/A")
            body.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                cell(t.get("trade_date")), cell(t.get("symbol")), cell(t.get("strategy")),
                cell(status), cell(pnl)))
        return '<div class="table-wrap"><table><thead><tr><th>Date</th><th>Symbol</th><th>Strategy</th><th>Status</th><th>Net P&amp;L</th></tr></thead><tbody>{}</tbody></table></div>'.format("".join(body))

    def group_table(groups):
        if not groups:
            return '<p class="muted">No closed trades yet.</p>'
        body = []
        for name, stats in groups.items():
            body.append("<tr><td>{}</td><td>{}</td><td>{:.1f}%</td><td>{}</td></tr>".format(
                cell(name), stats["trade_count"], stats["win_rate_pct"], money(stats["net_pnl_inr"])))
        return '<div class="table-wrap"><table><thead><tr><th>Group</th><th>Trades</th><th>Win rate</th><th>Net P&amp;L</th></tr></thead><tbody>{}</tbody></table></div>'.format("".join(body))

    cards = [
        ("Net realized P&amp;L", money(summary["net_pnl_inr"])),
        ("Win rate", "{:.1f}%".format(summary["win_rate_pct"])),
        ("Closed trades", str(summary["closed_trade_count"])),
        ("Open trades", str(summary["open_trade_count"])),
        ("Profit factor", str(summary["profit_factor"] if summary["profit_factor"] is not None else "N/A")),
        ("Max drawdown", money(summary["max_drawdown_inr"])),
        ("Expectancy / trade", money(summary["expectancy_inr"])),
    ]
    card_html = "".join('<div class="card"><div class="muted">{}</div><strong>{}</strong></div>'.format(k, v) for k, v in cards)
    generated = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    warning = cell(report["warning"])
    template = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Trading Journal</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--panel:#151d31;--line:#28344d;--text:#edf2ff;--muted:#9aa8c1;--accent:#82aaff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1100px;margin:auto;padding:28px 18px 50px}h1{font-size:28px;margin:0}h2{font-size:18px;margin:0 0 14px}
header{display:flex;justify-content:space-between;align-items:end;gap:16px;margin-bottom:24px}.muted{color:var(--muted);font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin:18px 0 26px}
.card,section{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px}
.card strong{display:block;font-size:22px;margin-top:5px;overflow-wrap:anywhere}
section{margin:14px 0}.two{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{text-align:left;padding:10px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:600;font-size:12px}
.notice{border-left:3px solid var(--accent);padding:12px 14px;background:#111a2c;border-radius:8px;color:var(--muted);font-size:13px}
@media(max-width:700px){header{display:block}.two{grid-template-columns:1fr}}
</style></head><body><main>
<header><div><h1>Paper Trading Journal</h1><div class="muted">Local report · read-only · no broker connection</div></div><div class="muted">Generated {generated}</div></header>
<div class="grid">{cards}</div>
<div class="two"><section><h2>Open paper trades</h2>{open_table}</section><section><h2>Recent closed trades</h2>{closed_table}</section></div>
<div class="two"><section><h2>Performance by day</h2>{days}</section><section><h2>Performance by strategy</h2>{strategies}</section></div>
<section><h2>Performance by symbol</h2>{symbols}</section>
<p class="notice">{warning} Drawdown is calculated from closed-trade realized P&amp;L, not intraday mark-to-market equity. Scanner signals are not yet persisted, so this journal currently reports ledger trades and performance only.</p>
</main></body></html>"""
    replacements = {
        "{generated}": cell(generated), "{cards}": card_html,
        "{open_table}": trade_table(open_trades, True),
        "{closed_table}": trade_table(closed[:10]),
        "{days}": group_table(report["by_day"]),
        "{strategies}": group_table(report["by_strategy"]),
        "{symbols}": group_table(report["by_symbol"]),
        "{warning}": warning,
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create a local paper-trading journal HTML report")
    parser.add_argument("--ledger", default="trader-india/paper_ledger.json")
    parser.add_argument("--out", default="reports/paper-trading-journal.html")
    args = parser.parse_args(argv)
    try:
        ledger = ledger_module.load_ledger(args.ledger)
        rendered = render_dashboard(ledger)
        target = pathlib.Path(args.out)
        source = pathlib.Path(args.ledger)
        if target.resolve() == source.resolve():
            raise ValueError("Output path must differ from ledger input")
        if target.exists() or target.is_symlink():
            raise FileExistsError("Output path already exists; refusing to overwrite paper journal")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as handle:
            handle.write(rendered + "\n")
        print("Created local paper journal: %s" % target)
        print("Closed trades: %s | Open trades: %s" % (
            analytics.build_report(ledger)["summary"]["closed_trade_count"],
            analytics.build_report(ledger)["summary"]["open_trade_count"]))
        return 0
    except (ledger_module.PaperLedgerError, analytics.AnalyticsError, OSError, ValueError) as exc:
        print("paper_journal.py: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

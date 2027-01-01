import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "paper_journal", ROOT / "trader-india" / "paper_journal.py"
)
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)


class PaperJournalTests(unittest.TestCase):
    def test_empty_ledger_renders_dashboard(self):
        page = journal.render_dashboard({"trades": []})
        self.assertIn("Paper Trading Journal", page)
        self.assertIn("No records yet.", page)
        self.assertIn("No closed trades yet.", page)

    def test_dashboard_shows_open_and_closed_trades(self):
        ledger = {"trades": [
            {"trade_id": "a", "trade_date": "2026-12-28", "closed_at": "2026-12-28T10:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": 120, "symbol": "AAA", "strategy": "ORB"},
            {"trade_id": "b", "trade_date": "2026-12-28", "status": "OPEN",
             "planned_risk_inr": 100, "symbol": "BBB", "strategy": "ORB"},
        ]}
        page = journal.render_dashboard(ledger)
        self.assertIn("AAA", page)
        self.assertIn("BBB", page)
        self.assertIn("₹120.00", page)
        self.assertIn("Open paper trades", page)
        self.assertIn("Recent closed trades", page)

    def test_dashboard_escapes_untrusted_ledger_text(self):
        page = journal.render_dashboard({"trades": [
            {"trade_id": "x", "trade_date": "2026-12-28", "closed_at": "2026-12-28T10:00:00+05:30",
             "status": "CLOSED", "realized_pnl_inr": 10, "symbol": "<script>alert(1)</script>",
             "strategy": "ORB"}
        ]})
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_dashboard_discloses_scanner_signals_not_persisted(self):
        page = journal.render_dashboard({"trades": []})
        self.assertIn("Scanner signals are not yet persisted", page)

    def test_cli_refuses_existing_html_without_overwriting_it(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            output = pathlib.Path(directory) / "journal.html"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            output.write_text("previous journal\\n", encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = journal.main(["--ledger", str(ledger), "--out", str(output)])
            self.assertEqual(code, 1)
            self.assertIn("refusing to overwrite paper journal", stderr.getvalue())
            self.assertEqual(output.read_text(encoding="utf-8"), "previous journal\\n")

    def test_cli_rejects_output_path_equal_to_ledger(self):
        import contextlib
        import io
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / "ledger.json"
            ledger.write_text(json.dumps({"trades": []}), encoding="utf-8")
            original = ledger.read_text(encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = journal.main(["--ledger", str(ledger), "--out", str(ledger)])
            self.assertEqual(code, 1)
            self.assertIn("must differ from ledger input", stderr.getvalue())
            self.assertEqual(ledger.read_text(encoding="utf-8"), original)

if __name__ == "__main__":
    unittest.main()

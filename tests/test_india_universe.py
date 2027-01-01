import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("india_universe", ROOT / "trader-india" / "universe.py")
universe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(universe)


class IndiaUniverseTests(unittest.TestCase):
    def test_nse_equity_series_only_by_default(self):
        content = "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\nAAA,Alpha Ltd,EQ,INE123A01016\nBBB,Beta Ltd,BE,INE123A01024\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", encoding="utf-8", delete=False) as f:
            f.write(content)
            path = f.name
        try:
            rows = universe.load_exchange_master(path, "NSE")
            self.assertEqual([r["symbol"] for r in rows], ["AAA"])
            self.assertFalse(rows[0]["provider_symbol_verified"])
        finally:
            pathlib.Path(path).unlink()

    def test_bse_master_maps_code_and_isin(self):
        content = "Scrip Code,Instrument Code,Group Name,Scrip Name,ISIN CODE,Security Type Flag\n500001,ALPHA,A,Alpha Ltd,INE123A01016,EQ\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", encoding="utf-8", delete=False) as f:
            f.write(content)
            path = f.name
        try:
            rows = universe.load_exchange_master(path, "BSE")
            self.assertEqual(rows[0]["symbol"], "500001")
            self.assertEqual(rows[0]["isin"], "INE123A01016")
        finally:
            pathlib.Path(path).unlink()

    def test_explicit_provider_map_only(self):
        master = "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\nAAA,Alpha Ltd,EQ,INE123A01016\n"
        mapping = "exchange,symbol,provider_symbol,instrument_key\nNSE,AAA,AAA.NS,NSE_EQ|INE123A01016\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", encoding="utf-8", delete=False) as f:
            f.write(master); mpath = f.name
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", encoding="utf-8", delete=False) as f:
            f.write(mapping); ppath = f.name
        try:
            rows = universe.load_exchange_master(mpath, "NSE", universe.load_provider_map(ppath))
            self.assertEqual(rows[0]["provider_symbol"], "AAA.NS")
            self.assertTrue(rows[0]["provider_symbol_verified"])
            self.assertEqual(rows[0]["instrument_key"], "NSE_EQ|INE123A01016")
            self.assertTrue(rows[0]["instrument_key_verified"])
        finally:
            pathlib.Path(mpath).unlink(); pathlib.Path(ppath).unlink()


    def test_cli_refuses_to_overwrite_existing_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            master = pathlib.Path(tmp) / "master.csv"
            output = pathlib.Path(tmp) / "registry.json"
            master.write_text(
                "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\\nAAA,Alpha Ltd,EQ,INE123A01016\\n",
                encoding="utf-8",
            )
            output.write_text("preserve-me", encoding="utf-8")
            code = universe.main(["--nse-csv", str(master), "--out", str(output)])
            self.assertEqual(code, 1)
            self.assertEqual(output.read_text(encoding="utf-8"), "preserve-me")

    def test_cli_rejects_output_path_equal_to_exchange_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            master = pathlib.Path(tmp) / "master.csv"
            original = (
                "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\\nAAA,Alpha Ltd,EQ,INE123A01016\\n"
            )
            master.write_text(original, encoding="utf-8")
            code = universe.main(["--nse-csv", str(master), "--out", str(master)])
            self.assertEqual(code, 1)
            self.assertEqual(master.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()

"""Verified listing can be retried without inventing a financials document."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
import build_financials as finance


class IssuerCoverage(unittest.TestCase):
    def test_verified_prospectus_only_prioritizes_exact_active_issuer(self):
        universe = {"generatedAt": "2026-12-17T04:00:00Z", "fields": ["symbol", "name"], "markets": {
            "US": {"scope": "full", "asOf": "2026-12-16", "rows": [["ANT", "Anthropic, PBC"]]}
        }}
        self.assertEqual(finance.witnessed_listings(universe), {"ANT": "0002130357"})
        self.assertEqual(finance.supplement_witnessed_ciks({"AAPL": "0000320193"}, universe),
                         {"AAPL": "0000320193", "ANT": "0002130357"})
        self.assertNotIn("ANT", finance.supplement_witnessed_ciks({"ANT": "0000000001"}, universe))
        with TemporaryDirectory() as tmp:
            report = Path(tmp)
            (report / "universe.json").write_text(json.dumps(universe))
            self.assertIn("ANT", finance.collect_symbols(report, report))
            self.assertFalse((report / "financials" / "ANT.json").exists())
        market = universe["markets"]["US"]
        market["rows"].append(["ANT", "Unrelated Acquirer"])
        self.assertEqual(finance.witnessed_listings(universe), {})
        market["rows"] = [["ANT", "Anthropic PBC"]]
        market["asOf"] = date(2026, 11, 17).isoformat()
        self.assertEqual(finance.witnessed_listings(universe), {})

    def test_etf_never_becomes_a_financial_statement_key(self):
        self.assertIsNone(finance.financials_key("0050.TW"))
        self.assertIsNone(finance.financials_key("00679B.TWO"))
        self.assertEqual(finance.financials_key("2330.TW"), "2330.TW")


if __name__ == "__main__":
    unittest.main()

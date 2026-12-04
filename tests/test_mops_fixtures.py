"""Offline regression tests using complete MOPS t163sb04 responses."""
import gzip
import hashlib
import json
import sys
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = str(ROOT / "atlas" / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import build_fundamentals_tw as tw  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "mops"


class _TableBalance(HTMLParser):
    def __init__(self):
        super().__init__()
        self.count = self.depth = self.minimum_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.count += 1
            self.depth += 1

    def handle_endtag(self, tag):
        if tag == "table":
            self.depth -= 1
            self.minimum_depth = min(self.minimum_depth, self.depth)


class MopsFixturesTest(unittest.TestCase):
    def test_parse_verified_responses(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
        captures = manifest["fixtures"]
        self.assertTrue(captures, "at least one complete MOPS response is required")
        self.assertEqual({p.name for p in FIXTURES.glob("*.html.gz")}, set(captures))
        for filename, expected in captures.items():
            with self.subTest(filename=filename):
                raw = gzip.decompress((FIXTURES / filename).read_bytes())
                self.assertEqual(len(raw), expected["bytes_uncompressed"])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), expected["sha256"])
                text = tw.decode(raw)
                self.assertTrue(text.rstrip().lower().endswith("</html>"))
                balance = _TableBalance()
                balance.feed(text)
                balance.close()
                self.assertEqual(balance.minimum_depth, 0)
                self.assertEqual(balance.depth, 0)
                self.assertEqual(balance.count, expected["table_count"])
                result = tw.parse_mops(text)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(len(result["entries"]), expected["company_count"])
                self.assertEqual(result["tables"], len(expected["report_tables"]))
                self.assertEqual(result["kinds"], Counter(expected["parser_kinds"]))
                company_tables, raw_codes = tw.mops_company_tables(text, 0)
                self.assertEqual(set(result["entries"]), raw_codes)
                for (header, _rows), table in zip(company_tables, expected["report_tables"], strict=True):
                    self.assertEqual([tw.normalise(cell) for cell in header], table["headers"])
                    code = table["example_company"]
                    if code:
                        self.assertIn(code, result["entries"])
                        self.assertIn(code, expected["spot_checks"])
                for code, spot in expected["spot_checks"].items():
                    with self.subTest(code=code):
                        row = result["entries"][code]
                        self.assertEqual(row[0], spot["revenue"])
                        self.assertEqual(row[1], spot["basic_eps"])
                        if spot.get("parent_net_income_column"):
                            income = spot["parent_net_income"]
                            if income is None:
                                income = spot["fallback_total_net_income"]
                            self.assertEqual(row[2], income)


if __name__ == "__main__":
    unittest.main()

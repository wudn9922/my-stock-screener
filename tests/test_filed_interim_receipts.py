import json
import shutil
import sys
import tempfile
import unittest
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas/scripts"), str(ROOT / "scripts")]

import build_financials as fin  # noqa: E402
import fill_foreign_release_quarters as lane  # noqa: E402
import filed_interim_receipts as receipts  # noqa: E402

NOW = datetime(2027, 1, 3, 9, tzinfo=UTC)


def issuer(entry):
    """A foreign annual reporter on the entry's own currency, taxonomy and filed year ends."""
    return {"symbol": "TEST", "market": "US", "currency": entry["currency"], "foreignReporter": True,
            "secBasis": entry["taxonomy"], "annual": {"end": entry["annual"][-2:], "fy": [int(day[:4]) for day in entry["annual"][-2:]],
                                                      "src": ["sec", "sec"], "values": {"revenue": [None, None]}},
            "quarterly": {"end": [], "fy": [], "fq": [], "src": [], "values": {}}}


class FiledInterimReceiptsTest(unittest.TestCase):
    def setUp(self):
        original = receipts.standard_of
        receipts.standard_of = lambda document: document.get("secBasis") or original(document)
        self.addCleanup(setattr, receipts, "standard_of", original)

    def rows(self, document):
        half = document["halfYear"]
        return {end: {name: column[i] for name, column in half["values"].items() if column[i] is not None}
                for i, end in enumerate(half["end"])}

    def test_known_half_years_come_back_with_both_filings(self):
        book = receipts.book()["companies"]
        expected = {"BHP": ("2025-12-31", 27_902_000_000, 5_640_000_000), "BTI": ("2025-06-30", 12_069_000_000, 4_512_000_000),
                    "RELX": ("2026-06-30", 4_871_000_000, 1_173_000_000), "CCEP": ("2026-07-03", 10_724_000_000, 967_000_000)}
        for key, (end, revenue, income) in expected.items():
            document = receipts.filled(issuer(book[key]), book[key], "2027-01-03")
            row = self.rows(document)[end]
            self.assertEqual((row["revenue"], row["netIncome"]), (revenue, income), key)
            proof = document["halfYear"]["filedInterim"][document["halfYear"]["end"].index(end)]["revenue"]
            self.assertNotEqual(proof["accession"], proof["comparison"]["accession"])

    def test_every_company_still_passes_the_current_rules(self):
        for key, entry in receipts.book()["companies"].items():
            document = receipts.filled(issuer(entry), entry, "2027-01-03")
            self.assertIsNotNone(document, key)
            self.assertIsNone(receipts.filled(document, entry, "2027-01-03"), key)  # nothing left to add

    def test_changed_currency_or_conflicting_figures_are_left_alone(self):
        entry = receipts.book()["companies"]["BHP"]
        self.assertIsNone(receipts.filled({**issuer(entry), "currency": "AUD"}, entry, "2027-01-03"))
        document = receipts.filled(issuer(entry), entry, "2027-01-03")
        half = document["halfYear"]
        half["values"]["revenue"][-1] += 1
        half["values"]["netIncome"][-1] = None
        self.assertIsNone(receipts.filled(deepcopy(document), entry, "2027-01-03"))

    def test_apply_writes_only_tracked_companies_and_only_once(self):
        source = ROOT / "docs/report/financials/BHP.json"
        if not source.exists():
            self.skipTest("statement records are not in this checkout")
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out)
        document = json.loads(source.read_text())
        document.pop("halfYear", None)
        (out / "BHP.json").write_text(json.dumps(document))
        (out / "index.json").write_text(json.dumps({"items": {}, fin.FOREIGN_COVERAGE_KEY: {"files": {"BHP": {"state": "foreign"}}}}))
        self.assertEqual(receipts.apply(out, NOW, lane.store), ["BHP"])
        written = (out / "BHP.json").read_bytes()
        self.assertEqual(receipts.apply(out, NOW, lane.store), [])
        self.assertEqual((out / "BHP.json").read_bytes(), written)


if __name__ == "__main__":
    unittest.main()

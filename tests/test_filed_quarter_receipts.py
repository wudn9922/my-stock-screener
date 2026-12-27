"""Quarters proven by hand from the original documents: they fill holes, and only the holes they were proven for."""
import json
import sys
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "atlas/scripts"), str(ROOT / "tests")]
import filed_quarter_receipts as receipts
import filed_quarter_recovery as recovery
import filed_quarter_sources as src
import refresh_filed_quarters as job
from test_filed_quarter_recovery import CIK, doc

END = "2017-03-31"


def old_doc():
    return {**json.loads(json.dumps(doc()).replace("2025", "2016").replace("2026", "2017")), "symbol": "TEST"}


def proof(document, **changes):
    row = {"symbol": "TEST", "end": END, "fy": 2017, "fq": 1, "values": {"revenue": 700, "netIncome": 90, "epsDiluted": .5},
           "receipt": {"cik": CIK, "method": "printed-quarter", "end": END}, "epsBasis": receipts.eps_basis(document, END)}
    return {**row, **changes}


class Receipts(unittest.TestCase):
    def cell(self, document, name):
        series = document["quarterly"]
        return series["values"][name][series["end"].index(END)]

    def test_fills_the_hole_once_and_changes_no_stored_cell(self):
        d = old_doc()
        before = deepcopy(d)
        self.assertEqual(receipts.apply(d, [proof(d)], CIK), [END])
        self.assertEqual((self.cell(d, "revenue"), self.cell(d, "epsDiluted")), (700, .5))
        self.assertEqual(recovery.holes(d), [])
        i = d["quarterly"]["end"].index(END)
        for name, column in before["quarterly"]["values"].items():
            kept = list(d["quarterly"]["values"][name])
            del kept[i]
            self.assertEqual(kept, column)
        again = deepcopy(d)
        self.assertEqual(receipts.apply(d, [proof(before)], CIK), [])
        self.assertEqual(d, again)

    def test_another_company_quarter_or_refuted_amount_is_left_alone(self):
        d = old_doc()
        for changes in ({"receipt": {"cik": CIK + 1}}, {"fq": 2}, {"end": "2016-12-31"}, {"end": "2017-01-31"},
                        {"values": {"epsDiluted": .5}}):
            with self.subTest(changes=changes):
                before = deepcopy(d)
                self.assertEqual(receipts.apply(d, [proof(d, **changes)], CIK), [])
                self.assertEqual(d, before)
        d.setdefault("quality", {})["revisions"] = [{"kind": "filed-revenue", "period": "quarterly", "end": END,
                                                     "field": "revenue", "old": 700, "new": None}]
        self.assertEqual(receipts.apply(d, [proof(d)], CIK), [END])
        self.assertIsNone(self.cell(d, "revenue"))
        self.assertEqual(self.cell(d, "netIncome"), 90)

    def test_eps_of_another_split_basis_is_not_mixed_in(self):
        d = old_doc()
        row = proof(d)
        column = d["quarterly"]["values"].setdefault("epsDiluted", [None] * len(d["quarterly"]["end"]))
        column[0] = (column[0] or 1) / 4
        self.assertEqual(receipts.apply(d, [row], CIK), [END])
        self.assertIsNone(self.cell(d, "epsDiluted"))
        self.assertEqual(self.cell(d, "revenue"), 700)

    def test_scheduled_lane_applies_receipts_and_does_not_ask_again(self):
        d = old_doc()
        target = "q:2016-12-31/2017-06-30"
        for book, left, filled in (({"rows": [proof(d)], "checked": {}}, {}, 1),
                                   ({"rows": [], "checked": {"TEST|" + target: "year-recast"}}, {"year-recast": [target]}, 0)):
            with self.subTest(filled=filled), TemporaryDirectory() as name:
                root = Path(name)
                (root / "TEST.json").write_text(json.dumps(d))
                (root / "index.json").write_text(json.dumps(
                    {"usSecGaps": {"items": {"TEST": {"gaps": {"filing-list-pending": [target]}}}}}))
                source = job.Source(fetch=lambda *_, **__: self.fail("nothing to ask SEC for"),
                                    user_agent="Test owner@example.org", sleep=lambda _: None, clock=lambda: 0)

                class Archive:
                    def member(self, *_):
                        return b"{}"

                    def company_facts(self, _):
                        return {"cik": CIK, "facts": {}}

                    names = {}
                ledger = receipts.ledger
                receipts.ledger = lambda book=book: {"checkedOn": "2026-12-27", **book}
                try:
                    result = job.run(root, Archive(), {"TEST": CIK}, source, date(2026, 12, 28))
                finally:
                    receipts.ledger = ledger
                self.assertEqual(result["receiptQuarters"], filled)
                gaps = json.loads((root / "index.json").read_bytes())["usSecGaps"]["items"]["TEST"]["gaps"]
                self.assertEqual(gaps, left)

    def test_every_published_receipt_names_its_document(self):
        book = receipts.ledger()
        self.assertEqual(len({(r["symbol"], r["end"]) for r in book["rows"]}), len(book["rows"]))
        for row in book["rows"]:
            with self.subTest(symbol=row["symbol"], end=row["end"]):
                proof = row["receipt"]
                self.assertTrue(src.ACCESSION.fullmatch(proof["accession"]))
                self.assertTrue(proof["source"].startswith("https://www.sec.gov/Archives/edgar/data/"))
                self.assertIn(proof["accession"].replace("-", ""), proof["source"])
                self.assertTrue({"revenue", "netIncome"} & row["values"].keys())
                if proof["method"] == "printed-quarter":
                    self.assertEqual(proof["printed"].keys(), row["values"].keys())


if __name__ == "__main__":
    unittest.main()

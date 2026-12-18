"""Offline bank interest regression tests, including AXP's Q2 2024 10-Q."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import _test_paths  # noqa: F401
import backfill_sec_operating_interest as bank

TODAY = date(2026, 12, 15)
CIK = "0000004962"
ACC = "0000004962-24-000052"


class OperatingInterestTests(unittest.TestCase):
    def setUp(self):
        row = dict(start="2024-04-01", end="2024-06-30", filed="2024-07-19", accn=ACC,
                   form="10-Q", fy=2024, fp="Q2")
        self.gaap = {k: {"units": {"USD": [dict(row, val=v * 1_000_000)]}} for k, v in {
            bank.GROSS: 2064, bank.NET: 3730, bank.INCOME[1]: 5794,
            "NetIncomeLoss": 3015, bank.DEPOSITS: 1425, bank.LONG: 639,
        }.items()}
        self.facts = dict(cik=4962, facts={"us-gaap": self.gaap})
        self.q = dict(end=[row["end"]], fy=[2024], fq=[2], src=["sec"],
                      values=dict(interestExpense=[None], netIncome=[3015000000]))
        self.doc = dict(symbol="AXP", market="US", currency="USD", quality={}, fyEndMonth=12, quarterly=self.q)

    def hits(self, today=TODAY):
        return list(bank.candidates(self.doc, self.facts, today))

    def test_actual_gross_only(self):
        kind, i, proof = self.hits()[0]
        self.assertEqual((kind, i, proof["accession"]), ("quarterly", 0, ACC))
        self.assertEqual(proof["facts"][bank.GROSS], 2064000000)
        self.assertFalse(self.hits(date(2024, 7, 18)))
        for key in list(self.gaap):
            with self.subTest(missing=key):
                item = self.gaap.pop(key)
                self.assertFalse(self.hits())
                self.gaap[key] = item
        for tag in ("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseOther", bank.INCOME[0]):
            with self.subTest(extra=tag):
                self.gaap[tag] = self.gaap[bank.GROSS]
                self.assertFalse(self.hits())
                del self.gaap[tag]

    def test_same_accession_currency_duration_and_versions(self):
        for key, value in (("start", "2024-01-01"), ("start", "2024-04-02"), ("form", "10-K"),
                           ("fp", "Q1"), ("fy", 2023), ("filed", "2024-07-20"),
                           ("accn", "0000004962-24-000053"), ("accn", "bad"), ("val", -1)):
            with self.subTest(key=key, value=value):
                rows = self.gaap[bank.GROSS]["units"]["USD"]
                original = rows[0]
                rows[0] = dict(original, **{key: value})
                self.assertFalse(self.hits())
                rows[0] = original
        rows.append(dict(original, form="10-Q/A", filed="2024-08-01", val=2000000000))
        self.assertFalse(self.hits())
        self.assertTrue(self.hits(date(2024, 7, 31)))
        rows.pop()
        self.gaap[bank.GROSS]["units"] = {"TWD": rows}
        self.assertFalse(self.hits())

    def test_disagreement_and_protected_rows(self):
        for tag in self.gaap:
            with self.subTest(disagreement=tag):
                row = self.gaap[tag]["units"]["USD"][0]
                row["val"] += 1
                self.assertFalse(self.hits())
                row["val"] -= 1
        for key, value in (("src", "yahoo"), ("fq", 4), ("secEnd", "2024-06-29"),
                           ("fieldSrc", {"interestExpense": "yahoo"}), ("fieldSrc", {"netIncome": "yahoo"}),
                           ("secFillSources", {"epsBasic": {}}), ("secRestatementIssues", ["issue"]),
                           ("secKeepAsReported", True)):
            with self.subTest(key=key):
                old = deepcopy(self.q)
                self.q[key] = [value]
                self.assertFalse(self.hits())
                self.q.clear()
                self.q.update(old)

    def test_identity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "financials").mkdir()
            (root / "fundamentals").mkdir()
            path = root / "financials/AXP.json"
            path.write_text(json.dumps(self.doc))
            cache = root / f"{CIK}.json"
            cache.write_text(json.dumps(self.facts))
            entry = dict(cik=CIK, screeningStatus="operating_candidate",
                         screeningEvidence=dict(cik=CIK, submissionsTickers=["AXP"]))
            progress = dict(symbols={"AXP": entry}, issuers={CIK: dict(symbols=["AXP"])}, tickerMap={"AXP": CIK})

            def scan():
                (root / "fundamentals/us-market-progress.json").write_text(json.dumps(progress))
                return list(bank.scan(root, root, TODAY))

            self.assertEqual(len(scan()), 1)
            for key, value in (("adrRatio", {"epsFactor": 2}), ("currency", "TWD"),
                               ("market", "TW"), ("symbol", "AXP-P")):
                path.write_text(json.dumps(dict(self.doc, **{key: value})))
                self.assertFalse(scan())
            path.write_text(json.dumps(self.doc))
            cache.write_text(json.dumps(dict(self.facts, cik=1)))
            with self.assertRaises(ValueError):
                scan()
            cache.write_text(json.dumps(self.facts))
            progress["issuers"][CIK]["symbols"].append("AXP-B")
            self.assertFalse(scan())
            progress["issuers"][CIK]["symbols"].pop()
            entry["screeningEvidence"]["submissionsTickers"] = ["AXP-P"]
            self.assertFalse(scan())

    def test_null_only_global_and_issuer_controls(self):
        proof = self.hits()[0][2]
        gross = proof["facts"][bank.GROSS]

        def issuer(n, cik):
            block = dict(end=list(range(n + 1)), values=dict(interestExpense=[None] + [gross] * n))
            doc = dict(quarterly=block, annual=dict(values=dict(interestExpense=[None])))
            hits = [("quarterly", i, proof) for i in range(n + 1)] + [("annual", 0, proof)]
            return Path(cik), doc, cik, hits

        target = issuer(3, CIK)
        before = deepcopy(target)
        self.assertFalse(list(bank.plan([target, issuer(16, "1")])))
        results = list(bank.plan([target, issuer(17, "1")]))
        self.assertEqual(target, before)
        updated = results[0][2]
        self.assertEqual(updated["annual"], target[1]["annual"])
        self.assertEqual(updated["quarterly"]["values"]["interestExpense"], [gross] * 4)
        self.assertIn(ACC, updated["quarterly"]["secFillSources"][0][bank.FIELD]["url"])
        self.assertEqual(len(results[0][3]), 1)
        self.assertEqual(len(list(bank.plan([issuer(2, CIK), issuer(18, "1")]))), 1)
        target[1]["annual"]["values"]["interestExpense"] = [0]
        self.assertFalse(list(bank.plan([target, issuer(17, "1")])))
        self.assertEqual(len(list(bank.plan([target, issuer(200, "1")]))), 1)

"""Offline SEC history regression tests."""
from copy import deepcopy
from datetime import date
import unittest

import _test_paths  # noqa: F401
import backfill_sec_history as history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(start="2015-01-01", end="2015-03-31", val=1, filed="2015-05-01",
                        form="10-Q", fp="Q1", accn="0001061219-15-000001")
        self.gaap = {}
        for tag, val in [(history.LP, 1), (history.INCOME, 100), (history.SHARES, 100), (history.INTEREST, 7)]:
            self.gaap[tag] = {"units": {history.UNITS[tag]: [dict(self.row, val=val)]}}
        self.doc = {"quarterly": dict(end=[self.row["end"]], src=["sec"], fq=[1], fy=[2015],
                                      values=dict(epsBasic=[None], epsDiluted=[None], dilutedShares=[100],
                                                  netIncome=[100], interestExpense=[None]))}

    def hits(self):
        return list(history.candidates(self.doc, {"facts": {"us-gaap": self.gaap}}, date(2016, 1, 1)))

    def tags(self):
        return {hit[2] for hit in self.hits()}

    def test_no_estimates_or_split_or_q4(self):
        self.assertEqual(self.tags(), {history.INTEREST, history.LP})
        self.doc["split"] = {"events": [["2016-01-01", 2]]}
        self.assertNotIn(history.LP, self.tags())
        del self.doc["split"]
        self.doc["quarterly"]["fq"][0] = 4
        self.assertNotIn(history.LP, self.tags())

    def test_mismatches(self):
        for field, value in [("dilutedShares", 104), ("netIncome", 99)]:
            self.doc["quarterly"]["values"][field][0] = value
            self.assertNotIn(history.LP, self.tags())
            self.doc["quarterly"]["values"][field][0] = 100
        rows = self.gaap[history.LP]["units"][history.UNITS[history.LP]]
        rows[0]["val"] = 1.04
        self.assertNotIn(history.LP, self.tags())
        rows.append(self.row)
        self.assertNotIn(history.LP, self.tags())
        rows.pop(0)
        self.row["accn"] = "0001061219-15-000002"
        self.assertNotIn(history.LP, self.tags())
        self.row["filed"] = "2016-02-01"
        self.assertNotIn(history.LP, self.tags())

    def test_backtest_gate(self):
        self.assertEqual(history.trusted({history.LP: dict(match=20, different=0),
                                          history.NONOP: dict(match=100, different=0),
                                          history.INTEREST: dict(match=99, different=1),
                                          history.BASIC: dict(match=19, different=0)}), {history.LP})

    def test_null_only_receipts_and_controls(self):
        block = self.doc["quarterly"]
        hits = self.hits()
        for key in ("end", "src", "fy", "fq"):
            block[key] *= 21
        for column in block["values"].values():
            column.extend([1] * 20)
        block["values"]["interestExpense"] = [0] + [7] * 20
        hits += [(kind, i, tag, row) for kind, _, tag, row in hits for i in range(1, 21)]
        before = deepcopy(self.doc)

        def run():
            return history.plan(None, self.doc, "0001061219", hits, {history.LP, history.INTEREST})

        result, changes = run()
        self.assertEqual(self.doc, before)
        self.assertEqual(changes, [(2015, "epsBasic", "quarterly")])
        updated = result["quarterly"]
        self.assertEqual(updated["values"]["interestExpense"][0], 0)
        self.assertEqual(updated["epsBasicConcept"][0], history.LP)
        self.assertEqual(updated["epsQuality"][0]["epsBasicFiled"], self.row["filed"])
        self.assertIn(self.row["accn"], updated["secFillSources"][0]["epsBasic"]["url"])
        block["values"]["epsBasic"][1] = -1
        self.assertFalse(run()[1])
        block["values"]["epsBasic"][1] = 1
        block["values"]["epsDiluted"][0] = 0
        self.assertFalse(run()[1])

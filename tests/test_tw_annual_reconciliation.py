"""Offline evidence checks, including replay of a subsequent FinMind refresh."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials_tw_finmind as fm
import tw_annual_reconciliation as ar

NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)
CODE, SYMBOL = "1234", "1234.TW"
ENDS = [fm.tw.quarter_end(2025, q).isoformat() for q in range(1, 5)]


def section(ends, rev, ni, eps):
    return dict(end=ends, src=["finmind"] * len(ends),
                values=dict(revenue=[x * 1000 for x in rev], netIncome=[x * 1000 for x in ni], epsBasic=eps))


def page(year, q, labels, values):
    columns = "".join(f"<th>{label}</th>" for label in labels)
    header = "<th>金額</th><th>%</th>" * len(labels)
    rows = ""
    for name, amounts in zip(("營業收入合計", "母公司業主（淨利∕損）", "基本每股盈餘"), values, strict=True):
        cells = "".join(f"<td>{n:,}</td><td></td>" for n in amounts)
        rows += f"<tr><td>{name}</td>{cells}</tr>"
    return (f"<html><a href='?CO_ID={CODE}&SYEAR={year}&SSEASON={q}&REPORT_ID=C'>合併綜合損益表</a>"
            f"單位：新台幣仟元<table><tr><th>會計項目</th>{columns}</tr>"
            f"<tr><th></th>{header}</tr>{rows}</table></html>")


class Reconcile(unittest.TestCase):
    def setUp(self):
        self.doc = dict(version=1, market="TW", symbol=SYMBOL, currency="TWD",
                        annual=section(ENDS[-1:], [40000], [10000], [1.1]),
                        quarterly=section(ENDS, [10000] * 4, [1000, 2000, 3000, 4000], [.1, .2, .3, .4]))
        self.rows = {"2025Q1": [10000, .1, 1000, 0], "2025Q2": [30000, .4, 4000, 0],
                     "2025Q3": [40000, .7, 7000, 0], "2025Q4": [50000, 1.1, 11000, 0]}
        self.evidence = fm.gaps.Evidence(None, None, {}, NOW.date())
        self.evidence.rows = {CODE: self.rows}
        self.evidence.page_day = dict.fromkeys(self.rows, "2026-12-01")
        self.half = page(2025, 2, ["114年第2季", "114年01月01日至114年06月30日"],
                         [[10000, 30000], [2000, 4000], [.2, .4]])
        self.next = page(2026, 1, ["115年第1季", "114年01月01日至114年03月31日"],
                         [[55555, 20000], [9999, 2000], [.9, .2]])

    def run_rule(self, financial=()):
        http = Mock()
        http.post.side_effect = [(200, text.encode(), "text/html") for text in (self.half, self.next)]
        read = ar.reports(http, None, 90, lambda _: None, lambda: 0)
        return ar.reconcile({CODE: (SYMBOL, self.doc)}, self.evidence, financial, read, NOW, lambda _: None)

    def unchanged(self, financial=()):
        before = copy.deepcopy(self.doc)
        self.assertFalse(self.run_rule(financial))
        self.assertEqual(before, self.doc)

    def test_restate_bundle_idempotent_and_preserved_on_refresh(self):
        original = copy.deepcopy(self.doc)
        self.assertEqual(self.run_rule(), {CODE})
        self.assertEqual(self.doc["annual"]["values"]["revenue"], [50000000])
        self.assertEqual(self.doc["quarterly"]["values"]["epsBasic"], [.2, .2, .3, .4])
        for field in ar.FIELDS:
            self.assertAlmostEqual(sum(self.doc["quarterly"]["values"][field]), self.doc["annual"]["values"][field][0])
        self.assertEqual(len(self.doc["sourceCorrections"]), 5)
        self.assertTrue(all(e["old"] != e["new"] and e["reason"] == ar.RESTATED and "2026Q1" in e["evidence"]
                            for e in self.doc["sourceCorrections"]))
        self.unchanged()
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, SYMBOL + ".json")
            path.write_text(json.dumps(self.doc))
            annual, quarterly = [fm.fin.read_section(original[key])[0] for key in ("annual", "quarterly")]
            fm.write_stock(root, SYMBOL, annual, quarterly, set(), NOW, NOW.date())
            result = json.loads(path.read_text())
            for key in ("annual", "quarterly"):
                for field in ar.FIELDS:
                    self.assertEqual(result[key]["values"][field], self.doc[key]["values"][field])
                    self.assertTrue(all(src[field] == "mops" for src in result[key]["fieldSrc"]))

    def test_missing_or_ambiguous_evidence_never_writes_a_subset(self):
        original = self.next
        for bad in ("blocked", original.replace(CODE, "9876"), original.replace("仟元", "元"),
                    original.replace("2026", "2025"), original.replace("母公司業主", "本期"),
                    original.replace("20,000", "20,001"), original.replace("0.2", "0.5"),
                    original.replace("</html>", "")):
            with self.subTest(bad=bad):
                self.next = bad
                self.unchanged()
        self.next = original
        self.unchanged({SYMBOL})
        self.rows["2025Q2"][3] = 1
        self.unchanged()
        self.rows["2025Q2"][3] = 2
        self.unchanged()
        self.rows["2025Q2"][3] = 0
        self.evidence.page_day.pop("2025Q4")
        self.unchanged()

    def test_incomplete_or_split_or_different_quarterly_basis(self):
        self.doc["split"] = {"events": [["2025-06-10", 2]]}
        self.unchanged()
        del self.doc["split"]
        for value in (None, .9):
            self.doc["quarterly"]["values"]["epsBasic"][2] = value
            self.unchanged()

    def test_only_recompute_a_proven_stale_sum(self):
        self.rows["2025Q1"] = [20000, .2, 2000, 0]
        self.doc["quarterly"] = section(ENDS, [20000, 10000, 10000, 10000], [2000, 2000, 3000, 4000], [.2, .2, .3, .4])
        self.doc["annual"] = section(ENDS[-1:], [50000], [19000], [1.1])
        self.unchanged()
        self.doc["sourceCorrections"] = [dict(period="quarterly", end=ENDS[3], field="netIncome",
                                               old=11000000, new=4000000, source="MOPS",
                                               reason=fm.gaps.CUMULATIVE_QUARTER)]
        self.unchanged()  # stale total not explained by the audited delta
        self.doc["annual"]["values"]["netIncome"] = [18000000]
        self.unchanged()  # the correction must still be in force
        self.doc["quarterly"]["fieldSrc"] = [None, None, None, {"netIncome": "mops"}]
        self.doc["quarterly"]["values"]["epsBasic"][3] = .41
        self.assertEqual(self.run_rule(), {CODE})
        self.assertEqual(self.doc["annual"]["values"]["netIncome"], [11000000])
        self.assertEqual(self.doc["sourceCorrections"][-1]["reason"], ar.SUM)
        self.unchanged()

    def test_refresh_does_not_attach_official_eps_to_unreconciled_annual_amounts(self):
        stock = dict(bs={}, cf={}, pl={f"2025Q{q}": dict(kind=0, rev=10000000, ni=q*1000000, eps=q/10)
                                       for q in range(1, 5)})
        annual, _, _ = fm.answer_periods(stock, dict(pl="quarter", cf="ytd"), {2025: 1.1}, self.rows)
        self.assertNotIn("epsBasic", annual[0]["values"])

    def test_standalone_eps_update_blocked_on_annual_conflict(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, SYMBOL + ".json").write_text(json.dumps(self.doc))
            self.assertFalse(fm.official_eps_updates(root, {CODE: {2025: 2.5}}, NOW, lambda _: None,
                                                     self.evidence.rows))

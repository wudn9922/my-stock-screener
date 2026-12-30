"""Reproduce mixed-version fourth quarters without network requests."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import refresh_financials_us_rotation as rotation
import sec_history_heal as history
import sec_q4_repair as repair
import statement_crosscheck as cross
from test_sec_quarter_append import CIK, NOW, QUARTER_ENDS, TAGS, company, quarter, stored, year

TODAY = NOW.date().isoformat()
M = 1_000_000


def points(facts, name):
    return facts["facts"]["us-gaap"][TAGS[name]]["units"]["USD"]


def sample(fy=2020, first=73_620*M, current=55_179*M, nine=53_253*M, parts=(17_571*M, 18_123*M, 17_560*M)):
    quarters = [quarter(f"{fy}-{end}", revenue=v) for end, v in zip(QUARTER_ENDS, [*parts, current - nine], strict=True)]
    years = [{**year(fy), "revenue": first}, year(fy + 1)]
    facts = company(quarters[:3], years)
    points(facts, "revenue")[-1]["val"] = current
    for field, value in (("revenue", nine), ("netIncome", 300*M)):
        rows = points(facts, field)
        rows.append({**rows[2], "start": rows[0]["start"], "val": value})
    doc = stored(quarters, [{**years[0], "revenue": current}, years[1]])
    doc["quarterly"]["derived"] = [None] * 3 + [1]
    doc["secConcepts"] = {name: [TAGS[name]] for name in ("revenue", "netIncome")}
    return doc, facts


def add_recast_quarters(facts, parts):
    rows = points(facts, "revenue")
    for row, val in zip(rows[:3], parts, strict=True):
        rows.append({**rows[5], "start": row["start"], "end": row["end"], "val": val})


class StoredQ4Tests(unittest.TestCase):
    def test_original_10k_minus_original_10q_with_separately_rounded_quarters(self):
        for args, result in [
                ((), 20_367*M),  # IBM
                ((2019, 51_750*M, 40_905*M, 39_062*M, (13_118*M, 13_264*M, 12_680*M)), 12_688*M),  # PFE
                ((2024, 678_722_000, 488_200_000, 456_556_000, (122_060_000, 138_740_000, 195_756_000)), 222_166_000)]:
            with self.subTest(expected=result):
                doc, facts = sample(*args)
                original = deepcopy((doc, facts))
                fixed = repair.repair_document(doc, facts, TODAY)
                self.assertEqual(original, (doc, facts))
                self.assertEqual(fixed["annual"], doc["annual"])
                self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], result)
                rev, = fixed["quality"]["revisions"]
                self.assertEqual((rev["old"], rev["new"]), (doc["quarterly"]["values"]["revenue"][-1], result))
                self.assertEqual((rev["originalAccn"], rev["nineMonthAccn"], rev["restatedAccn"]),
                                 tuple(points(facts, "revenue")[i]["accn"] for i in (3, 2, 5)))
                self.assertIsNone(repair.repair_document(fixed, facts, TODAY))

    def test_marked_field_neither_triggers_nor_gets_rewritten_by_other_line(self):
        doc, facts = sample()
        doc["annual"]["yearBasis"] = [{"revenue": "A-recast-annual"}]
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))
        doc["annual"]["yearBasis"] = [None]
        doc["quarterly"]["yearBasis"] = [None, {"netIncome": "quarter-versions"}, None, None]
        doc["quarterly"]["values"]["netIncome"][-1] = 12*M
        fixed = repair.repair_document(doc, facts, TODAY)
        self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], 20_367*M)
        self.assertEqual(fixed["quarterly"]["values"]["netIncome"], doc["quarterly"]["values"]["netIncome"])

    def test_normal_and_unrelated_wrong_quarters_untouched(self):
        for old in (20_367*M, 1_926*M + 1, None):
            doc, facts = sample()
            doc["quarterly"]["values"]["revenue"][-1] = old
            self.assertIsNone(repair.repair_document(doc, facts, TODAY))
        doc, facts = sample()
        points(facts, "revenue")[3]["val"] = 55_179*M
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))

    def test_missing_and_unproven_quarters_are_held(self):
        for name, value in (("fq", 3), ("src", "yahoo"), ("fy", 2019), ("secEnd", "2020-01-01")):
            doc, facts = sample()
            doc["quarterly"].setdefault(name, [None]*4)[0] = value
            self.assertIsNone(repair.repair_document(doc, facts, TODAY), name)
        for value in (None, 17_570*M + 1, 17_569*M, 17_562*M):
            doc, facts = sample()
            doc["quarterly"]["values"]["revenue"][0] = value
            self.assertIsNone(repair.repair_document(doc, facts, TODAY), value)
        doc, facts = sample()
        points(facts, "revenue")[0]["val"] += 1
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))

    def test_filing_date_concept_and_start_must_all_match(self):
        for key, value in (("fp", "Q2"), ("fy", 2021), ("form", "10-Q/A"), ("start", "2020-01-02"),
                           ("filed", "2021-04-15"), ("segment", "Widgets"), ("accn", "unknown")):
            doc, facts = sample()
            points(facts, "revenue")[-1][key] = value
            self.assertIsNone(repair.repair_document(doc, facts, TODAY), key)
        doc, facts = sample()
        series = points(facts, "revenue")
        facts["facts"]["us-gaap"]["SalesRevenueNet"] = {"units": {"USD": [series.pop()]}}
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))
        doc, facts = sample()
        self.assertIsNone(repair.repair_document(doc, facts, "2021-12-31"))
        series = points(facts, "revenue")
        series.append({**series[-1], "val": series[-1]["val"] + 1})
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))

    def test_income_alone_triggers_all_additive_lines_and_never_estimates_eps(self):
        doc, facts = sample(first=55_179*M)
        q = doc["quarterly"]["values"]
        q["netIncome"][-1] = -50*M
        doc["annual"]["values"]["netIncome"][0] = 250*M
        points(facts, "netIncome")[5]["val"] = 250*M
        q["taxProvision"] = [2*M, 3*M, 4*M, -5*M]
        q["operatingIncome"] = [20*M, 30*M, 40*M, 60*M]
        q["epsDiluted"][-1] = None
        for field, total, nine in (("taxProvision", 11*M, 9*M), ("operatingIncome", 170*M, 90*M)):
            rows = points(facts, "netIncome")
            facts["facts"]["us-gaap"][TAGS[field]] = {"units": {"USD": [
                {**rows[3], "val": total}, {**rows[-1], "val": nine}]}}
        points(facts, "operatingIncome")[0]["accn"] = "0000000042-20-123456"
        points(facts, "operatingIncome")[0]["form"] = "10-K/A"
        fixed = repair.repair_document(doc, facts, TODAY)
        actual = fixed["quarterly"]["values"]
        self.assertEqual(actual["netIncome"][-1], 100*M)
        self.assertEqual(actual["taxProvision"][-1], 2*M)
        self.assertIsNone(actual["operatingIncome"][-1])
        self.assertEqual(actual["totalAssets"], q["totalAssets"])
        self.assertEqual({r["field"] for r in fixed["quality"]["revisions"]},
                         {"netIncome", "taxProvision", "operatingIncome"})
        fin.repair_q4_document(fixed)
        self.assertIsNone(actual["epsDiluted"][-1])

    def test_a_line_no_filing_restated_keeps_its_quarter(self):
        # PNC 2018, FUL 2017: only the other line was recast, and nine months of this one were filed under another tag
        for later, stays in ((400*M, True), (390*M, False)):
            with self.subTest(later=later):
                doc, facts = sample()
                facts["facts"]["us-gaap"][TAGS["netIncome"]]["units"]["USD"] = [
                    row for row in points(facts, "netIncome") if row["form"].startswith("10-K")]
                points(facts, "netIncome").append({**points(facts, "revenue")[5], "val": later})
                parts = doc["quarterly"]["values"]["netIncome"]
                self.assertEqual((sum(parts), doc["annual"]["values"]["netIncome"][0]), (400*M, 400*M))
                fixed = repair.repair_document(doc, facts, TODAY)
                self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], 20_367*M)
                self.assertEqual(fixed["quarterly"]["values"]["netIncome"][-1], parts[-1] if stays else None)
                self.assertIsNone(repair.repair_document(fixed, facts, TODAY))

    def test_complete_later_comparative_wins_now_or_on_a_later_rotation(self):
        doc, facts = sample()
        original = repair.repair_document(doc, facts, TODAY)
        add_recast_quarters(facts, [13_000*M, 14_000*M, 13_000*M])
        for before in (doc, original):
            repaired = repair.repair_document(before, facts, TODAY)
            self.assertEqual(repaired["quarterly"]["values"]["revenue"], [13_000*M, 14_000*M, 13_000*M, 15_179*M])
            self.assertEqual(repaired["annual"], before["annual"])
            self.assertTrue(all(r["accn"] == points(facts, "revenue")[5]["accn"]
                                for r in repaired["quality"]["revisions"][len(before["quality"].get("revisions", [])):]))
            self.assertIsNone(repair.repair_document(repaired, facts, TODAY))
        points(facts, "revenue")[-1]["accn"] = "0000000042-22-987654"
        self.assertEqual(repair.repair_document(doc, facts, TODAY), original)

    def test_later_direct_revenue_cannot_bypass_the_whole_quarter_repair(self):
        doc, facts = sample()
        rows = points(facts, "revenue")
        rows.append({**rows[3], "val": 20_367*M, "start": "2020-10-01"})
        first, _, _ = history.heal(doc, "TEST", CIK, facts, NOW)
        self.assertTrue(first["quarterly"]["secFilingBasis"][3]["asReported"])
        add_recast_quarters(facts, [13_000*M, 14_000*M, 13_000*M])
        rows.append({**rows[5], "val": 15_179*M, "start": "2020-10-01"})
        second, _, _ = history.heal(first, "TEST", CIK, facts, NOW)
        q = second["quarterly"]
        self.assertEqual(q["values"]["revenue"][:4], [13_000*M, 14_000*M, 13_000*M, 15_179*M])
        self.assertTrue(all(m["accn"] == rows[5]["accn"] for m in q["secFilingBasis"][:4]))
        self.assertNotIn("quarterly-as-reported", second["quality"]["issues"])
        self.assertEqual(q["values"]["netIncome"][3], 100*M)        # every 10-K gives the same net income
        self.assertTrue(all(r["kind"] == repair.KIND for r in second["quality"]["revisions"]))
        self.assertIsNone(history.heal(second, "TEST", CIK, facts, NOW)[0])

    def test_only_the_exact_explained_difference_is_excluded(self):
        doc, facts = sample()
        fixed = repair.repair_document(doc, facts, TODAY)
        history.coverage().regrade(fixed, set())
        self.assertIn("quarterly-as-reported", fixed["quality"]["issues"])
        self.assertNotIn("quarter-annual-mismatch", fixed["quality"]["issues"])
        self.assertEqual(cross.american(fixed, {}, None, None)["us-year"], (True, None))
        for name, i in (("revenue", 0), ("revenue", 3), ("netIncome", 2)):
            changed = deepcopy(fixed)
            changed["quarterly"]["values"][name][i] += 2_000*M
            self.assertTrue(cross.american(changed, {}, None, None)["us-year"][1])
        fixed["annual"]["values"]["revenue"][0] += M
        self.assertTrue(cross.american(fixed, {}, None, None)["us-year"][1])

    def test_rounding_does_not_change_the_filed_subtrahend(self):
        doc, facts = sample()
        doc["quarterly"]["values"]["revenue"][-1] = 1_925*M  # old residual used the sum of printed quarters
        fixed = repair.repair_document(doc, facts, TODAY)
        self.assertEqual(fixed["quarterly"]["values"]["revenue"][-1], 20_367*M)
        points(facts, "revenue")[1]["val"] -= 1
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))

    def test_direct_fourth_and_unrelated_restatement_are_not_subtractions(self):
        doc, facts = sample()
        rows = points(facts, "revenue")
        rows.append({**rows[3], "start": "2020-10-01", "val": 1_926*M})
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))
        doc, facts = sample()
        doc["annual"]["secFilingBasis"] = [{"accn": "0000000042-22-987654"}, None]
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))
        doc, facts = sample()
        points(facts, "revenue")[5]["form"] = "10-Q"
        self.assertIsNone(repair.repair_document(doc, facts, TODAY))

    def test_incomplete_recast_is_not_patched_with_a_different_filing(self):
        doc, facts = sample()
        original = repair.repair_document(doc, facts, TODAY)
        add_recast_quarters(facts, [13_000*M, 14_000*M, 13_000*M])
        rows = points(facts, "revenue")
        rows.append({**rows[-1], "start": "2020-01-01", "val": 39_000*M})
        self.assertEqual(repair.repair_document(doc, facts, TODAY), original)
        self.assertIsNone(repair.repair_document(original, facts, TODAY))

    def test_restatement_can_prove_a_line_missing_from_the_original(self):
        doc, facts = sample()
        add_recast_quarters(facts, [13_000*M, 14_000*M, 13_000*M])
        rows = points(facts, "revenue")
        doc["annual"]["values"]["operatingIncome"] = [140*M, None]
        doc["quarterly"]["values"]["operatingIncome"] = [22*M, None, 12*M, 500*M]
        facts["facts"]["us-gaap"][TAGS["operatingIncome"]] = {"units": {"USD": [
            {**rows[i], "val": v*M} for i, v in [(5, 140), (-3, 10), (-2, 20), (-1, 30)]]}}
        fixed = repair.repair_document(doc, facts, TODAY)
        self.assertEqual(fixed["quarterly"]["values"]["operatingIncome"], [10*M, 20*M, 30*M, 80*M])
        self.assertEqual(fixed["quarterly"]["values"]["netIncome"][-1], 100*M)      # the same in every 10-K
        self.assertNotIn("netIncome", fixed["quarterly"]["secFilingBasis"][-1]["reportedFields"])
        self.assertEqual(fixed["quarterly"]["secFilingBasis"][-1]["start"], "2020-10-01")

    def test_missing_receipt_or_shifted_quarter_reenables_the_alert(self):
        doc, facts = sample()
        for field, value in (("nineMonthAccn", None), ("quarterEnds", []), ("asReported", False)):
            fixed = repair.repair_document(doc, facts, TODAY)
            fixed["quarterly"]["secFilingBasis"][-1][field] = value
            self.assertTrue(cross.american(fixed, {}, None, None)["us-year"][1])

    def test_rotation_rechecks_old_files_once_and_writes_the_audit(self):
        doc, facts = sample()
        client = Mock(archive=None)
        client.ticker_map.return_value = {"TEST": CIK}
        client.company_facts.return_value = facts
        with TemporaryDirectory() as tmp:
            report = Path(tmp)
            out = report / "financials"
            out.mkdir()
            (out / "TEST.json").write_text(json.dumps(doc))
            (out / "index.json").write_text(json.dumps({"version": 1, "items": {"TEST": {rotation.ATTEMPT: TODAY}},
                fin.CORRECTION_RULES_KEY: rotation.CORRECTION_RULES - 1, fin.PARENT_INCOME_KEY: {"TEST": TODAY}}))
            (report / "universe.json").write_text(json.dumps({"fields": ["symbol"], "markets": {"US": {
                "scope": "full", "asOf": TODAY, "rows": [["TEST"]]}}}))
            rotation.run(report, out, NOW, client)
            fixed = json.loads((out / "TEST.json").read_text())
            self.assertEqual(fixed["quarterly"]["values"]["revenue"][3], 20_367*M)
            self.assertTrue(any(r["kind"] == repair.KIND for r in fixed["quality"]["revisions"]))
            rotation.run(report, out, NOW, client)
            self.assertEqual(json.loads((out / "TEST.json").read_text()), fixed)


if __name__ == "__main__":
    unittest.main()

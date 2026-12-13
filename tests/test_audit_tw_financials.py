"""Synthetic tests for the read-only Taiwan financial audit."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import audit_tw_financials as audit


def block(years, quarters=None, **values):
    n = len(years)
    ends = [f"{y}-{('03-31', '06-30', '09-30', '12-31')[q - 1]}"
            for y, q in zip(years, quarters or [4] * n, strict=False)]
    result = {"end": ends, "fy": years, "src": ["finmind"] * n, "values": values}
    if quarters is not None:
        result["fq"] = quarters
    return result


class OfficialRowsTest(unittest.TestCase):
    def test_short_issuer_row_keeps_its_original_season(self):
        receipt = {"version": 1, "seasons": ["2020Q4", "2021Q4"], "data": {"2317": [[123, 0, 0]]}}
        self.assertEqual(audit.official_rows(receipt), {"2317": {"2020Q4": [123, 0, 0]}})
        receipt["data"]["2317"].extend([[456, 0, 0], [789, 0, 0]])
        with self.assertRaisesRegex(ValueError, "misaligned official entries"):
            audit.official_rows(receipt)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "financials").mkdir()
        (self.root / "fundamentals").mkdir()
        self.write("fundamentals/tw.json", {
            "version": 1, "seasons": ["2019Q4", "2021Q4"], "data": {"2317": [[123, 0, 0]]}})
        self.write("fundamentals/tw-financials-finmind.json", {
            "fetch": {"2317": ["2026-01-01", "2020Q4", "ok"]}})
        self.doc = {
            "symbol": "2317.TW", "quality": {"issues": ["financial-sector-format"]},
            "annual": block([2018, 2019, 2020], revenue=[10, None, None],
                            epsBasic=[None, None, None], interestExpense=[2, None, None]),
            "quarterly": block([2018] * 4 + [2020] * 2, [1, 2, 3, 4, 2, 4],
                               epsBasic=[1, 1, 1, 1, None, None],
                               netIncome=[100, 80, 100, 100, None, None],
                               revenue=[1, 2, 3, 4, None, None],
                               totalAssets=[100] * 6),
        }
        self.doc["annual"]["fieldSrc"] = [{"interestExpense": "yahoo"}, None, None]
        self.write("financials/2317.TW.json", self.doc)

    def write(self, path, doc):
        (self.root / path).write_text(json.dumps(doc), encoding="utf-8")

    def test_categories_and_sources(self):
        result = audit.audit(self.root, ("2317", 2018))
        self.assertEqual(result["structural_errors"], [])
        self.assertEqual(result["totals"]["annual_eps_null"], 3)
        self.assertEqual(result["eps_null_by_year"]["2018"]["unstable_shares"], 1)
        self.assertEqual(result["eps_null_by_year"]["2019"]["official_available"], 1)
        self.assertEqual(result["eps_null_by_year"]["2020"]["incomplete_quarters"], 1)
        self.assertEqual(result["totals"]["bs_without_pl_quarters"], 2)
        self.assertEqual(result["totals"]["bs_without_pl_halfyear_pattern"], 2)
        self.assertEqual(result["totals"]["bs_without_pl_whole_year_pattern"], 2)
        self.assertEqual(result["totals"]["bs_without_pl_financial_format"], 2)
        self.assertEqual(result["totals"]["quarterly_gap_periods"], 6)
        self.assertEqual(result["annual_null"]["revenue"], 2)
        self.assertEqual(result["finmind_state"], {"ok": 1})
        coverage = result["field_coverage"]["annual"]["interestExpense"]
        self.assertEqual(coverage["yahoo"], 1)
        self.assertEqual(coverage["files_confirmed_yahoo_only"], 1)
        self.assertEqual(result["check"]["2317.TW"]["quarters"]["2"]["implied_shares"], 80)
        self.assertIsNone(result["check"]["2317.TW"]["official_annual_eps"])

    def test_strict_and_json_output(self):
        before = (self.root / "financials/2317.TW.json").read_bytes()
        output = self.root / "audit.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main(["--report-dir", str(self.root), "--strict", "--json", str(output)]), 0)
        self.assertEqual(json.loads(output.read_text())["totals"]["annual_eps_null"], 3)
        self.assertEqual((self.root / "financials/2317.TW.json").read_bytes(), before)
        self.doc["annual"]["values"]["revenue"].pop()
        self.write("financials/2317.TW.json", self.doc)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main(["--report-dir", str(self.root), "--strict"]), 1)
            self.assertEqual(audit.main(["--report-dir", str(self.root)]), 0)

    def test_ifrs_annual_coverage_includes_2013_and_2014(self):
        self.doc["annual"] = block([2013, 2014], revenue=[10, None], epsBasic=[1, 2])
        self.write("financials/2317.TW.json", self.doc)
        result = audit.audit(self.root)
        self.assertEqual(result["annual_periods_by_year"], {"2013": 1, "2014": 1})
        self.assertEqual(result["annual_null_by_year"]["2014"]["revenue"], 1)

    def test_legacy_yahoo_without_src(self):
        del self.doc["annual"]["src"]
        del self.doc["quarterly"]["src"]
        self.write("financials/2317.TW.json", self.doc)
        result = audit.audit(self.root)
        self.assertEqual(result["structural_errors"], [])
        self.assertEqual(result["field_coverage"]["annual"]["interestExpense"]["yahoo"], 1)
        self.assertEqual(result["annual_null_explicit"]["revenue"], 2)
        self.assertEqual(result["annual_null_absent"]["buybacks"], 3)
        self.assertEqual(result["totals"]["bs_without_core_pl_quarters"], 2)

    def test_unattributed_legacy_values(self):
        del self.doc["annual"]["fieldSrc"]
        self.write("financials/2317.TW.json", self.doc)
        result = audit.audit(self.root)
        coverage = result["field_coverage"]["annual"]["interestExpense"]
        self.assertEqual(coverage["unattributed_finmind"], 1)
        self.assertNotIn("files_confirmed_yahoo_only", coverage)

    def test_interest_expense_reports_each_explicit_source(self):
        block = self.doc["annual"]
        block["values"]["interestExpense"] = [4, 5, None]
        block["fieldSrc"] = [{"interestExpense": "finmind"}, {"interestExpense": "yahoo"}, None]
        self.write("financials/2317.TW.json", self.doc)
        coverage = audit.audit(self.root)["field_coverage"]["annual"]["interestExpense"]
        self.assertEqual({field: coverage[field] for field in ("finmind", "yahoo", "files_with_finmind", "files_with_yahoo")},
                         dict.fromkeys(("finmind", "yahoo", "files_with_finmind", "files_with_yahoo"), 1))

    def test_gap_reasons_without_optional_sources_are_unknown(self):
        result = audit.audit(self.root)
        self.assertEqual(result["structural_errors"], [])
        self.assertEqual(result["gap_reasons"], {"unknown": 2})
        self.assertEqual(result["gap_list"], [["2317.TW", "2020Q2", "unknown", "none"],
                                              ["2317.TW", "2020Q4", "unknown", "none"]])

    def test_gap_reasons_from_finmind_and_mops_pages(self):
        # FinMind holds 2020Q2 without 2020Q1: only a half-year total exists.
        self.write("fundamentals/tw-finmind.json", {
            "seasons": ["2020Q1", "2020Q2", "2020Q3", "2020Q4"], "data": {"2317": [None, [1, 1, 1], None, None]}})
        # MOPS pages: 2020Q3 kept without the company; 2020Q4 is past the last fetched season.
        self.write("fundamentals/tw-mops-backfill.json", {"pages": {
            "2020Q1:sii": None, "2020Q2:sii": None, "2020Q3:sii": {"9999": []}}})
        result = audit.audit(self.root)
        self.assertEqual(result["gap_reasons"], {"cumulative_only": 1, "pending_backfill": 1})
        self.write("fundamentals/tw-mops-backfill.json", {"pages": {
            "2020Q1:sii": None, "2020Q2:sii": None, "2020Q3:sii": {"9999": []}, "2020Q4:sii": {"9999": []}}})
        result = audit.audit(self.root)
        self.assertEqual(result["gap_reasons"], {"cumulative_only": 1, "not_in_sources": 1})
        self.assertEqual(result["gap_reasons_by_year"], {"2020": {"cumulative_only": 1, "not_in_sources": 1}})

    def test_invalid_optional_sources_are_reported(self):
        self.write("fundamentals/tw-finmind.json", {"data": []})
        self.write("fundamentals/tw-mops-backfill.json", {"pages": []})
        result = audit.audit(self.root)
        self.assertEqual(result["gap_reasons"], {"unknown": 2})
        self.assertEqual(len(result["structural_errors"]), 2)

    def test_gap_route_and_eps_route_use_next_year(self):
        self.doc["quarterly"] = block([2020, 2021], [2, 2], netIncome=[None, 5], totalAssets=[100, 100])
        self.write("financials/2317.TW.json", self.doc)
        self.write("fundamentals/tw.json", {
            "version": 1, "seasons": ["2019Q4", "2020Q4", "2021Q4"], "data": {"2317": [[123, 0, 0], None, [1, 2, 3]]}})
        result = audit.audit(self.root)
        self.assertEqual(result["totals"]["gap_route_next_year_comparative"], 1)
        # 2018 (2019 annual kept) and 2020 (2021 annual kept); 2019 already has an official value.
        self.assertEqual(result["examples"]["eps_route_next_year_comparative"], ["2317.TW:2018", "2317.TW:2020"])

    def test_gaps_json_output_keeps_stdout_small(self):
        output = self.root / "gaps.json"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(audit.main(["--report-dir", str(self.root), "--gaps-json", str(output)]), 0)
        self.assertNotIn("gap_list", json.loads(stdout.getvalue()))
        self.assertEqual(len(json.loads(output.read_text())), 2)


if __name__ == "__main__":
    unittest.main()

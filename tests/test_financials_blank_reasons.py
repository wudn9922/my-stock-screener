"""Reasons for blank statement cells, for the financials page (scripts/build_statement_gaps.py)."""
from contextlib import redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import _test_paths  # noqa: F401
import build_financials as fin
import build_statement_gaps as builder
from refresh_financials_foreign import CONFLICTS
from test_financials_audit import QUARTERS, YEARS, abroad, without
import yaml

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 22)


class StatementGapTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.report = Path(folder.name) / "docs/report"
        (self.report / "financials").mkdir(parents=True)

    def build(self, us=None, foreign=None, *documents):
        for doc in documents:
            (self.report / "financials" / f"{doc['symbol']}.json").write_text(json.dumps(doc))
        (self.report / "financials/index.json").write_text(json.dumps({
            "usSecGaps": {"version": 1, "items": {key: {"on": "2026-12-21", "gaps": gaps} for key, gaps in (us or {}).items()}},
            "foreignCoverage": {"version": 1, "checkedOn": "2026-12-20", "files": foreign or {}}}))
        return builder.build(self.report, TODAY)

    def test_every_code_has_a_short_reason_without_internal_names(self):
        codes = {*fin.SEC_GAPS_NONE, *fin.SEC_GAPS_PENDING, *fin.SEC_GAPS_HELD}
        self.assertEqual(codes - set(builder.TEXTS), set())
        for text in builder.TEXTS.values():
            self.assertRegex(text, r"[\u4e00-\u9fff]{2}")
            self.assertNotRegex(text, r"[a-z_]{2,}|-|你")
            self.assertLessEqual(len(text), 24)

    def test_domestic_targets_are_grouped_and_eps_needs_both_kinds_blank(self):
        result = self.build({
            "AAA": {"not-reported": ["q:2026-03-31:revenue", "q:2026-06-30:revenue", "a:2025-12-31:equity"],
                    "q4-eps-underivable": ["q:2025-12-31:epsBasic", "q:2025-12-31:epsDiluted", "q:2024-12-31:epsBasic"],
                    "no-filed-period": ["q:2025-03-31/2025-09-30"], "duplicate-quarter": ["d:2024-03-31/2024-04-05"]},
            "BBB": {"no-concept": ["q:*:epsBasic"], "not-reported": ["q:2026-06-30:epsDiluted"]},
            "ONE": {"not-reported": ["q:2026-06-30:epsBasic"]}, "NEW": {"code-from-the-future": ["q:*:revenue"]}, "OK": {}})
        self.assertEqual(result["companies"], {
            "AAA": {"gaps": {"filing-list-pending": ["q:2025-03-31/2025-09-30"],
                             "not-reported": ["a:2025-12-31:equity", "q:2026-03-31,2026-06-30:revenue"],
                             "q4-eps-underivable": ["q:2025-12-31:eps"]}},
            "BBB": {"gaps": {"not-reported": ["q:2026-06-30:eps"]}}})
        self.assertEqual(result["asOf"], "2026-12-21")
        self.assertEqual(set(result["texts"]), {"filing-list-pending", "not-reported", "q4-eps-underivable"})

    def test_foreign_frequency_and_answered_gaps(self):
        def half(key, profit):
            doc = abroad(key, quarters=["2025-06-30", "2025-12-31", "2026-06-30"])
            for name in ("netIncome", "epsBasic", "epsDiluted"):
                doc["quarterly"]["values"][name] = [None, None, 5.0 if profit else None]
            return doc
        gap = {"gaps": {"annualNull": 1}}
        newest = abroad("LATE", quarters=[*QUARTERS[:-2], "2026-09-30"])
        without(without(newest, "quarterly", "2026-09-30", "revenue"), "quarterly", "2025-06-30", "revenue")
        without(newest, "quarterly", "2026-03-31", "equity")
        result = self.build({"NONE": {"conflict": ["q:*:revenue"]}}, {
            "HALF": {"freq": "semiannual", "state": "ok"}, "PART": {"freq": "semiannual", "state": "ok"},
            "YEAR": {"freq": "annual", "state": "none", "secAt": "2026-12-01", **gap},
            "NONE": {"freq": "quarterly", "state": "none", "secAt": "2026-12-01", **gap},
            "LATE": {"freq": "quarterly", "state": "pending", "secAt": "2026-12-01", **gap},
            "HELD": {"freq": "quarterly", "state": "person", "reason": "currency-ready", "secAt": "2026-12-01", **gap},
            "ODD": {"freq": "quarterly", "state": "person", "reason": "issuer-differs", "secAt": "2026-12-01", **gap},
            "WAIT": {"freq": "quarterly", "state": "pending", **gap}, "FINE": {"freq": "quarterly", "state": "ok"}},
            half("HALF", False), half("PART", True), newest,
            without(abroad("YEAR", quarters=[]), "annual", YEARS[-1], "equity"),
            *(without(abroad(key), "annual", YEARS[-1], "revenue") for key in ("NONE", "HELD", "ODD", "WAIT")))
        year = f"a:{YEARS[-1]}:"
        self.assertEqual(result["companies"], {
            "HALF": {"freq": "semiannual"}, "PART": {"freq": "semiannual-part"},
            "YEAR": {"freq": "annual", "gaps": {"source-has-none": [year + "equity"]}},
            "NONE": {"gaps": {"source-has-none": [year + "revenue"]}},
            "LATE": {"gaps": {"not-filed-yet": ["q:2026-09-30:revenue"], "source-has-none": [
                "q:2026-03-31/2026-09-30", "q:2025-06-30:revenue", "q:2026-03-31:equity"]}},
            "HELD": {"gaps": {"currency-ready": [year + "revenue"]}}, "ODD": {"gaps": {"held": [year + "revenue"]}}})
        self.assertTrue(set(CONFLICTS) >= {code for code in builder.TEXTS if code.startswith("currency-")})

    def test_an_unreadable_ledger_keeps_the_published_file(self):
        output = self.report / builder.OUTPUT
        output.write_text("kept")
        for index in ("{", "{}", '{"usSecGaps": {"items": {"A": {"gaps": {"conflict": 5}}}}}'):
            (self.report / "financials/index.json").write_text(index)
            with mock.patch.object(builder, "ROOT", self.report.parents[1]), redirect_stdout(io.StringIO()):
                self.assertEqual(builder.main(), 0)
            self.assertEqual(output.read_text(), "kept")

    def test_published_by_the_statement_workflow(self):
        path = "docs/report/statement-gaps.json"
        owners = json.loads((ROOT / ".github/generated-paths.json").read_text())["owners"]
        self.assertEqual([name for name, paths in owners.items() if path in paths], ["financials"])
        self.assertIn(f"/{path}", (ROOT / ".gitignore").read_text().splitlines())
        steps = yaml.safe_load((ROOT / ".github/workflows/financials.yml").read_text())["jobs"]["build"]["steps"]
        runs = [step.get("run", "") for step in steps]

        def at(text):
            return next(i for i, run in enumerate(runs) if text in run)
        self.assertLess(at("refresh_financials_foreign.py"), at("build_statement_gaps.py"))
        self.assertLess(at("build_statement_gaps.py"), at("generated_branch.py publish financials"))


if __name__ == "__main__":
    unittest.main()

"""Combined 10-Qs that SEC lists under the subsidiary: taken only when the repeated figures prove whose they are."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import _test_paths  # noqa: F401
from sec_client import FactsArchive
import sec_combined_reports as combined
import sec_history_heal as history
from test_sec_history_heal import FILED, ROWS, WITH_Q4, YEARS, records
from test_sec_quarter_append import CIK, NOW, TAGS, company, stored

OTHER = "0000000077"
NEW = "2026-09-30"


def repeated(rows, end, year_ago):
    """A payload with the report of one quarter, which also repeats last year's quarter."""
    facts = company([next(row for row in rows if row["end"] == day) for day in (year_ago, end)], [])
    for concept in facts["facts"]["us-gaap"].values():
        for points in concept["units"].values():
            new = next((r for r in points if r["end"] == end), None)
            for r in points:
                if new and r is not new:
                    r.update({name: new[name] for name in ("filed", "fy", "fp", "form")})
                r["accn"] = f"{CIK}-26-000500"
    return facts


def own_payload():
    return company(FILED[:-1], YEARS)


class CombinedReportTests(unittest.TestCase):
    def accepted(self, other):
        facts = own_payload()
        before = deepcopy(facts)
        result = combined.with_proven(facts, other)
        self.assertEqual(facts, before)
        return result if result is not facts else None

    def test_the_parents_quarter_comes_back_from_the_other_payload(self):
        result = self.accepted(repeated(ROWS, NEW, "2025-09-30"))
        document = stored(WITH_Q4[:-1], YEARS)
        self.assertEqual(history.heal(document, "TEST", CIK, own_payload(), NOW)[1], "no-newer-quarter")
        updated, reason, _ = history.heal(document, "TEST", CIK, result, NOW)
        self.assertEqual((updated["quarterly"]["end"][-1], reason), (NEW, None))
        self.assertEqual(updated["quarterly"]["epsFiling"][-1]["accession"], f"{CIK}-26-000500")

    def test_a_subsidiarys_own_report_is_refused(self):
        for name in ("netIncome", "equity", "totalAssets"):
            with self.subTest(different=name):
                other = repeated(ROWS, NEW, "2025-09-30")
                next(r for r in records(other, name) if r["end"] == "2025-09-30")["val"] -= 1
                self.assertIsNone(self.accepted(other))

    def test_a_partnership_with_the_same_total_profit_is_not_its_parent(self):
        other = repeated([{**row, "equity": None} for row in ROWS], NEW, "2025-09-30")
        facts, gaap = own_payload(), other["facts"]["us-gaap"]
        gaap["ProfitLoss"] = gaap.pop("NetIncomeLoss")
        own = facts["facts"]["us-gaap"]
        own["ProfitLoss"] = deepcopy(own["NetIncomeLoss"])
        self.assertIs(combined.with_proven(facts, other), facts)

    def test_a_report_without_a_repeated_figure_proves_nothing(self):
        other = company([ROWS[-1]], [])
        for concept in other["facts"]["us-gaap"].values():
            for points in concept["units"].values():
                points[0]["accn"] = f"{CIK}-26-000500"
        self.assertIsNone(self.accepted(other))

    def test_a_line_that_repeats_another_figure_is_left_out(self):
        other = repeated(ROWS, NEW, "2025-09-30")
        next(r for r in records(other, "revenue") if r["end"] == "2025-09-30")["val"] //= 2
        result = self.accepted(other)
        self.assertNotIn(NEW, [r["end"] for r in records(result, "revenue")])
        self.assertIn(NEW, [r["end"] for r in records(result, "netIncome")])

    def test_the_archive_finds_relatives_by_sender_or_name_but_not_a_filing_agents_customers(self):
        def payload(name, accession):
            return {"cik": 1, "entityName": name, "facts": {"us-gaap": {TAGS["revenue"]: {"units": {"USD": [
                {"end": NEW, "val": 1, "accn": accession, "form": "10-Q"}]}}}}}

        members = {CIK: payload("PARENT REALTY CORP", "0000900000-26-000001"),
                   OTHER: payload("Operating Partnership", f"{CIK}-26-000001"),
                   "0000000078": payload("Parent Realty Corporation", "0000900000-26-000002"),
                   "0000000079": payload("Unrelated Inc.", "0000900000-26-000003"),
                   "0000900000": payload("Agent Inc", "0000900000-26-000004")}
        members |= {f"{i:010d}": payload(f"Customer {i}", "0000900000-26-000005") for i in range(200, 225)}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "facts.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for cik, facts in members.items():
                    archive.writestr(f"CIK{cik}.json", json.dumps(facts))
                archive.writestr("CIK0000000500.json", "{}")
            reports = combined.CombinedReports(FactsArchive(path))
            self.assertEqual(reports.relatives(CIK), [OTHER, "0000000078"])
            self.assertEqual(reports.relatives("0000900000"), [])
            self.assertEqual(reports.relatives("0000000500"), [])
            self.assertIsNone(reports.with_reports(CIK, None))


if __name__ == "__main__":
    unittest.main()

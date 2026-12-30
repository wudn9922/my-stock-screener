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
from test_sec_quarter_append import CIK, NOW, TAGS, company, stored, year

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


class PredecessorTests(unittest.TestCase):
    """The company files under CIK since 2025; its years until 2023 are filed under OTHER."""
    YEARS = [{**year(number), "netIncome": 400_000_000 + (number - 2000) * 100_000} for number in range(2015, 2026)]

    def payloads(self, **changes):
        new, old = company([], self.YEARS[-2:], comparatives=False), company([], self.YEARS[:-2])
        for name, tag in TAGS.items():
            for points in new["facts"]["us-gaap"].get(tag, {"units": {}})["units"].values():
                points += [{**points[0], "end": f"{number}-12-31", "val": row[name],
                            **({"start": f"{number}-01-01"} if "start" in points[0] else {})}
                           for number in (2022, 2023) for row in self.YEARS if row["end"][:4] == str(number)]
        old["cik"] = int(OTHER)
        for concept in old["facts"]["us-gaap"].values():
            for points in concept["units"].values():
                for p in points:
                    p["accn"] = p["accn"].replace(CIK, OTHER)
        for name, change in changes.items():
            for p in records(old, name):
                p["val"] = change(p)
        return new, old

    def ends(self, facts):
        return sorted({p["end"][:4] for p in combined.years(facts, "NetIncomeLoss")})

    def joined(self, new, *old):
        return combined.with_predecessor(new, {str(at): combined.reports(facts) for at, facts in enumerate(old)})

    def test_the_years_of_the_earlier_cik_come_back(self):
        new, old = self.payloads()
        self.assertEqual(self.ends(new), ["2022", "2023", "2024", "2025"])
        result = self.joined(new, old)
        self.assertEqual(self.ends(result), [str(number) for number in range(2015, 2026)])
        self.assertIs(result[combined.OWN], new)
        document = stored(WITH_Q4[-3:], self.YEARS[-4:])
        healed, _, _ = history.heal(document, "TEST", CIK, result, NOW)
        block = healed["annual"]
        self.assertEqual((block["end"][0], block["values"]["netIncome"][0], block["values"]["epsDiluted"][0]),
                         ("2015-12-31", 401_500_000, 4.0))
        self.assertTrue(history.kept(document, healed))

    def test_another_company_is_not_the_earlier_one(self):
        for name, change in (("one year of profit", {"netIncome": lambda p: p["val"] + (p["end"] < "2023")}),
                             ("equity and assets", {name: lambda p: p["val"] + 1 for name in ("equity", "totalAssets")})):
            with self.subTest(different=name):
                new, old = self.payloads(**change)
                self.assertIs(self.joined(new, old), new)

    def test_the_company_s_last_word_counts(self):
        """The first 10-K was the acquired company's; the next one recast the same years (NorthStar, Colony)."""
        new, old = self.payloads()
        for p in records(new, "netIncome")[:]:
            if p["end"] < "2024":
                records(new, "netIncome").append({**p, "val": p["val"] * 2, "filed": "2026-02-09", "accn": f"{CIK}-26-000900"})
        self.assertIs(self.joined(new, old), new)

    def test_two_fitting_companies_that_disagree_are_both_left_out(self):
        new, old = self.payloads()
        _, other = self.payloads(netIncome=lambda p: p["val"] + 7 * (p["end"] < "2022"))
        for concept in other["facts"]["us-gaap"].values():
            for points in concept["units"].values():
                for p in points:
                    p["accn"] = p["accn"].replace(OTHER, "0000000088")
        self.assertIs(self.joined(new, old, other), new)

    def test_per_share_figures_need_the_same_share_count(self):
        new, old = self.payloads(dilutedShares=lambda p: p["val"] * 2)
        result = self.joined(new, old)
        self.assertEqual(self.ends(result)[0], "2015")
        self.assertEqual({p["end"][:4] for p in records(result, "epsDiluted")}, {"2022", "2023", "2024", "2025"})

    def test_a_restated_profit_needs_the_same_sales_and_cash_flow(self):
        """Alphabet restated Google's net income; the rest of the statements is the same."""
        new, old = self.payloads(netIncome=lambda p: p["val"] + 1_000_000)
        self.assertIs(self.joined(new, old), new)
        for facts in (new, old):
            gaap = facts["facts"]["us-gaap"]
            for at in range(14):
                gaap[f"Line{at}"] = deepcopy(gaap[TAGS["revenue"]])
            gaap[combined.CASH] = deepcopy(gaap[TAGS["revenue"]])
        result = self.joined(new, old)
        self.assertEqual(self.ends(result)[0], "2015")
        self.assertEqual({p["val"] for p in records(result, "netIncome") if p["end"] == "2022-12-31"}, {402_200_000})

    def test_the_archive_finds_it_unless_it_is_another_listed_company(self):
        new, old = self.payloads()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "facts.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for cik, facts, name in ((CIK, new, "New Name Inc."), (OTHER, old, "Old Name Ltd.")):
                    ordered = {**facts, "entityName": name, "facts": {"us-gaap": {tag: {"units": {unit: [
                        {key: p[key] for key in ("start", "end", "val", "accn", "fy", "fp", "form", "filed") if key in p}
                        for p in points] for unit, points in concept["units"].items()}}
                        for tag, concept in facts["facts"]["us-gaap"].items()}}}
                    archive.writestr(f"CIK{cik}.json", json.dumps(ordered, separators=(",", ":")))
            found = combined.CombinedReports(FactsArchive(path), [CIK])
            self.assertEqual(self.ends(found.with_reports(CIK, new))[0], "2015")
            self.assertEqual(found.predecessors(CIK, new), [OTHER])
            listed = combined.CombinedReports(FactsArchive(path), [CIK, OTHER])
            self.assertIs(listed.with_reports(CIK, new), new)


if __name__ == "__main__":
    unittest.main()

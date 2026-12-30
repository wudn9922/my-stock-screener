"""Offline tests of the proven corrections of stored foreign files (share basis, income sign, stray rows). All data synthetic."""
from copy import deepcopy
import json
from unittest import main, mock, TestCase

import _test_paths  # noqa: F401
import build_financials as fin
import foreign_corrections as corrections
import refresh_financials_foreign as job
import test_foreign_older_years as older
import test_refresh_financials_foreign as base

CIK, NOW = base.CIK, base.NOW


def split_history(split, since=2023, **options):
    """20-F filings of three years each; those of fiscal `since` and later are on the basis after the split."""
    facts = {"cik": int(CIK), "facts": {}}
    for year in range(2019, 2026):
        older.filing(facts, [year - 2, year - 1, year], "20-F", split=split if year >= since else 1, **options)
    return facts


def signs(facts, years, owners, whole, eps):
    """One more 20-F whose owners' profit, whole profit and EPS carry the given signs: {year: sign}."""
    size = {year: base.amounts(f"{year}-12-31", False) for year in years}
    per_share = {year: eps[year] * size[year]["epsBasic"] for year in years}
    older.filing(facts, years, "20-F", netIncome={year: owners[year] * size[year]["netIncome"] for year in years},
                 epsBasic=per_share, epsDiluted=per_share)
    rows = facts["facts"]["ifrs-full"].setdefault("ProfitLoss", {"units": {"USD": []}})["units"]["USD"]
    rows += [{"start": f"{year}-01-01", "end": f"{year}-12-31", "val": whole[year] * size[year]["netIncome"],
              "form": "20-F", "filed": f"{max(years) + 1}-03-01", "accn": f"20-F-{max(years)}USD"} for year in years]
    return facts


def put(document, end, name, value):
    document["annual"]["values"].setdefault(name, [None] * len(document["annual"]["end"]))[
        document["annual"]["end"].index(end)] = value
    return document


class CorrectionTest(TestCase):
    def correct(self, document, facts):
        before = deepcopy(document)
        updated, done = corrections.correct(document, "FPI", CIK, facts, NOW)
        self.assertEqual(document, before)
        if updated:
            self.assertEqual(corrections.correct(updated, "FPI", CIK, facts, NOW), (None, []))
            self.assertEqual([(r["period"], r["end"], r["field"], r["old"], r["new"]) for r in updated["quality"]["revisions"]],
                             [item[:5] for item in done])
        return updated, done

    def test_eps_from_before_a_split_moves_to_todays_shares(self):
        facts = split_history(2)
        document = base.stored(facts)
        updated, done = self.correct(document, facts)
        self.assertEqual({(end, name) for _, end, name, *_ in done},
                         {(f"{year}-12-31", name) for year in (2017, 2018, 2019, 2020) for name in ("epsBasic", "epsDiluted")
                          if f"{year}-12-31" in document["annual"]["end"]})
        for _, end, name, old, _, why in done:
            self.assertEqual((old, why), (fin.clean_value(base.amounts(end, False)[name]), "split-missed"))
            self.assertEqual(base.cell(updated, "annual", end, name), round(old / 2, 4))
        self.assertEqual(updated["quality"]["revisions"][0]["filed"], "2020-03-01")
        self.assertEqual(updated["annual"]["values"]["netIncome"], document["annual"]["values"]["netIncome"])

    def test_the_filed_value_after_the_split_wins(self):
        facts = split_history(2)
        document = put(base.stored(facts), "2021-12-31", "epsBasic", base.amounts("2021-12-31", False)["epsBasic"])
        updated, _ = self.correct(document, facts)
        self.assertEqual(base.cell(updated, "annual", "2021-12-31", "epsBasic"),
                         base.cell(base.stored(facts), "annual", "2021-12-31", "epsBasic"))
        receipt = next(r for r in updated["quality"]["revisions"] if (r["end"], r["field"]) == ("2021-12-31", "epsBasic"))
        self.assertEqual((receipt["accn"], receipt["filed"]), ("20-F-2023USD", "2024-03-01"))

    def test_consolidated_shares_and_an_adr_ratio(self):
        facts = split_history(.8)
        document = {**base.stored(facts), "adrRatio": {"epsFactor": 5, "basis": "ADR"}}
        for name in ("epsBasic", "epsDiluted"):
            document["annual"]["values"][name] = [value * 5 for value in document["annual"]["values"][name]]
        updated, done = self.correct(document, facts)
        self.assertTrue(done)
        old = base.cell(document, "annual", "2020-12-31", "epsBasic")
        self.assertAlmostEqual(base.cell(updated, "annual", "2020-12-31", "epsBasic"), old / .8, 3)

    def test_a_ratio_without_share_counts_proves_nothing(self):
        facts = split_history(2)
        del facts["facts"]["ifrs-full"]["WeightedAverageShares"]
        self.assertEqual(self.correct(base.stored(facts), facts), (None, []))

    def test_one_unclear_eps_leaves_the_file(self):
        facts = split_history(2)
        document = put(base.stored(facts), "2020-12-31", "epsBasic", 7.77)
        self.assertEqual(self.correct(document, facts), (None, []))
        other = {**base.stored(facts), "adrRatio": {"epsFactor": 1, "basis": "Yahoo"}}
        self.assertEqual(self.correct(other, facts), (None, []))

    def test_no_split_changes_nothing(self):
        facts = older.history()
        self.assertEqual(self.correct(base.stored(facts), facts), (None, []))

    def losses(self, eps):
        facts = older.history()
        years = (2023, 2024, 2025)
        signs(facts, years, dict.fromkeys(years, 1), {2023: 1, 2024: -1, 2025: 1}, eps={2023: 1, 2024: eps, 2025: 1})
        return facts, put(put(base.stored(facts), "2024-12-31", "epsBasic", None), "2024-12-31", "epsDiluted", None)

    def test_a_loss_filed_as_a_profit_turns(self):
        facts, document = self.losses(-1)
        for concept in ("BasicEarningsLossPerShare", "DilutedEarningsLossPerShare"):    # every filing of the year says so
            for row in facts["facts"]["ifrs-full"][concept]["units"]["USD/shares"]:
                row["val"] = -abs(row["val"]) if row["end"] == "2024-12-31" else row["val"]
        updated, done = self.correct(document, facts)
        income = base.cell(document, "annual", "2024-12-31", "netIncome")
        self.assertEqual([item[1:] for item in done], [("2024-12-31", "netIncome", income, -income, "contradicted")])
        self.assertEqual(updated["quality"]["revisions"][0]["kind"], "income-sign")

    def test_an_eps_with_the_stored_sign_keeps_it(self):
        facts, document = self.losses(1)
        self.assertEqual(self.correct(document, facts), (None, []))

    def test_a_profit_filed_as_a_loss_needs_the_issuers_own_reversal(self):
        def built(reversal):
            facts = {"cik": int(CIK), "facts": {}}
            for year in (2020, 2021, 2022):
                older.filing(facts, [year - 1, year], "20-F")
            signs(facts, (2022, 2023), {2022: -1, 2023: -1}, {2022: 1, 2023: 1}, eps={2022: 1, 2023: 1})
            if reversal:
                older.filing(facts, [2023, 2024], "20-F")
            return facts
        facts = built(True)
        document = put(base.stored(facts), "2022-12-31", "netIncome", -base.amounts("2022-12-31", False)["netIncome"])
        updated, done = self.correct(document, facts)
        self.assertEqual([item[1:3] for item in done], [("2022-12-31", "netIncome")])
        self.assertGreater(base.cell(updated, "annual", "2022-12-31", "netIncome"), 0)
        facts = built(False)
        self.assertEqual(self.correct(base.stored(facts), facts), (None, []))

    def test_stray_rows_go_and_a_refresh_remembers_them(self):
        facts = older.history()
        document = base.stored(facts)
        sections = fin.read_sections(document)
        rows = sections["annual"] + [fin.period("2023-11-30", {"revenue": 0}, "sec", {}),
                                     fin.period("2024-12-29", {"revenue": base.cell(document, "annual", "2024-12-31", "revenue")},
                                                "sec", {})]
        rows.sort(key=lambda item: item["end"])
        crowded = corrections.foreign.assemble(document, sections, rows, sections["quarterly"], "FPI", NOW)
        updated, done = self.correct(crowded, facts)
        self.assertEqual({(item[1], item[5]) for item in done}, {("2023-11-30", "no-profit"), ("2024-12-29", "twice")})
        self.assertEqual(updated["annual"]["end"], document["annual"]["end"])
        self.assertEqual(updated["annual"]["fy"], document["annual"]["fy"])
        after = fin.read_sections(updated)
        kept = fin.merge_revisions(after["revisions"], [], after["annual"], after["quarterly"], {})
        self.assertEqual(kept, sorted(after["revisions"], key=lambda r: r["end"]))

    def test_a_short_period_with_a_profit_stays(self):
        facts = older.history()
        document = base.stored(facts)
        sections = fin.read_sections(document)
        for values in ({"revenue": 0, "netIncome": -5}, {"revenue": 12345}):
            rows = sorted(sections["annual"] + [fin.period("2023-08-31", values, "sec", {})], key=lambda item: item["end"])
            crowded = corrections.foreign.assemble(document, sections, rows, sections["quarterly"], "FPI", NOW)
            self.assertEqual(self.correct(crowded, facts), (None, []))
        self.assertEqual(corrections.correct(document, "FPI", "0000000001", facts, NOW), (None, []))


class JobTest(TestCase):
    """The job's pass over every file, from the archive on disk only."""
    setUp, files, index = base.RunTest.setUp, base.RunTest.files, base.RunTest.index

    def test_the_archive_pass_corrects_once(self):
        facts, row = split_history(2), fin.period("2024-11-30", {"revenue": 0}, "sec", {})
        document = base.stored(facts)
        sections = fin.read_sections(document)
        rows = sorted([*sections["annual"], row], key=lambda item: item["end"])
        self.files({"FPI": corrections.foreign.assemble(document, sections, rows, sections["quarterly"], "FPI", NOW),
                    "TWO": base.blank(base.stored(), "annual", "2025-12-31", "equity")})
        client = base.Client({"FPI": facts, "TWO": base.company()})
        client.archive = mock.Mock(company_facts=mock.Mock(side_effect=lambda cik: facts if cik == CIK else base.company()))
        stats = job.run(self.report, self.out, NOW, client, mock.Mock(side_effect=AssertionError))
        document = json.loads((self.out / "FPI.json").read_text())
        self.assertEqual((stats["corrected"], len(document["quality"]["revisions"])), (9, 9))
        self.assertEqual({r["kind"] for r in document["quality"]["revisions"]}, {"eps-basis", "no-period"})
        self.assertNotIn("2024-11-30", document["annual"]["end"])


if __name__ == "__main__":
    main()

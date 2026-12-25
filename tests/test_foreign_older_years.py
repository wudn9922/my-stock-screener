"""Offline tests of the older annual years of foreign files (6-K-only years, basis proof). All data synthetic."""
from copy import deepcopy
from datetime import date, timedelta
import json
from unittest import main, mock, TestCase

import _test_paths  # noqa: F401
import build_financials as fin
import foreign_older_years as older
import test_refresh_financials_foreign as base

NOW, CIK = base.NOW, base.CIK
SHARES = 1_000_000


def filing(facts, years, form, split=1, months="12-31", currency="USD", basis="ifrs-full", days=364, **changed):
    """One annual filing with comparative years; changed: {field: {year: value}}. split: shares after a k-for-1."""
    accn = f"{form}-{max(years)}{currency}"
    filed = f"{max(years) + 1}-03-01"
    part = {"facts": {}}
    for year in years:
        end = f"{year}-{months}"
        values = base.amounts(end, False)
        for name in ("epsBasic", "epsDiluted"):
            values[name] = round(values[name] / split, 4)
        values.update({name: by_year[year] for name, by_year in changed.items() if year in by_year})
        base.add(part, end, {k: v for k, v in values.items() if v is not None}, days, form, currency, filed=filed, accn=accn)
        part["facts"]["ifrs-full"].setdefault("WeightedAverageShares", {"units": {"shares": []}})["units"]["shares"].append(
            {"start": (date.fromisoformat(end) - timedelta(days=days)).isoformat(), "end": end, "val": SHARES * split,
             "filed": filed, "accn": accn, "form": form})
    for concept, entry in part["facts"]["ifrs-full"].items():
        units = facts["facts"].setdefault(basis, {}).setdefault(concept, {"units": {}})["units"]
        for unit, rows in entry["units"].items():
            units.setdefault(unit, []).extend(rows)
    return facts


def history(first_20f=2020, **options):
    """20-F filings from first_20f on, 6-K filings for the years before; each with two comparative years."""
    facts = {"cik": int(CIK), "facts": {}}
    for year in range(2019, 2026):
        filing(facts, [y for y in (year - 2, year - 1, year) if y >= 2017], "20-F" if year >= first_20f + 2 else "6-K",
               **options)
    return facts


def ends(document):
    return document["annual"]["end"]


class OlderYearsTest(TestCase):
    def extend(self, document, facts):
        before = deepcopy(document)
        updated, done = older.extend(document, "FPI", CIK, facts, NOW)
        self.assertEqual(document, before)
        if updated:
            for name, column in before["annual"]["values"].items():
                for end, value in zip(ends(before), column, strict=True):
                    self.assertEqual(base.cell(updated, "annual", end, name), value)
            self.assertEqual(older.extend(updated, "FPI", CIK, facts, NOW), (None, []))
        return updated, done

    def test_years_filed_in_a_6k_alone_join_the_series(self):
        facts = history()
        document = base.stored(facts)
        self.assertEqual(ends(document)[0], "2020-12-31")
        updated, done = self.extend(document, facts)
        self.assertEqual(ends(updated)[:4], ["2017-12-31", "2018-12-31", "2019-12-31", "2020-12-31"])
        self.assertEqual([end for _, end, _, _ in done], ["2017-12-31", "2018-12-31", "2019-12-31"])
        expected = base.amounts("2018-12-31", False)
        self.assertEqual({name: base.cell(updated, "annual", "2018-12-31", name) for name in expected}, expected)
        self.assertEqual((updated["annual"]["src"][1], updated["annual"]["fy"][1]), ("sec", 2018))

    def test_a_missing_year_inside_the_series_returns(self):
        facts = history()
        updated, done = self.extend(base.drop(base.stored(facts), "annual", "2023-12-31"), facts)
        self.assertIn("2023-12-31", ends(updated))
        self.assertEqual(len(done), 4)

    def test_eps_follows_the_adr_ratio_and_a_yahoo_basis_leaves_it_blank(self):
        facts = history()
        for end in base.QUARTERS:
            base.add(facts, end, base.amounts(end, True), 90, "6-K")
        updated, _ = self.extend(base.per_adr(base.stored(facts), 5), facts)
        self.assertEqual(base.cell(updated, "annual", "2019-12-31", "epsBasic"),
                         fin.clean_value(base.amounts("2019-12-31", False)["epsBasic"] * 5))
        document = {**base.stored(facts), "adrRatio": {"epsFactor": 1, "basis": "Yahoo"}}
        self.assertIsNone(base.cell(self.extend(document, facts)[0], "annual", "2019-12-31", "epsBasic"))

    def test_a_split_between_filings_blanks_eps_only(self):
        # The filings from fiscal 2023 on restate their years for a 2-for-1; 2021 and 2022 were filed before and after it
        facts = {"cik": int(CIK), "facts": {}}
        for year in range(2019, 2026):
            filing(facts, [y for y in (year - 2, year - 1, year) if y >= 2017], "20-F" if year >= 2022 else "6-K",
                   split=2 if year >= 2023 else 1)
        updated, _ = self.extend(base.stored(facts), facts)
        self.assertEqual(ends(updated)[0], "2017-12-31")
        for end in ("2017-12-31", "2018-12-31", "2019-12-31"):
            self.assertIsNone(base.cell(updated, "annual", end, "epsBasic"))
            self.assertEqual(base.cell(updated, "annual", end, "netIncome"), base.amounts(end, False)["netIncome"])
        # A split the file knows of, after the year: its filed EPS is not restated either
        document = {**base.stored(history()), "split": {"adjusted": False, "events": [["2026-05-01", 2]]}}
        self.assertIsNone(base.cell(self.extend(document, history())[0], "annual", "2019-12-31", "epsBasic"))

    def test_another_standard_or_currency_stays_out(self):
        for option in ({"basis": "us-gaap"}, {"currency": "EUR"}):
            with self.subTest(option):
                facts = {"cik": int(CIK), "facts": {}}
                for year in range(2022, 2026):
                    filing(facts, [year - 2, year - 1, year], "20-F")
                filing(facts, [2017, 2018, 2019], "20-F", **option)
                if "basis" in option:          # the same tags as real US GAAP facts carry
                    gaap = facts["facts"]["us-gaap"]
                    gaap["NetIncomeLoss"] = gaap["ProfitLoss"] = gaap["ProfitLossAttributableToOwnersOfParent"]
                    gaap["Revenues"] = gaap["Revenue"]
                self.assertEqual(self.extend(base.stored(facts), facts), (None, []))

    def test_a_restated_neighbour_blanks_the_amount_and_another_company_adds_nothing(self):
        facts = history()
        for fact in facts["facts"]["ifrs-full"]["Revenue"]["units"]["USD"]:
            if fact["accn"] == "6-K-2021USD" and fact["end"] == "2020-12-31":     # restated in the next filing
                fact["val"] *= 2
        updated, _ = self.extend(base.stored(facts), facts)
        self.assertIsNone(base.cell(updated, "annual", "2019-12-31", "revenue"))
        self.assertIsNotNone(base.cell(updated, "annual", "2019-12-31", "netIncome"))
        self.assertIsNotNone(base.cell(updated, "annual", "2018-12-31", "revenue"))
        facts = {"cik": int(CIK), "facts": {}}
        for year in range(2022, 2026):
            filing(facts, [year - 2, year - 1, year], "20-F")
        filing(facts, [2018, 2019, 2020], "6-K", revenue={2020: 7, 2019: 6, 2018: 5}, netIncome={2020: 3, 2019: 2, 2018: 1})
        self.assertEqual(self.extend(base.stored(facts), facts), (None, []))

    def test_owner_profit_with_the_wrong_sign_is_not_taken(self):
        facts = history()
        block = facts["facts"]["ifrs-full"]
        block["ProfitLoss"] = deepcopy(block["ProfitLossAttributableToOwnersOfParent"])
        for fact in block["ProfitLoss"]["units"]["USD"]:
            fact["val"] *= -1
        updated, _ = self.extend(base.stored(facts), facts)
        self.assertIsNone(base.cell(updated, "annual", "2019-12-31", "netIncome"))
        self.assertIsNotNone(base.cell(updated, "annual", "2019-12-31", "revenue"))

    def test_other_fiscal_ends_and_short_years_are_not_years_of_the_series(self):
        for option in ({"months": "06-30"}, {"days": 300}):
            with self.subTest(option):
                facts = {"cik": int(CIK), "facts": {}}
                for year in range(2022, 2026):
                    filing(facts, [year - 2, year - 1, year], "20-F")
                filing(facts, [2017, 2018, 2019], "6-K", **option)
                self.assertEqual(self.extend(base.stored(facts), facts), (None, []))

    def test_a_yahoo_file_takes_the_basis_that_reproduces_it_and_keeps_the_years(self):
        facts = history(first_20f=2030)
        rows = {f"{year}-12-31": {name: value for name, value in base.amounts(f"{year}-12-31", False).items()
                                  if name in ("revenue", "netIncome")} for year in range(2022, 2026)}
        payload = base.yahoo((rows, {}), "USD")
        document, _ = fin.update_document(None, payload, "FPI", NOW)
        document["foreignReporter"] = True
        updated, _ = self.extend(document, facts)
        self.assertEqual((ends(updated)[0], updated["annual"]["src"].count("yahoo")), ("2017-12-31", 4))
        self.assertIn("ifrs", updated["quality"]["issues"])
        self.assertIsNone((updated["annual"]["values"].get("epsBasic") or [None])[0])
        again, _ = fin.update_document(updated, payload, "FPI", NOW + timedelta(days=3))
        self.assertEqual(again["annual"], updated["annual"])
        self.assertIn("ifrs", again["quality"]["issues"])
        document["annual"]["values"]["netIncome"][0] += 100_000
        self.assertEqual(self.extend(document, facts), (None, []))


class OlderYearsJobTest(TestCase):
    """The job's pass over every file, from the archive on disk only."""
    setUp, files = base.RunTest.setUp, base.RunTest.files
    index, ledger, run_job = base.RunTest.index, base.RunTest.ledger, base.RunTest.run_job

    def test_the_archive_is_searched_once_without_a_request(self):
        facts = history()
        whole = base.stored(facts)
        gap = base.blank(base.stored(facts), "annual", "2025-12-31", "equity")
        ciks = {"FPI": CIK, "TWO": "0000000778"}
        payloads = {"FPI": facts, "TWO": {**facts, "cik": 778}}
        self.files({"FPI": whole, "TWO": gap}, ledger={"FPI": {"freq": "annual", "state": "ok"}})
        client = base.Client(payloads, ciks)
        self.run_job(client)
        self.assertNotIn("olderAt", self.ledger()["FPI"])
        self.assertEqual(json.loads((self.out / "FPI.json").read_text())["annual"], whole["annual"])

        self.files({"FPI": whole, "TWO": gap}, ledger={"FPI": {"freq": "annual", "state": "ok"}})
        client = base.Client(payloads, ciks)
        client.archive = mock.Mock(company_facts=mock.Mock(
            side_effect=lambda cik: next(facts for facts in payloads.values() if facts["cik"] == int(cik))))
        stats = self.run_job(client)
        self.assertEqual((client.asked, client.archive.company_facts.call_count, stats["periods"]), (["TWO"], 2, 6))
        self.assertEqual({key: entry["olderAt"] for key, entry in self.ledger().items()},
                         {"FPI": "2026-11-20", "TWO": "2026-11-20"})
        self.assertEqual(self.index()["items"]["FPI"]["latestAnnual"], "2025-12-31")
        text = (self.out / "FPI.json").read_text()
        self.assertEqual(ends(json.loads(text))[0], "2017-12-31")
        path = self.report / "universe.json"
        path.write_text(path.read_text().replace("2026-11-19", "2027-01-02"))
        later = json.loads((self.out / "TWO.json").read_text())
        (self.out / "TWO.json").write_text(json.dumps(base.blank(later, "annual", "2025-12-31", "equity")))
        self.assertEqual(self.run_job(client, NOW + timedelta(days=44))["requested"], 0)
        self.assertEqual(client.archive.company_facts.call_count, 2)
        self.assertEqual(self.run_job(client, NOW + timedelta(days=45))["periods"], 0)
        self.assertEqual((client.archive.company_facts.call_count, (self.out / "FPI.json").read_text()), (4, text))
        # Raised rules ask every file again, whenever it was searched last
        index = self.index()
        index["foreignCoverage"]["olderRules"] -= 1
        (self.out / "index.json").write_text(json.dumps(index))
        self.run_job(client, NOW + timedelta(days=46))
        self.assertEqual((client.archive.company_facts.call_count, self.index()["foreignCoverage"]["olderRules"]),
                         (6, base.job.OLDER_RULES))


if __name__ == "__main__":
    main()

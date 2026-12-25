"""Offline tests of the older years of a foreign file under another accounting standard or currency. All data synthetic."""
from copy import deepcopy
import json
from unittest import main, mock, TestCase

import _test_paths  # noqa: F401
import build_financials as fin
import build_growth as growth
import foreign_breaks as breaks
import refresh_financials_foreign as job
import sec_ifrs
import test_foreign_corrections as corrected
import test_foreign_older_years as older
import test_refresh_financials_foreign as base

CIK, NOW = base.CIK, base.NOW
GAAP = {"BasicEarningsLossPerShare": "EarningsPerShareBasic", "DilutedEarningsLossPerShare": "EarningsPerShareDiluted",
        "WeightedAverageShares": "WeightedAverageNumberOfSharesOutstandingBasic"}


def filing(facts, years, currency="USD", basis="ifrs-full", split=1):
    """A 20-F as older.filing writes it; under us-gaap with that taxonomy's own concept names."""
    part = {"cik": int(CIK), "facts": {}}
    older.filing(part, years, "20-F", split=split, currency=currency)
    ours = {concept: sec_ifrs.US_GAAP_CONCEPTS[name][0][0] for name, options in sec_ifrs.IFRS_CONCEPTS.items()
            for concept, _ in options[:1]} | GAAP
    for row in part["facts"]["ifrs-full"]["WeightedAverageShares"]["units"]["shares"]:
        row["val"] //= 10                                    # EPS x shares = net income
    for concept, entry in part["facts"]["ifrs-full"].items():
        target = facts["facts"].setdefault(basis, {}).setdefault(ours[concept] if basis == "us-gaap" else concept, {"units": {}})
        for unit, rows in entry["units"].items():
            target["units"].setdefault(unit, []).extend(rows)
    return facts


def company(old=("us-gaap", "USD"), split=1, shared=True):
    """20-F filings of 2017-2019 under `old`, from 2021 on IFRS in USD; `shared`: the first of these shows 2019 again."""
    facts = {"cik": int(CIK), "facts": {}}
    filing(facts, [2017, 2018, 2019], old[1], old[0])
    filing(facts, [2019, 2020, 2021] if shared else [2020, 2021], split=split)
    for year in (2022, 2023, 2024, 2025):
        filing(facts, [year - 1, year], split=split)
    return facts


def stored(facts):
    return base.stored({**facts, "facts": {"ifrs-full": facts["facts"]["ifrs-full"]}})


class BreakTest(TestCase):
    def extend(self, facts, document=None):
        document = document or stored(facts)
        before = deepcopy(document)
        updated = breaks.extend(document, CIK, facts, NOW)
        self.assertEqual(document, before)
        if updated:
            self.assertEqual({**updated, "generatedAt": 0}, {**before, "generatedAt": 0, "earlier": updated["earlier"]})
            self.assertIsNone(breaks.extend(updated, CIK, facts, NOW))
        return updated

    def test_years_under_another_standard_get_their_own_block(self):
        facts = company()
        updated = self.extend(facts)
        block, = updated["earlier"]
        self.assertEqual((block["changed"], block["standard"], block["currency"]), (["standard"], "us-gaap", "USD"))
        self.assertEqual(block["annual"]["end"], ["2017-12-31", "2018-12-31"])
        self.assertEqual(block["annual"]["fy"], [2017, 2018])
        expected = base.amounts("2018-12-31", False)
        self.assertEqual({name: block["annual"]["values"][name][1] for name in expected},
                         {name: round(value, 4) for name, value in expected.items()})

    def test_another_currency_stays_in_that_currency(self):
        updated = self.extend(company(("ifrs-full", "CAD")))
        block, = updated["earlier"]
        self.assertEqual((block["changed"], block["standard"], block["currency"]), (["currency"], "ifrs", "CAD"))
        self.assertEqual(block["annual"]["values"]["revenue"][0], base.amounts("2017-12-31", False)["revenue"])

    def test_both_changes_in_a_row(self):
        facts = company(("ifrs-full", "CAD"))
        for year in (2015, 2016):
            filing(facts, [year - 1, year], "EUR", "us-gaap")
        blocks = self.extend(facts)["earlier"]
        self.assertEqual([(b["changed"], b["annual"]["end"][0][:4], b["annual"]["end"][-1][:4]) for b in blocks],
                         [(["currency"], "2017", "2018"), (["standard", "currency"], "2014", "2016")])

    def test_a_convenience_translation_is_no_currency_of_the_company(self):
        facts = older.history()
        filing(facts, [2016], "CAD")
        self.assertIsNone(self.extend(facts))

    def test_eps_needs_the_shares_of_a_common_year(self):
        eps = {split: self.extend(company(split=split))["earlier"][0]["annual"]["values"]["epsBasic"] for split in (1, 2)}
        self.assertEqual(eps[2], [round(value / 2, 4) for value in eps[1]])
        for facts, document in ((company(shared=False), None), (company(), {
                **stored(company()), "adrRatio": {"epsFactor": 1, "basis": "Yahoo"}})):
            values = self.extend(facts, document)["earlier"][0]["annual"]["values"]
            self.assertNotIn("epsBasic", values)
            self.assertIn("netIncome", values)
        document = {**stored(company()), "adrRatio": {"epsFactor": 5, "basis": "ADR"}}
        self.assertEqual(self.extend(company(), document)["earlier"][0]["annual"]["values"]["epsBasic"],
                         [round(value * 5, 4) for value in eps[1]])

    def test_an_eps_filed_in_cents_stays_blank(self):
        facts = company()
        for rows in (facts["facts"]["us-gaap"][name]["units"]["USD/shares"]
                     for name in ("EarningsPerShareBasic", "EarningsPerShareDiluted")):
            for row in rows:
                row["val"] *= 100
        self.assertNotIn("epsBasic", self.extend(facts)["earlier"][0]["annual"]["values"])

    def test_growth_and_a_refresh_never_mix_them_in(self):
        facts = company()
        document = stored(facts)
        updated = self.extend(facts, document)
        self.assertEqual(growth.financials_blocks(updated, NOW.date(), symbol="FPI"),
                         growth.financials_blocks(document, NOW.date(), symbol="FPI"))
        self.assertEqual(fin.read_sections(updated)["annual"], fin.read_sections(document)["annual"])
        payload = base.yahoo(({"2025-12-31": base.amounts("2025-12-31", False)}, {}), "USD")
        refreshed, _ = fin.update_document(updated, payload, "FPI", NOW)
        self.assertEqual(refreshed["earlier"], updated["earlier"])

    def test_nothing_older_or_another_issuer(self):
        facts = older.history()
        self.assertIsNone(self.extend(facts))
        self.assertIsNone(breaks.extend(stored(company()), "0000000001", company(), NOW))


class JobTest(TestCase):
    setUp, files = corrected.JobTest.setUp, corrected.JobTest.files

    def test_the_archive_pass_writes_the_block(self):
        facts = company()
        self.files({"FPI": stored(facts), "TWO": base.blank(base.stored(), "annual", "2025-12-31", "equity")})
        client = base.Client({"FPI": facts, "TWO": base.company()})
        client.archive = mock.Mock(company_facts=mock.Mock(side_effect=lambda cik: facts if cik == CIK else base.company()))
        job.run(self.report, self.out, NOW, client, mock.Mock(side_effect=AssertionError))
        document = json.loads((self.out / "FPI.json").read_text())
        self.assertEqual(document["earlier"][0]["annual"]["end"], ["2017-12-31", "2018-12-31"])
        self.assertEqual(document["annual"]["end"][0], "2019-12-31")


if __name__ == "__main__":
    main()

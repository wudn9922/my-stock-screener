"""Periods from before the first stored one: only where the stored series proves to be SEC's, on its own definition and share basis."""
from copy import deepcopy
from pathlib import Path
import unittest

import _test_paths  # noqa: F401
import build_financials as fin
import sec_bank_revenue as bank
import sec_history_heal as history
import sec_older_periods as older
from test_sec_history_heal import FILED, WITH_Q4, YEARS, chart
from test_sec_quarter_append import CIK, NOW, TAGS, company, stored, year

LONG = [year(number) for number in range(2015, 2026)]
RECENT = LONG[-4:]


def yahoo(document, **columns):
    """The file as Yahoo wrote it, with other figures per year."""
    result = deepcopy(document)
    for kind in ("annual", "quarterly"):
        result[kind]["src"] = ["yahoo"] * len(result[kind]["end"])
    for name, value in columns.items():
        result["annual"]["values"][name] = [value] * len(result["annual"]["end"])
        result["quarterly"]["values"].pop(name, None)
    return result


class OlderPeriodsTests(unittest.TestCase):
    def heal(self, document, facts, splits=None):
        before = deepcopy(document)
        healed, _, codes = history.heal(document, "TEST", CIK, facts, NOW, splits)
        self.assertEqual(document, before)
        if healed:
            self.assertTrue(history.kept(document, healed))
        return healed or document, codes

    def test_a_short_file_gets_the_years_and_quarters_before_its_first_one(self):
        document = stored(WITH_Q4[-3:], RECENT)
        healed, _ = self.heal(document, company(FILED, LONG))
        full = stored(WITH_Q4, LONG)["annual"]
        self.assertEqual([healed["annual"][name] for name in full], list(full.values()))
        q = healed["quarterly"]
        self.assertEqual((q["end"], q["fq"], q["fy"][0]), ([row["end"] for row in WITH_Q4], [1, 2, 3, 4, 1, 2, 3, 4, 1, 2, 3], 2024))
        self.assertEqual(set(q["src"]), {"sec"})
        self.assertIsNone(history.heal(healed, "TEST", CIK, company(FILED, LONG), NOW)[0])

    def test_a_series_that_is_not_secs_is_not_continued(self):
        document = yahoo(stored(WITH_Q4[-3:], RECENT), netIncome=350_000_000)
        document["quarterly"]["values"]["netIncome"] = [80_000_000] * 3
        self.assertEqual(self.heal(document, company(FILED, LONG))[0]["annual"]["end"], document["annual"]["end"])

    def test_a_field_with_another_definition_stays_blank_in_the_older_years(self):
        document = yahoo(stored(WITH_Q4[-3:], RECENT), equity=7_000_000_000)
        healed, _ = self.heal(document, company(FILED, LONG))
        self.assertEqual(healed["annual"]["values"]["equity"], [None] * 7 + [7_000_000_000] * 4)
        self.assertEqual(healed["annual"]["values"]["netIncome"], [400_000_000] * 11)

    def lender(self):
        """Tags its fee line as revenue, its total only as two lines, and net income before preferred dividends."""
        facts = company(FILED, LONG)
        gaap = facts["facts"]["us-gaap"]
        revenue = gaap[TAGS["revenue"]]["units"]["USD"]
        for tag, share in ((bank.NET_INTEREST, .75), (bank.NONINTEREST, .25)):
            gaap[tag] = {"units": {"USD": [{**p, "val": p["val"] * share} for p in revenue]}}
        gaap[bank.DEPOSITS] = {"units": {"USD": []}}
        gaap[older.COMMON] = deepcopy(gaap[older.INCOME])
        for point in revenue:
            point["val"] *= .2
        for point in gaap[older.INCOME]["units"]["USD"]:
            point["val"] *= 1.1
        return bank.with_bank_revenue(facts)

    def test_a_bank_is_read_on_the_definitions_of_its_file(self):
        document = yahoo(stored(WITH_Q4[-3:], RECENT))
        healed, _ = self.heal(document, self.lender())
        values = healed["annual"]["values"]
        self.assertEqual((values["netIncome"], values["revenue"]), ([400_000_000] * 11, [4_000_000_000] * 11))
        self.assertEqual(healed["annual"][bank.COLUMN], [bank.CONCEPT] * 7 + [None] * 4)

    def test_a_revenue_no_line_explains_is_left_out_and_the_rest_is_added(self):
        document = yahoo(stored(WITH_Q4[-3:], RECENT), revenue=9_000_000_000)
        healed, _ = self.heal(document, self.lender())
        self.assertEqual(healed["annual"]["values"]["revenue"], [None] * 7 + [9_000_000_000] * 4)
        self.assertEqual(healed["annual"]["values"]["netIncome"], [400_000_000] * 11)

    def split_file(self):
        """The file is on the basis of a 4:1 split that only SEC's newest filing is on and no event explains."""
        document = yahoo(stored(WITH_Q4[-3:], RECENT))
        for kind in ("annual", "quarterly"):
            for name, factor in (("dilutedShares", 4), ("epsBasic", .25), ("epsDiluted", .25)):
                column = document[kind]["values"][name]
                column[:] = [value and value * factor for value in column]
        last = {**FILED[-1], "dilutedShares": 400_000_000, "epsBasic": .25, "epsDiluted": .25}
        return document, company([*FILED[:-1], last], LONG)

    def test_per_share_figures_need_the_split_that_explains_them(self):
        document, facts = self.split_file()
        healed, codes = self.heal(document, facts)
        self.assertEqual(healed["annual"]["values"]["netIncome"], [400_000_000] * 11)
        self.assertEqual(healed["annual"]["values"]["epsDiluted"], [None] * 7 + [1.0] * 4)
        self.assertEqual(healed["annual"][fin.BASIS_UNPROVEN], [1] * 7 + [None] * 4)
        splits = chart("2026-08-15", 4)
        again, _ = self.heal(healed, facts, splits)
        self.assertEqual(again["annual"]["values"]["epsDiluted"], [1.0] * 11)
        self.assertEqual(again["annual"]["values"]["dilutedShares"], [400_000_000] * 11)
        self.assertEqual((again["split"]["events"], splits.fetch_chart.call_count), ([["2026-08-15", 4]], 1))
        self.assertEqual(self.heal(document, facts, chart("2026-08-15", 4))[0]["annual"]["values"], again["annual"]["values"])

    def test_total_profit_continues_the_shareholders_profit_only_without_minority_owners(self):
        def facts(**extra):
            result = company(FILED, LONG)
            gaap = result["facts"]["us-gaap"]
            rows = gaap["NetIncomeLoss"]["units"]["USD"]
            old = [p for p in rows if p["filed"] < "2021"]
            gaap["NetIncomeLoss"]["units"]["USD"] = [p for p in rows if p["filed"] > "2021"]
            for tag, value in {"ProfitLoss": None, **extra}.items():
                gaap[tag] = {"units": {"USD": [{**p, "val": value or p["val"]} for p in old]}}
            return result
        document = stored(WITH_Q4[-3:], RECENT)
        ends = lambda payload: self.heal(document, payload)[0]["annual"]["end"][0][:4]     # noqa: E731
        common = {"NetIncomeLossAvailableToCommonStockholdersBasic": None}
        self.assertEqual(ends(facts()), "2016")         # the two were last seen as one figure in 2019
        self.assertEqual(ends(facts(**common)), "2015")
        self.assertEqual(ends(facts(NetIncomeLossAvailableToCommonStockholdersBasic=391_000_000,
                                    NetIncomeLossAttributableToNoncontrollingInterest=9_000_000)), "2019")

    def test_a_split_hidden_by_a_share_issue_moves_the_figures_filed_before_it(self):
        """AVGO: 281M shares, 383M after the merger, then ten for one; times ten the older count is not close to the newer."""
        day, tenfold = "2024-07-15", lambda row: {**row, "dilutedShares": 1_000_000_000}
        old = [{**row, "epsDiluted": 5.0, "epsBasic": 5.0, "dilutedShares": 70_000_000} for row in LONG[:-4]]
        facts = company([tenfold(row) for row in FILED], [*old, *map(tenfold, RECENT)])
        document = stored([tenfold(row) for row in WITH_Q4[-3:]], [tenfold(row) for row in RECENT])
        document["split"] = {"adjusted": True, "events": [[day, 10]]}
        for source in (None, chart(day, 10)):
            values = self.heal(document, facts, source)[0]["annual"]["values"]
            self.assertEqual((values["epsDiluted"], values["dilutedShares"][:7]), ([.5] * 7 + [4.0] * 4, [700_000_000] * 7))

    def test_a_spin_off_among_the_splits_does_not_move_older_figures(self):
        self.assertTrue(all(map(history.share_ratio, (10, 1.5, 1.25, 1.998, .4, .028571, .003333))))
        self.assertFalse(any(map(history.share_ratio, (1.7412, 1.973, 1.647))))     # DXC, DELL, a second-step conversion

    def test_a_corrected_file_is_asked_again(self):
        document = stored(WITH_Q4, YEARS)
        self.assertFalse(older.corrected(document, "2026-12-01"))
        document["quality"] = {"revisions": [{"kind": "eps-class", "seen": "2026-12-01"}]}
        self.assertTrue(older.corrected(document, "2026-12-01"))
        self.assertFalse(older.corrected(document, "2026-12-02"))

    def test_older_years_follow_a_bank_revenue_corrected_in_the_same_run(self):
        """The stored years hold the fee line; the older ones get the sum, as the corrected years do."""
        facts = company(FILED, LONG)
        gaap = facts["facts"]["us-gaap"]
        revenue = gaap[TAGS["revenue"]]["units"]["USD"]
        for tag, share in ((bank.NET_INTEREST, .75), (bank.NONINTEREST, .25)):
            gaap[tag] = {"units": {"USD": [{**p, "val": p["val"] * share} for p in revenue]}}
        gaap[bank.DEPOSITS] = {"units": {"USD": []}}
        for point in revenue:
            point["val"] *= .1
        document = stored(WITH_Q4[-3:], RECENT)
        for kind in ("annual", "quarterly"):
            document[kind]["values"]["revenue"] = [value * .1 for value in document[kind]["values"]["revenue"]]
        healed, _, _ = history.heal(document, "TEST", CIK, bank.with_bank_revenue(facts), NOW)
        self.assertEqual(healed["annual"]["values"]["revenue"], [4_000_000_000] * 11)
        self.assertEqual(healed["annual"][bank.COLUMN], [bank.CONCEPT] * 11)

    def test_the_notes_of_stored_periods_stay_with_their_periods(self):
        document = yahoo(stored(WITH_Q4[-3:], RECENT))
        note = {"epsBasic": {"class": "A"}}
        for kind in ("annual", "quarterly"):
            count = len(document[kind]["end"])
            document[kind]["epsClass"] = [None] * (count - 1) + [note]
            document[kind][fin.LINE_TOTALS] = [None] * (count - 1) + [{"operatingCashFlow": "a+b"}]
        healed, _ = self.heal(document, company(FILED, LONG))
        for kind in ("annual", "quarterly"):
            block, count = healed[kind], len(healed[kind]["end"])
            self.assertGreater(count, len(document[kind]["end"]))
            for name in ("epsClass", fin.LINE_TOTALS):
                self.assertEqual(len(block[name]), count)
                self.assertEqual([i for i, cell in enumerate(block[name]) if cell], [count - 1])

    def test_every_short_file_is_asked_once(self):
        self.assertTrue(older.short(stored(WITH_Q4, YEARS)))
        index = {fin.OLDER_PERIODS_KEY: {"rules": older.RULES, "asked": ["TEST"]}}
        self.assertEqual(older.asked(index), {"TEST"})
        index[fin.OLDER_PERIODS_KEY]["rules"] -= 1
        self.assertEqual(older.asked(index), set())
        self.assertIn("OLDER_PERIODS_KEY: index[OLDER_PERIODS_KEY]", Path(fin.__file__).read_text())


if __name__ == "__main__":
    unittest.main()

"""Totals that a filing states only as two lines: added up inside one filing, proven, and only into empty cells."""
from copy import deepcopy
from datetime import timedelta
import unittest

import _test_paths  # noqa: F401
import sec_history_heal as history
import sec_line_totals as totals
from test_sec_history_heal import FILED, ROWS, WITH_Q4, YEARS, blank
from test_sec_quarter_append import CIK, NOW, TAGS, company, stored

PER = "USD/shares"
YEAR, QUARTER = YEARS[-1]["end"], ROWS[-1]["end"]
CONTINUING, DISCONTINUED = "IncomeLossFromContinuingOperationsPer{}Share", "IncomeLossFromDiscontinuedOperationsNetOfTaxPer{}Share"
CASH = {"Operating": 500, "Investing": -300, "Financing": -150}
_, CASH_PART, CASH_OTHER = totals.CASH["Operating"]


def points(facts, tag, unit=PER, end=None):
    found = facts["facts"]["us-gaap"].setdefault(tag, {"units": {unit: []}})["units"][unit]
    return found if end is None else [p for p in found if p["end"] == end]


def move(facts, source, end, lines, unit=PER):
    """The facts of one tag at a period end become facts of other tags ({tag: value}, None leaves the line out)."""
    column = points(facts, source, unit)
    moved = [p for p in column if p["end"] == end]
    column[:] = [p for p in column if p["end"] != end]
    for tag, value in lines.items():
        if value is not None:
            points(facts, tag, unit).extend({**p, "val": value} for p in moved)
    return moved


def split_eps(facts, end, continuing, discontinued):
    for name, suffix in (("epsDiluted", "Diluted"), ("epsBasic", "Basic")):
        move(facts, TAGS[name], end, {CONTINUING.format(suffix): continuing, DISCONTINUED.format(suffix): discontinued})
    return facts


class LineTotalsTests(unittest.TestCase):
    def setUp(self):
        self.full = stored(WITH_Q4, YEARS)
        self.facts = company(FILED, YEARS)
        self.facts["facts"]["us-gaap"][totals.SHARES["epsBasic"][0]] = deepcopy(
            self.facts["facts"]["us-gaap"][TAGS["dilutedShares"]])

    def heal(self, document, facts):
        before = deepcopy(document)
        healed, _, codes = history.heal(document, "TEST", CIK, facts, NOW)
        self.assertEqual(document, before)
        if healed:
            self.assertTrue(history.kept(document, healed))
            self.assertIsNone(history.heal(healed, "TEST", CIK, facts, NOW)[0])
        return healed or document, codes

    def eps(self, facts, kind="annual", end=YEAR, document=None):
        healed, _ = self.heal(document or blank(self.full, kind, end, *totals.EPS), facts)
        i = healed[kind]["end"].index(end)
        return tuple(healed[kind]["values"][name][i] for name in ("epsBasic", "epsDiluted")), {
            name: (healed[kind].get(name) or [None] * 99)[i] for name in (totals.COLUMN, "epsFiling")}

    def test_both_lines_of_one_filing_are_the_eps_and_say_so(self):
        found, notes = self.eps(split_eps(self.facts, YEAR, 3.2, .81))
        self.assertEqual(found, (4.01, 4.01))
        concept = f"{CONTINUING.format('Diluted')}+{DISCONTINUED.format('Diluted')}"
        self.assertEqual(notes[totals.COLUMN]["epsDiluted"], concept)
        self.assertEqual((notes["epsFiling"]["concept"], notes["epsFiling"]["end"]), (concept, YEAR))

    def test_the_sum_has_to_be_net_income_over_shares(self):
        for lines in ((3.2, .6), (-3.2, -.8), (4.2, .8)):
            facts = split_eps(deepcopy(self.facts), YEAR, *lines)
            self.assertEqual(self.eps(facts)[0], (None, None), lines)

    def test_garbage_lines_that_cancel_out_are_refused(self):
        rows = [*FILED[:-1], {**FILED[-1], "netIncome": 400_000, "epsBasic": 0, "epsDiluted": 0}]
        facts, document = company(rows, YEARS), stored([*WITH_Q4[:-1], rows[-1]], YEARS)
        facts["facts"]["us-gaap"][totals.SHARES["epsBasic"][0]] = deepcopy(facts["facts"]["us-gaap"][TAGS["dilutedShares"]])
        split_eps(facts, QUARTER, -40000, 40000)
        document = blank(document, "quarterly", QUARTER, *totals.EPS)
        self.assertEqual(self.eps(facts, "quarterly", QUARTER, document)[0], (None, None))

    def test_lines_of_two_filings_are_not_added(self):
        facts = split_eps(self.facts, YEAR, 3.2, .8)
        for suffix in ("Basic", "Diluted"):
            for point in points(facts, DISCONTINUED.format(suffix)):
                point["accn"] = f"{CIK}-26-000999"
        amount = "IncomeLossFromDiscontinuedOperationsNetOfTax"
        points(facts, amount, "USD").extend({**p, "val": 80_000_000} for p in points(facts, TAGS["netIncome"], "USD", YEAR))
        self.assertEqual(self.eps(facts)[0], (None, None))

    def test_the_continuing_line_alone_needs_a_period_without_a_discontinued_result(self):
        facts = split_eps(self.facts, YEAR, 4.0, None)
        points(facts, "IncomeLossFromContinuingOperations", "USD").extend(deepcopy(points(facts, TAGS["netIncome"], "USD", YEAR)))
        lines = totals.Lines(facts, NOW.date())
        key = next(key for key in lines.of(CONTINUING.format("Diluted"), PER))
        self.assertEqual(totals.stated_eps(lines, "epsDiluted", key)[:2], (4.0, CONTINUING.format("Diluted")))
        for point in points(facts, "IncomeLossFromContinuingOperations", "USD"):
            point["val"] -= 50_000_000
        self.assertEqual(totals.stated_eps(totals.Lines(facts, NOW.date()), "epsDiluted", key), "discontinued-unknown")

    def test_a_filed_total_of_a_loss_without_a_diluted_count_is_proven_with_the_basic_one(self):
        lost = {**FILED[-1], "netIncome": -100_000_000, "epsBasic": -1.0, "epsDiluted": None, "dilutedShares": None}
        facts = company([*FILED[:-1], lost], YEARS)
        shares = points(company(FILED, YEARS), TAGS["dilutedShares"], "shares")
        facts["facts"]["us-gaap"][totals.SHARES["epsBasic"][0]] = {"units": {"shares": shares}}
        document = blank(stored([*WITH_Q4[:-1], lost], YEARS), "quarterly", QUARTER, "epsBasic")
        found, notes = self.eps(facts, "quarterly", QUARTER, document)
        self.assertEqual((found, notes[totals.COLUMN]), ((-1.0, None), None))
        for point in points(facts, totals.SHARES["epsBasic"][0], "shares", QUARTER):
            point["val"] /= 1000            # tagged in thousands
        self.assertEqual(self.eps(facts, "quarterly", QUARTER, document)[0], (-1.0, None))
        for point in points(facts, TAGS["epsBasic"], PER, QUARTER):
            point["val"] = 1.0              # the wrong sign
        self.assertEqual(self.eps(facts, "quarterly", QUARTER, document)[0], (None, None))

    def cash(self, change=50, other=-20, end=YEAR, **moved):
        """A statement of the year whose operating cash flow is filed as continuing 520 and discontinued -20."""
        facts = self.facts
        gaap, year = facts["facts"]["us-gaap"], points(facts, TAGS["netIncome"], "USD", end)
        for name, value in ((CASH_PART, 520), (CASH_OTHER, other), (totals.CHANGE[0], change),
                            *((totals.CASH[name][0], CASH[name]) for name in ("Investing", "Financing")), *moved.items()):
            if value is not None:
                gaap[name] = {"units": {"USD": [{**p, "val": value} for p in year]}}
        healed, _ = self.heal(self.full, facts)
        return dict(zip(healed["annual"]["end"], healed["annual"]["values"].get("operatingCashFlow") or [None] * 2, strict=True))[YEAR]

    def test_operating_cash_flow_has_to_close_the_cash_flow_statement(self):
        self.assertEqual(self.cash(), 500)
        self.assertIsNone(self.cash(change=70, **{totals.CASH["Investing"][2]: 5}))
        self.assertIsNone(self.cash(change=90))

    def test_a_continuing_line_that_already_holds_the_discontinued_one_is_the_total(self):
        self.assertEqual(self.cash(change=70), 520)
        self.assertEqual(self.cash(change=70, other=None), 520)

    def test_a_quarter_is_the_year_to_date_minus_the_stored_quarters(self):
        first, second = (f"2026-{end}" for end in ("03-31", "06-30"))
        gaap, income = self.facts["facts"]["us-gaap"], points(self.facts, TAGS["netIncome"], "USD")
        base = {end: points(self.facts, TAGS["netIncome"], "USD", end)[0] for end in (first, second)}
        half = {**base[second], "start": base[first]["start"]}
        income.append({**half, "val": 200_000_000})
        for name, values in ((CASH_PART, (520, 1100)), (CASH_OTHER, (-20, -50)), (totals.CHANGE[0], (50, 600)),
                             (totals.CASH["Investing"][0], (-300, -300)), (totals.CASH["Financing"][0], (-150, -150))):
            gaap[name] = {"units": {"USD": [{**point, "val": value} for point, value in zip((base[first], half), values, strict=True)]}}
        healed, _ = self.heal(self.full, self.facts)
        self.assertEqual(healed["quarterly"]["values"]["operatingCashFlow"][-3:-1], [500, 550])

    def test_total_assets_are_total_liabilities_and_equity(self):
        document = blank(self.full, "quarterly", QUARTER, "totalAssets")
        move(self.facts, TAGS["totalAssets"], QUARTER, {totals.CLAIMS: 9_100_000_000}, "USD")
        healed, _ = self.heal(document, self.facts)
        self.assertEqual(healed["quarterly"]["values"]["totalAssets"][-1], 9_100_000_000)
        self.assertEqual(healed["quarterly"][totals.COLUMN][-1], {"totalAssets": totals.CLAIMS})
        for point in points(self.facts, totals.CLAIMS, "USD"):
            point["val"] = 9_100_000        # thousands
        self.assertIsNone(self.heal(document, self.facts)[0]["quarterly"]["values"]["totalAssets"][-1])

    def test_figures_filed_before_a_split_come_onto_the_basis_of_the_file(self):
        document = deepcopy(self.full)
        for kind in ("annual", "quarterly"):
            for name, factor in (("dilutedShares", 2), ("epsBasic", .5), ("epsDiluted", .5)):
                column = document[kind]["values"][name]
                column[:] = [value and value * factor for value in column]
        document["split"] = {"events": [["2026-11-02", 2]]}
        document = blank(document, "annual", YEAR, *totals.EPS)
        self.assertEqual(self.eps(split_eps(self.facts, YEAR, 3.2, .8), document=document)[0], (2.0, 2.0))

    def test_a_gap_checked_before_the_rule_is_asked_again_once(self):
        document, today = blank(self.full, "annual", YEAR, *totals.EPS), NOW.date()
        targets = history.gaps(document)
        old = {"on": today.isoformat(), "gaps": {"not-reported": targets}, "revenueRules": history.RULES["revenueRules"][0]}
        self.assertTrue(history.due(document, old, today))
        new = history.gap_entry(document, dict.fromkeys(targets, "not-reported"), today)
        self.assertFalse(history.due(document, new, today + timedelta(days=30)))
        only = {**new, "gaps": {"not-reported": ["a:2025-12-31:netIncome"]}}
        self.assertEqual(history.rules_of(only["gaps"]["not-reported"]), {})


if __name__ == "__main__":
    unittest.main()

"""Years SEC has under another tag or form: taken only where another filed figure proves them."""
from copy import deepcopy
import unittest

import _test_paths  # noqa: F401
import sec_history_heal as history
import sec_line_totals as line_totals
import sec_lost_years as lost
from test_sec_history_heal import FILED
from test_sec_quarter_append import CIK, NOW, TAGS, company, quarter, stored, year

LONG = [year(number) for number in range(2015, 2026)]
REVENUE = TAGS["revenue"]
WITH_Q4 = [quarter(f"{number}-{end}") for number in range(2020, 2026) for end in ("03-31", "06-30", "09-30", "12-31")]


def usd(facts, tag):
    return facts["facts"]["us-gaap"].setdefault(tag, {"units": {"USD": []}})["units"]["USD"]


def move(facts, tag, other, moved):
    """The points a report has under `tag` go under `other` where moved(point)."""
    rows = usd(facts, tag)
    usd(facts, other).extend(p for p in rows if moved(p))
    rows[:] = [p for p in rows if not moved(p)]


class LostYearsTests(unittest.TestCase):
    def heal(self, facts, document=None):
        healed, _, _ = history.heal(document or stored(WITH_Q4[-3:], LONG[-4:]), "TEST", CIK, facts, NOW)
        return healed or document or stored(WITH_Q4[-3:], LONG[-4:])

    def years(self, facts, name="netIncome"):
        block = self.heal(facts)["annual"]
        return [end[:4] for end, value in zip(block["end"], block["values"][name], strict=True) if value is not None]

    def common(self, *extra):
        """Reports filed before 2020-06 have the common shareholders' income only; a later one repeats three of their years."""
        facts = company(FILED, LONG)
        move(facts, lost.INCOME, lost.COMMON, lambda p: p["filed"] < "2020-06")
        later = next(p for p in usd(facts, lost.INCOME) if p["end"] == "2021-12-31")
        usd(facts, lost.INCOME).extend({**later, **{name: p[name] for name in ("start", "end", "val")}}
                                       for p in [*usd(facts, lost.COMMON)] if p["end"][:4] in ("2017", "2018", "2019")
                                       and int(p["filed"][:4]) == int(p["end"][:4]) + 1)
        for tag, value in extra:
            usd(facts, tag).extend({**p, "val": value} for p in usd(facts, lost.COMMON))
        return facts

    def test_common_income_is_net_income_where_another_filing_or_the_tax_line_says_so(self):
        everything = [str(number) for number in range(2015, 2026)]
        self.assertEqual(self.years(company(FILED, LONG)), everything)
        facts = self.common()
        self.assertEqual(self.years(facts), everything)
        # A preferred dividend lies between the two, unless pre-tax profit less tax is the figure to the dollar
        preferred = ("PreferredStockDividendsIncomeStatementImpact", 5_000_000)
        self.assertNotIn("2016", self.years(self.common(preferred)))
        parts = [(TAGS["pretaxIncome"], 500_000_000), (TAGS["taxProvision"], 100_000_000)]
        self.assertIn("2016", self.years(self.common(preferred, *parts)))
        self.assertNotIn("2016", self.years(self.common(preferred, (parts[0][0], 501_000_000), parts[1])))

    def test_common_income_that_differs_from_the_net_income_filed_elsewhere_is_left_out(self):
        facts = self.common()
        for p in usd(facts, lost.COMMON):
            p["val"] -= 5_000_000
        self.assertNotIn("2016", self.years(facts))

    def test_twenty_f_years_of_a_company_that_files_ten_ks_now(self):
        facts = company(FILED, LONG)
        for concept in facts["facts"]["us-gaap"].values():
            for rows in concept["units"].values():
                for p in rows:
                    if p["filed"] < "2020-06":
                        p["form"] = "20-F"
        self.assertIn("2016", self.years(deepcopy(facts)))
        point = next(p for p in usd(lost.with_domestic_forms(facts), lost.INCOME) if p["end"] == "2016-12-31")
        self.assertEqual((point["form"], lost.filed_form(point)), ("10-K", "20-F"))
        # Dollars next to another currency are a convenience translation
        assets = facts["facts"]["us-gaap"][TAGS["totalAssets"]]["units"]
        assets["CNY"] = [{**p, "val": p["val"] * 7} for p in assets["USD"] if p["form"] == "20-F"]
        self.assertNotIn("2016", self.years(facts))
        # Still a foreign filer: nothing is read as a 10-K
        for p in usd(facts, lost.INCOME):
            p["form"] = "20-F"
        self.assertIs(lost.with_domestic_forms(facts), facts)

    def test_sales_by_kind_are_the_revenue_of_the_years_before(self):
        goods = "SalesRevenueGoodsNet"
        facts = company(FILED, LONG)
        move(facts, REVENUE, goods, lambda p: p["filed"] < "2020-06")
        self.assertNotIn("2016", self.years(facts, "revenue"))      # no period is in both: nothing proves it
        usd(facts, goods).extend(p for p in usd(facts, REVENUE) if p["end"] < "2023")
        self.assertIn("2016", self.years(facts, "revenue"))
        other = deepcopy(facts)
        usd(other, "SalesRevenueServicesNet").extend({**p, "val": p["val"] * 2} for p in usd(facts, goods) if p["end"] == "2016-12-31")
        self.assertNotIn("2016", self.years(other, "revenue"))      # another line of that report is larger
        self.assertIn("2017", self.years(other, "revenue"))
        # A smaller service line is STILL a second line of this filing.
        for r in usd(other, "SalesRevenueServicesNet"):
            r["val"] = 1
        self.assertNotIn("2016", self.years(other, "revenue"))
        next(p for p in usd(facts, goods) if p["end"] == "2021-12-31")["val"] *= .9
        self.assertNotIn("2016", self.years(facts, "revenue"))      # a part of the revenue, not all of it

    def test_legacy_annual_requires_original_not_comparative_amended_or_ytd(self):
        original = {"start":"2015-01-01","end":"2015-12-31","filed":"2016-02-01","accn":"0000000010-16-000001","form":"10-K"}
        self.assertTrue(lost.legacy_as_filed(original))
        for change in ({"filed":"2017-02-01"},{"form":"10-K/A"},{"start":"2015-04-01"},{"segment":"ABC"}):
            self.assertFalse(lost.legacy_as_filed({**original, **change}))

    def test_blanks_are_filled_from_the_nearest_stored_figure_outwards(self):
        facts = company(FILED, LONG)
        document = stored(WITH_Q4[-3:], LONG)
        document["annual"]["values"]["revenue"][:-2] = [None] * (len(LONG) - 2)
        self.assertNotIn(None, self.heal(facts, document)["annual"]["values"]["revenue"])

    def test_cash_flow_closes_on_the_balances_of_both_ends(self):
        cash = "CashAndCashEquivalentsAtCarryingValue"
        filing = {"accn": "0000000001-26-000001", "form": "10-K", "filed": "2026-02-01", "fy": 2025, "fp": "FY"}
        flows = {name: value for name, value in zip(("Operating", "Investing", "Financing"), (400, -250, -100), strict=True)}

        def lines(opening):
            gaap = {line_totals.CASH[name][1]: {"units": {"USD": [{**filing, "start": "2025-01-01", "end": "2025-12-31", "val": value * 10**6}]}}
                    for name, value in flows.items()}
            gaap[cash] = {"units": {"USD": [{**filing, "end": end, "val": value * 10**6}
                                              for end, value in (("2024-12-31", opening), ("2025-12-31", 80))]}}
            return line_totals.Lines({"facts": {"us-gaap": gaap}}, NOW.date())
        key = ("2025-01-01", "2025-12-31", filing["accn"], "10-K")
        self.assertEqual(line_totals.stated_cash(lines(30), key), (400 * 10**6, line_totals.CASH["Operating"][1]))
        self.assertIsNone(line_totals.stated_cash(lines(20), key))


if __name__ == "__main__":
    unittest.main()

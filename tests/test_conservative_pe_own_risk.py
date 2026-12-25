"""Sizes for a company's own risk: a lower gross margin that stays, and one product that is no longer sold."""
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q

ENDS = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
TODAY = date(2026, 12, 23)
TENK = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000026/aapl.htm"
SALES = {"url": TENK, "date": "2026-02-12", "periodEnd": "2025-12-31", "revenue": 1e9,
         "products": {"Dermatology": 2e8, "Pain And Sedation": 1e8, "Vaccines": 3e8, "Diagnostics": 2.5e8, "Tiny": 1e6}}


def company(symbol="TEST", market="US", **baseline):
    return {"symbol": symbol, "market": market, "companyName": "Test Inc.", "baseline": dict(
        dict(eps=10, basis="ttm", end=ENDS[-1], annualEnd="2025-12-31", currency="USD", shareBasis="us-reported",
             adrRatio=None), **baseline)}


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def write(self, symbol="TEST", ends=ENDS, **values):
        values = dict(dict(revenue=[100] * 5, grossProfit=[50] * 5, netIncome=[16] * 5, pretaxIncome=[20] * 5), **values)
        Path(self.folder, f"{symbol}.json").write_text(json.dumps(
            {"currency": "USD", "quarterly": {"end": list(ends), "values": values}}))


class MarginTest(Base):
    def receipts(self, today=TODAY, **baseline):
        return q.margin_receipts(company(**baseline), today, financials=self.folder)

    def test_a_margin_that_just_dropped_is_sized_as_a_year_at_that_margin(self):
        self.write(grossProfit=[50, 50, 50, 50, 40])
        row, = self.receipts()
        # 190 of gross profit becomes 160; four fifths of the 30 lost would have reached net income of 64.
        self.assertEqual((row["kind"], row["cap"], row["number"], row["period"]), ("margin-now", .375, "37.5%", "2026Q3"))
        self.assertTrue(q.contextual_number(row["excerpt"], "37.5%"))
        self.assertIn("40.0%", row["excerpt"])

    def test_small_drop_with_material_earnings_effect(self):
        for gross, profit, expected in (([13.8, 13.7, 12.6, 12.7, 12.3], 6.73, .078),
                                        ([38.9, 39.8, 39.1, 37.7, 36.7], 26.2, .062)):
            self.write(grossProfit=gross, pretaxIncome=[profit]*5, netIncome=[profit*.8]*5)
            row, = self.receipts()
            self.assertEqual(row["cap"], expected)
            self.assertIn("約一半", row["excerpt"])
            with patch.object(q, "margin_year_receipts", return_value=[{"kind": "margin-year"}]):
                self.assertIn({"kind": "margin-year"}, q.own_size_receipts(company(), TODAY, financials=self.folder))
        self.write(grossProfit=[36.4, 40, 40, 40, 37.2])
        self.assertEqual(self.receipts(), [])

    def test_no_row_without_a_clear_and_recent_drop(self):
        for case in (dict(grossProfit=[50, 50, 50, 50, 49]),  # below 5%
                     dict(grossProfit=[38, 50, 50, 50, 40]),  # the same season was no better a year ago
                     dict(grossProfit=[95, 95, 95, 95, 80]),  # a service company
                     dict(grossProfit=[50, 50, None, 50, 40]), dict(netIncome=[16, -60, 16, 16, 16], grossProfit=[50] * 4 + [40]),
                     dict(grossProfit=[50] * 4 + [40], ends=[ENDS[0], "2025-10-31", *ENDS[2:]])):
            self.write(**case)
            self.assertEqual(self.receipts(), [], case)
        self.write(grossProfit=[50] * 4 + [40])
        self.assertEqual(self.receipts(today=date(2027, 3, 1)), [])
        self.assertEqual(self.receipts(end="2026-06-30"), [])
        self.write(grossProfit=[50] * 4 + [10])
        row, = self.receipts()
        self.assertEqual(row["cap"], .5)
        self.assertIn("上限", row["excerpt"])

    def test_a_us_company_without_gross_profit_uses_its_pre_tax_margin(self):
        bare = dict(grossProfit=[None] * 5, pretaxIncome=[20, 20, 20, 20, 15])
        self.write(**bare)
        row, = self.receipts()
        # 75 before tax becomes 60; 64 of net income keeps 85% of it.
        self.assertEqual((row["kind"], row["number"]), ("margin-now", "20.0%"))
        self.assertIn("稅前利益率 15.0%", row["excerpt"])
        self.assertNotIn("毛利率", row["excerpt"])
        # One quarter's huge charge is not a new normal, and Taiwan's history does not support this size.
        self.write(**dict(bare, pretaxIncome=[20, 20, 20, 20, 5]))
        self.assertEqual(self.receipts(), [])
        self.write("1234.TW", **bare)
        self.assertEqual(q.margin_receipts(company("1234.TW", "TW"), TODAY, financials=self.folder), [])


class OneOffTest(Base):
    def test_two_distinct_items_in_one_sentence(self):
        self.write()
        body = "A gain on sale of $0.12 per share and a discrete tax benefit of $0.10 per diluted share."
        row = dict(url=TENK, date="2026-11-01", body=body)
        receipt, = q.one_off_receipts(company(), TODAY, [row], financials=self.folder)
        self.assertEqual(receipt["cap"], .022)

    def test_only_current_disclosed_benefits_count_once(self):
        self.write()
        item = "Net income included a non-recurring benefit of $68 million, $0.15 per diluted share, for tariff refunds."
        row = dict(url=TENK, date="2026-11-01", body=" ".join([
            item, item, "Net income was $2.35 per share including a one-time gain.",
            "Prior year tax benefit of $0.25 per share.", "One-time charge of $0.20 per share.",
            "Year to date tax benefit of $0.45 per share.", "A discrete tax benefit of $0.05 per share."]))
        result, = q.one_off_receipts(company(), TODAY, [row], financials=self.folder)
        self.assertEqual(result["cap"], .02)
        self.assertEqual(result["excerpt"].count("0.15"), 1)
        self.assertFalse(q.one_off_receipts(company(eps=21.92), TODAY, [row], financials=self.folder))


class InterestTest(Base):
    def rows(self, today=TODAY, **values):
        self.write(**dict(dict(totalDebt=[1000] * 5, equity=[500] * 5, totalAssets=[2000] * 5, costOfRevenue=[50] * 5), **values))
        return q.interest_receipts(company(), today, financials=self.folder)

    def test_one_more_point_on_all_debt_is_sized_after_tax(self):
        row, = self.rows()
        # One point on 1,000 is 10, of which 80% would have reached net income of 64.
        self.assertEqual((row["kind"], row["source"], row["number"], row["cap"]),
                         ("interest-cost", "official-quarterly-debt", "12.5%", .125))
        self.assertTrue(q.contextual_number(row["excerpt"], "12.5%"))
        prompt = pe.build_prompt(company(), q.EvidenceNews([], [row]), None)[0]
        self.assertIn("An interest-cost quantitativeSource", prompt)
        chosen = pe.chosen_scenario({"affectedEarningsRatio": .125}, [row])
        self.assertEqual(chosen[0], row)

    def test_nothing_for_little_debt_a_loss_a_lender_or_old_figures(self):
        for case in (dict(totalDebt=[100] * 5), dict(totalDebt=[None] * 5), dict(totalDebt=[9000] * 5),
                     dict(netIncome=[-1] * 5), dict(costOfRevenue=[None] * 5, totalAssets=[6000] * 5)):
            self.assertEqual(self.rows(**case), [], case)
        self.assertEqual(self.rows(today=date(2027, 3, 1)), [])
        self.assertEqual(len(self.rows(costOfRevenue=[None] * 5)), 1)  # a landlord reports no cost of revenue

    def test_bad_years_at_their_cap_give_way_to_the_debt(self):
        self.rows()
        for cap, kinds in ((.5, ["interest-cost"]), (.3, ["interest-cost", "earnings-history"])):
            with patch.object(q, "earnings_history_receipts", return_value=[{"kind": "earnings-history", "cap": cap}]):
                found = q.interest_and_history_receipts(company(), TODAY, financials=self.folder)
            self.assertEqual([row["kind"] for row in found], kinds)
        self.rows(totalDebt=[0] * 5)
        with patch.object(q, "earnings_history_receipts", return_value=[{"kind": "earnings-history", "cap": .5}]):
            self.assertEqual(len(q.interest_and_history_receipts(company(), TODAY, financials=self.folder)), 1)


class DemandTest(Base):
    def receipts(self, today=TODAY, market="US", **baseline):
        symbol = "TEST" if market == "US" else "1234.TW"
        return q.demand_receipts(company(symbol, market, **baseline), today, financials=self.folder)

    def test_a_year_of_lower_revenue_is_multiplied_by_gross_profit_over_pretax_income(self):
        self.write()  # gross profit 200, pre-tax income 80: each percent of revenue takes 2.5 percent
        row, = self.receipts()
        self.assertEqual((row["kind"], row["cap"], row["number"], row["period"]), ("demand-drop", .125, "12.5%", "2026Q3"))
        self.assertTrue(q.contextual_number(row["excerpt"], "12.5%"))
        self.assertIn("年營收少 5.0%（全市場較差年度的減幅）", row["excerpt"])
        self.write("1234.TW")
        self.assertEqual(self.receipts(market="TW")[0]["cap"], .325)

    def test_thin_margins_use_market_discounts_before_the_cap(self):
        for market, multiple, expected in (("TW", 8.4, .403), ("US", 13, .423), ("TW", 6, .36),
                                            ("US", 6, .3), ("US", 26, None)):
            self.write("TEST" if market == "US" else "1234.TW", pretaxIncome=[50/multiple]*5)
            with patch.dict(q.DEMAND_MARKET, TW=.08):
                rows = self.receipts(market=market)
            if expected is None:
                self.assertFalse(rows)
                continue
            self.assertAlmostEqual(rows[0]["cap"], expected, delta=.0011)
            self.assertEqual("1.1 到 1.3" in rows[0]["excerpt"], multiple == 6 and market == "US")

    def test_the_company_s_own_worse_years_replace_the_market_size(self):
        ends = [f"{year}-{day}" for year in range(2016, 2027) for day in ("03-31", "06-30", "09-30", "12-31")][:43]
        sales = [100 * .9 ** (i // 4) for i in range(43)]
        self.write(ends=ends, revenue=sales, grossProfit=[v / 2 for v in sales], netIncome=[v * .2 for v in sales],
                   pretaxIncome=[v * .25 for v in sales])
        row, = self.receipts()
        self.assertEqual(row["cap"], .2)
        self.assertIn("年營收少 10.0%（公司自己較差年度的減幅，最近一次是截至 2026 年第 2 季的一年，少 10.0%）", row["excerpt"])

    def test_gross_profit_comes_from_the_cost_when_it_is_not_reported(self):
        self.write(grossProfit=[None] * 5, costOfRevenue=[50] * 5)
        self.assertEqual(self.receipts()[0]["cap"], .125)

    def test_nothing_where_the_sum_means_little(self):
        for case in (dict(grossProfit=[95] * 5), dict(pretaxIncome=[1] * 5), dict(grossProfit=[None] * 5),
                     dict(netIncome=[-1] * 5), dict(pretaxIncome=[60] * 5)):
            self.write(**case)
            self.assertEqual(self.receipts(), [], case)
        self.write()
        self.assertEqual(self.receipts(today=date(2027, 3, 1)), [])

    def test_revenue_already_falling_takes_the_size_of_falling_companies(self):
        self.write("1234.TW", grossProfit=[30] * 5, revenue=[120, 100, 100, 100, 100])  # 16.7% below a year ago
        row, = self.receipts(market="TW")
        self.assertEqual(row["cap"], .225)
        self.assertIn("年營收少 15.0%（最近一季營收已比去年同季少 16.7%", row["excerpt"])
        self.assertNotIn("不代表營收已經下滑", row["excerpt"])
        self.write("1234.TW", grossProfit=[90] * 5, revenue=[120, 100, 100, 100, 100])  # costs that move with revenue
        self.assertEqual(self.receipts(market="TW"), [])
        self.write("1234.TW", grossProfit=[30] * 5, revenue=[103, 100, 100, 100, 100])
        self.assertIn("不代表營收已經下滑", self.receipts(market="TW")[0]["excerpt"])

    def test_the_prompt_asks_for_the_chain_and_puts_it_before_past_bad_years(self):
        self.write()
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="Test orders slow")]
        with patch.object(pe, "reported_trend", return_value=None):
            prompt, _, _ = pe.build_prompt(company(), q.EvidenceNews(news, self.receipts()), None)
        self.assertIn("A demand-drop quantitativeSource", prompt)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)


class SoldBusinessTest(Base):
    def test_a_year_holding_a_sold_business_gets_one_size_without_that_gain(self):
        base = dict(revenue=[400e6] * 5, grossProfit=[200e6] * 5, pretaxIncome=[125e6] * 5, taxProvision=[25e6] * 5)
        self.write(**base, netIncome=[100e6, 100e6, 700e6, 100e6, 100e6])
        row, = q.own_size_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual((row["kind"], row["number"], row["cap"]), ("other-income", "60.0%", .6))
        self.assertIn("近四季淨利 1,000 百萬美元，其中 600 百萬美元（60.0%）是截至 2026-03-31 那季", row["excerpt"])
        self.assertEqual(pe.chosen_scenario({"affectedEarningsRatio": .6}, [row])[0], row)
        self.assertEqual(q.interest_and_history_receipts(company(), TODAY, financials=self.folder), [])

        self.write(**base, netIncome=[100e6, 100e6, 700e6, 100e6, 100e6], totalDebt=[1e9, 1e9, 1e9, 3e9, 3e9],
                   interestExpense=[10e6, 10e6, 10e6, 10e6, 60e6])
        row, = q.own_size_receipts(company(), TODAY, financials=self.folder)
        # 150 more interest a year costs 120 after tax, 30 percent of the 400 that remain without the sale.
        self.assertEqual(row["number"], "72.0%")
        self.assertIn("新增的利息付滿一年", row["excerpt"])

    def test_a_year_that_earned_nothing_else_stops_at_the_cap(self):
        self.write(pretaxIncome=[0] * 5, taxProvision=[0, 0, 0, 0, -1], netIncome=[0, 0, 100e6, 0, 0], totalDebt=[1e9, 1e9, 1e9, 3e9, 3e9],
                   interestExpense=[10e6, 10e6, 10e6, 10e6, 60e6])
        row, = q.sold_business_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual(row["cap"], .8)
        self.assertIn("以八成為上限", row["excerpt"])

    def test_a_steady_gap_or_a_missing_quarter_is_no_sold_business(self):
        base = dict(pretaxIncome=[125e6] * 5)
        self.write(**base, taxProvision=[25e6] * 5, netIncome=[160e6] * 5)
        self.assertIsNone(q.sold_business(company(), TODAY, self.folder))
        self.write(**base, taxProvision=[25e6] * 4 + [None], netIncome=[100e6, 100e6, 700e6, 100e6, 100e6])
        self.assertIsNone(q.sold_business(company(), TODAY, self.folder))


class NewInterestTest(Base):
    def test_debt_already_borrowed_is_sized_by_its_own_interest(self):
        values = dict(revenue=[400e6] * 5, costOfRevenue=[200e6] * 5, netIncome=[80e6] * 5, pretaxIncome=[100e6] * 5,
                      interestExpense=[10e6] * 4 + [30e6], totalDebt=[1e9] * 3 + [3e9] * 2)
        self.write(**values)
        row, = q.interest_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual((row["kind"], row["number"]), ("interest-cost", "15.0%"))
        self.assertIn("照最近一季付利息，比近四季多付 60 百萬美元", row["excerpt"])
        self.write(**dict(values, totalDebt=[3e9] * 5))  # more interest without more debt: back to one point on the debt
        row, = q.interest_receipts(company(), TODAY, financials=self.folder)
        self.assertNotIn("照最近一季付利息", row["excerpt"])


class LastYearBaselineTest(Base):
    """A baseline that is still last year's report, with newer quarters on file."""
    YEARS = ["2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]

    def receipts(self, today=TODAY):
        return q.own_size_receipts(company(basis="annual", end="2025-12-31"), today, financials=self.folder)

    def test_newer_quarters_of_the_following_year_still_give_sizes(self):
        self.write(grossProfit=[50] * 4 + [40])
        self.assertIn("margin-now", [row["kind"] for row in self.receipts()])
        self.assertFalse(q.newest_quarters({"basis": "annual", "end": "2024-12-31"}, ENDS[-1]))
        self.assertFalse(q.newest_quarters({"basis": "annual", "end": ENDS[-1]}, ENDS[-1]))
        self.assertFalse(q.newest_quarters({"basis": "ttm", "end": "2026-06-30"}, ENDS[-1]))

    def test_a_large_charge_outside_the_business_leaves_the_business_as_the_size(self):
        self.write(ends=self.YEARS, revenue=[400e6] * 8, grossProfit=[200e6] * 8, operatingIncome=[100e6] * 5 + [80e6] * 2 + [60e6],
                   pretaxIncome=[90e6] * 7 + [-900e6], netIncome=[70e6] * 7 + [-800e6])
        row = self.receipts()[0]
        self.assertEqual((row["kind"], row["cap"], row["number"], row["period"]), ("margin-now", .2, "20.0%", "2026Q3"))
        self.assertIn("截至 2026-09-30 那季業外損失 960 百萬美元", row["excerpt"])
        self.write(ends=self.YEARS, revenue=[400e6] * 8, grossProfit=[200e6] * 8, operatingIncome=[100e6] * 7 + [-60e6],
                   pretaxIncome=[90e6] * 7 + [-900e6], netIncome=[70e6] * 7 + [-800e6])
        self.assertEqual(self.receipts(), [])  # the business itself loses money


class OwnYearTest(Base):
    ENDS = [f"{year}-{day}" for year in range(2016, 2027) for day in ("03-31", "06-30", "09-30", "12-31")][:43]

    def long(self, gross, **values):
        n = len(self.ENDS)
        self.write(ends=self.ENDS, **dict(dict(revenue=[100] * n, grossProfit=gross, netIncome=[16] * n, pretaxIncome=[20] * n), **values))

    def rows(self, today=TODAY, **baseline):
        return q.own_size_receipts(company(**baseline), today, financials=self.folder)

    def test_the_company_s_own_bad_year_for_its_margin_happens_again(self):
        low = [bool(i // 4 % 2) for i in range(43)]  # 40% and 50% take turns every year
        self.long([40 if v else 50 for v in low], netIncome=[10 if v else 18 for v in low])
        row = next(row for row in self.rows() if row["kind"] == "margin-year")
        # Five points on revenue of 400 is 20; four fifths of it would have reached net income of 64.
        self.assertEqual((row["number"], row["source"], row["period"]), ("25.0%", "official-quarterly-margin-year", "2026Q3"))
        self.assertTrue(q.contextual_number(row["excerpt"], "25.0%"))
        self.assertIn("最差的五分之一少 5.0 個百分點以上", row["excerpt"])
        self.assertEqual(pe.chosen_scenario({"affectedEarningsRatio": .25}, [row])[0], row)
        self.assertIn("A margin-year quantitativeSource", pe.build_prompt(company(), q.EvidenceNews([], [row]), None)[0])

    def test_use_the_larger_historical_loss_only_after_the_original_gate(self):
        low = [bool(i // 4 % 2) for i in range(43)]
        net = [10 if v else 18 for v in low]
        self.long([46 if v else 50 for v in low], netIncome=net)
        row, = q.margin_year_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual(row["number"], "25.0%")  # two points on a 20% pretax margin alone would give 10%
        self.assertIn("14 個時點，淨利的中位數實際年減 25.0%", row["excerpt"])
        self.assertNotIn("1.5 倍", row["excerpt"])
        self.long([49 if v else 50 for v in low], netIncome=net)  # only 2.5% before the adjustment
        self.assertFalse(q.margin_year_receipts(company(), TODAY, financials=self.folder))
        self.long([40 if v else 50 for v in low], netIncome=[17 if v else 18 for v in low])
        row, = q.margin_year_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual(row["number"], "25.0%")
        self.assertIn("按毛利率降幅換算", row["excerpt"])

    def test_fewer_than_three_usable_declines_keep_the_calculation(self):
        low = [bool(i // 4 % 2) for i in range(43)]
        self.long([46 if v else 50 for v in low], netIncome=[None] * 32 + [10 if v else 18 for v in low[32:]])
        row, = q.margin_year_receipts(company(), TODAY, financials=self.folder)
        self.assertEqual(row["number"], "10.0%")
        self.assertIn("1.5 倍以上", row["excerpt"])

    def test_no_bad_year_size_when_median_earnings_were_flat_or_higher(self):
        low = [i // 4 % 2 for i in range(43)]
        for service in (False, True):
            for profit in (10, 18):
                with self.subTest(service=service, profit=profit):
                    self.long([None] * 43 if service else [40 if v else 50 for v in low],
                              equity=[100] * 43, totalAssets=[300] * 43,
                              pretaxIncome=[16 if v else 20 for v in low] if service else [20] * 43,
                              netIncome=[profit if v else 10 for v in low])
                    self.assertEqual(q.margin_year_receipts(company(), TODAY, financials=self.folder), [])

    def test_pretax_bad_year_uses_tax_fallback_and_actual_loss_despite_negative_equity(self):
        low = [i // 4 % 2 for i in range(43)]
        self.long([None] * 43, equity=[-10] * 43, totalAssets=[900] * 43, pretaxIncome=[None] * 43,
                  netIncome=[10 if v else 18 for v in low], taxProvision=[6 if v else 2 for v in low])
        row, = [r for r in self.rows() if r["kind"] in ("pretax-year", "margin-year")]
        self.assertEqual((row["kind"], row["number"], row["source"]), ("pretax-year", "25.0%", q.PRETAX_YEAR_SOURCE))
        self.assertIn("稅前利益率", row["excerpt"])
        self.assertNotIn("毛利率", row["excerpt"])
        self.assertIn("約有三成", row["excerpt"])
        self.assertIn("43%", row["excerpt"])
        self.assertEqual(pe.chosen_scenario({"affectedEarningsRatio": .25}, [row])[0], row)
        self.assertIn("A pretax-year quantitativeSource", pe.build_prompt(company(), q.EvidenceNews([], [row]), None)[0])

    def test_pretax_year_requires_us_missing_or_nominal_gross_and_at_most_five_times_equity(self):
        low = [i // 4 % 2 for i in range(43)]
        for gross, assets, market, expected in ((None, 500, "US", True), (90, 500, "US", True),
                                                (89, 500, "US", False), (None, 501, "US", False),
                                                (None, 500, "TW", False)):
            with self.subTest(gross=gross, assets=assets, market=market):
                self.long([gross] * 43, equity=[100] * 43, totalAssets=[assets] * 43,
                          pretaxIncome=[16 if v else 20 for v in low], netIncome=[15 if v else 16 for v in low])
                rows = q.margin_year_receipts(company(market=market), TODAY, financials=self.folder)
                self.assertEqual([r["kind"] for r in rows], ["pretax-year"] if expected else [])
                if expected:
                    self.assertEqual(rows[0]["number"], "10.5%")
        self.long([None] * 43, equity=[-10] * 43, pretaxIncome=[19 if v else 20 for v in low],
                  netIncome=[10 if v else 18 for v in low])
        self.assertFalse(q.margin_year_receipts(company(), TODAY, financials=self.folder))

    def test_a_bank_without_gross_profit_uses_its_own_bad_year_of_return_on_assets(self):
        n = len(self.ENDS)
        low = [bool(i // 4 % 3 == 2) for i in range(n)]
        lender = dict(costOfRevenue=[None] * n, totalAssets=[1000] * n, equity=[100] * n,
                      pretaxIncome=[15 if v else 20 for v in low], netIncome=[12 if v else 16 for v in low])
        self.long([None] * n, **lender)
        row = next(row for row in self.rows() if row["kind"] == "margin-year")
        self.assertEqual(row["number"], "13.3%")  # a quarter less in the worst quarters, the worst fifth of all changes
        self.assertIn("每 100 元資產賺稅前淨利", row["excerpt"])
        self.long([None] * n, **dict(lender, totalAssets=[300] * n))
        self.assertNotIn("margin-year", [row["kind"] for row in self.rows()])  # not a lender

    def test_newer_monthly_revenue_or_a_sold_business_decides_whether_revenue_is_falling(self):
        self.write("1234.TW", revenue=[100, 100, 100, 100, 85])
        size = lambda **kw: q.demand_receipts(company("1234.TW", "TW"), TODAY, financials=self.folder, **kw)[0]  # noqa: E731
        self.assertIn("最近一季營收已比去年同季少 15.0%", size()["excerpt"])
        self.assertIn("最近三個月營收平均已比去年同期少 24.0%",
                      size(months={"2026-09": "-16.7%", "2026-10": "-25.9%", "2026-11": "-29.4%"})["excerpt"])
        self.assertNotIn("已比去年", size(months={"2026-09": "+10.4%", "2026-10": "+9.4%", "2026-11": "+2.5%"})["excerpt"])
        self.assertNotIn("已比去年", size(divested=True)["excerpt"])
        self.assertIsNone(q.recent_months({"2026-07": "1%", "2026-08": "1%", "2026-09": "1%"}, date(2026, 9, 30)))

    def test_a_steady_taiwan_company_gets_a_smaller_revenue_fall(self):
        self.write("1234.TW", ends=self.ENDS, revenue=[100] * 43, grossProfit=[50] * 43, netIncome=[16] * 43, pretaxIncome=[20] * 43)
        row, = q.demand_receipts(company("1234.TW", "TW"), TODAY, financials=self.folder)
        self.assertEqual(row["cap"], .2)
        self.assertIn("年營收少 8.0%（公司營收很少衰退，用同類公司較差年度的減幅）", row["excerpt"])

    def test_no_margin_year_when_the_margin_never_fell_or_fell_just_now_or_history_is_short(self):
        self.long([50] * 43)
        self.assertNotIn("margin-year", [row["kind"] for row in self.rows()])
        self.long([40 if i // 4 % 2 else 50 for i in range(42)] + [30])
        kinds = [row["kind"] for row in self.rows()]
        self.assertIn("margin-now", kinds)
        self.assertNotIn("margin-year", kinds)
        self.write()
        self.assertEqual([row["kind"] for row in self.rows()], ["demand-drop"])
        self.assertEqual(self.rows(today=date(2027, 3, 1)), [])

    def test_pre_tax_income_a_company_does_not_tag_is_net_income_plus_tax(self):
        self.write()
        tagged = [row["number"] for row in self.rows()]
        self.write(pretaxIncome=[None] * 5, taxProvision=[4] * 5)
        self.assertEqual([row["number"] for row in self.rows()], tagged)
        self.assertTrue(tagged)
        self.write(pretaxIncome=[None] * 5)
        self.assertEqual(self.rows(), [])

    def test_four_quarters_of_12_and_16_weeks_are_a_year_and_a_missing_quarter_is_not(self):
        ends = ["2025-08-31", "2025-11-23", "2026-02-15", "2026-05-10", "2026-08-30"]
        self.write(ends=ends)
        self.assertTrue(self.rows(end=ends[-1]))
        self.write(ends=["2025-05-11", *ends[1:]])
        self.assertEqual(self.rows(end=ends[-1]), [])

    def test_income_from_outside_the_business_is_sized_as_all_of_it_gone(self):
        self.write(operatingIncome=[15] * 5)
        row = next(row for row in self.rows() if row["kind"] == "other-income")
        self.assertEqual((row["number"], row["cap"], row["source"]), ("25.0%", .25, "official-quarterly-other-income"))
        self.assertTrue(q.contextual_number(row["excerpt"], "25.0%"))
        self.assertIn("An other-income quantitativeSource", pe.build_prompt(company(), q.EvidenceNews([], [row]), None)[0])
        for case in (dict(operatingIncome=[18] * 5), dict(operatingIncome=[-1] * 5), dict(operatingIncome=[None] * 5),
                     dict(operatingIncome=[15] * 5, grossProfit=[None] * 5)):
            self.write(**case)
            self.assertNotIn("other-income", [row["kind"] for row in self.rows()], case)


class SameNameTest(unittest.TestCase):
    def test_longer_listed_names_and_two_countries_are_not_this_company(self):
        with patch.object(pe, "taiwan_names", return_value=frozenset({"中菲行", "長榮航", "台塑化"})):
            for alias, text, same in (("中菲", "中菲行第三季獲利創高", False), ("中菲", "中菲南海衝突升溫 股市震盪", False),
                                      ("中菲", "中菲電腦前三季 EPS 2.1 元", True), ("長榮", "長榮航訂單看增", False),
                                      ("長榮", "長榮、長榮航 11 月營收出爐", True), ("東洋", "*ST東洋公告", False),
                                      ("新產", "松瑞藥財報／獲利增七成 新產線將帶動第4季營收", False), ("新產", "新產11月營收年減0.06%", True),
                                      ("大成", "三大成長動能帶動營收", False), ("資通", "《資服股》資通助亞力ERP上雲", True)):
                self.assertEqual(pe.names_taiwan_company(alias, text), same, text)

    def test_the_catalog_lists_the_longer_names(self):
        self.assertIn("中菲行", pe.taiwan_names())


class DraftTest(unittest.TestCase):
    URL = "https://www.sec.gov/cgi-bin/browse-edgar?CIK=TEST"
    SUPPLIED = '{"a":"revenue 6,070 million","b":"12.4%","c":"35.27%"}'

    def sources(self, *kinds, news=3):
        rows = [dict(q.source_row(kind, "s", self.URL, "2026-09-30", f"淨利約少 {10 + i}.0%", f"{10 + i}.0%", .1 + i / 100), id=f"Q{i + 1}")
                for i, kind in enumerate(kinds)]
        return q.EvidenceNews([dict(url=f"https://e.com/{i}", date="2026-12-01", title="t") for i in range(news)], rows)

    def answer(self, sources, cited, **values):
        rows = [row for row in sources.quantitative if row["kind"] == cited]
        return dict(dict(concern="銅價上漲會壓低毛利率。", affectedEarningsRatio=rows[0]["cap"] if rows else None, news=list(sources)[:2],
                         evidence="第三季營收 60.7 億元。毛利率 35.3%。成本上升會吃掉獲利。假設再發生一次，淨利約少 10.0%[Q1]。不過訂單仍在成長。",
                         quantitativeCitations=rows), **values)

    def test_a_complete_draft_is_left_alone(self):
        sources = self.sources("margin-year", "earnings-history")
        self.assertEqual(pe.draft_faults(self.answer(sources, "margin-year"), sources, self.SUPPLIED + "10.0%"), [])

    def test_margin_and_demand_must_match_unless_both_are_discussed(self):
        sources = self.sources("margin-now", "demand-drop")
        for risk, kind, expected in (("成本", "demand-drop", True), ("訂單", "margin-now", True),
                                     ("成本和訂單", "margin-now", False)):
            faults = pe.draft_faults(self.answer(sources, kind, concern=risk), sources, self.SUPPLIED)
            self.assertEqual("own computed size" in str(faults), expected)

    def test_contract_pricing_and_pretax_margin_have_their_own_size(self):
        sources = self.sources("pretax-year", "interest-cost", "earnings-history")
        for concern in ("政府合約報價下滑", "稅前利益率下滑", "稅前淨利率下降"):
            answer = self.answer(sources, "earnings-history", concern=concern)
            self.assertIn("cite Q1", str(pe.draft_faults(answer, sources, self.SUPPLIED)))

    def test_rate_delay_has_its_own_size(self):
        sources = self.sources("rate-lag", "earnings-history")
        answer = self.answer(sources, "earnings-history", concern="費率審查延後，利息費用上升")
        self.assertIn("cite Q1", str(pe.draft_faults(answer, sources, self.SUPPLIED)))

    def test_each_gap_gets_its_own_sentence(self):
        sources = self.sources("margin-year", "earnings-history")
        for values, cited, words in (
                ({}, "earnings-history", "your risk has its own computed size: cite Q1"), ({}, None, "your risk has its own computed size"),
                (dict(concern="主管離職。"), None, "the ratio did not hold"), (dict(news=[]), "margin-year", "two different news items"),
                (dict(evidence="毛利率 35.3%。假設淨利約少 10.0%[Q1]。不過訂單仍在成長。"), "margin-year", "two reported figures"),
                (dict(evidence="營收 60.7 億元，毛利率 47.9%。二。三。四。但五。"), "margin-year", "not in the input, so correct or drop them: 47.9%"),
                (dict(evidence="營收 60.7 億元，毛利率 35.3%。但二。"), "margin-year", "5 to 7 complete"),
                (dict(evidence="營收 60.7 億元，毛利率 35.3%。二。三。四。五。"), "margin-year", "against this risk"),
                (dict(evidence="營收 60.7 億元，毛利率 35.3%。YoY 轉弱。三。四。但五。"), "margin-year", "plain Chinese")):
            faults = pe.draft_faults(self.answer(sources, cited, **values), sources, self.SUPPLIED + "10.0%")
            self.assertTrue(any(words in fault for fault in faults), (words, faults))


class RewriteTest(unittest.TestCase):
    def provider(self, *replies):
        provider = object.__new__(pe.Providers)
        provider.failures, self.asked = {"r": {"http-429": 1}}, []

        def call(route, prompt, symbol, single_attempt):
            self.asked.append(prompt)
            reply = replies[len(self.asked) - 1]
            if isinstance(reply, Exception):
                provider.failures["r"]["incomplete:length"] = 1
                raise reply
            return reply, "model"
        provider.call = call
        return provider

    def polished(self, provider, faults):
        first, better = {"affectedEarningsRatio": .1, "v": 1}, {"affectedEarningsRatio": .1, "v": 2}
        with patch.object(pe, "draft_faults", side_effect=faults), patch.object(pe, "validate_answer", return_value=better):
            return provider.polished("r", "Rules Input:\n{}", "DRAFT", first, [], None, "TEST")["v"]

    def test_one_rewrite_replaces_the_draft_only_when_it_has_fewer_faults(self):
        for faults, used, asked in (([[]], 1, 0), ([["a", "b"], ["a"]], 2, 1), ([["a"], ["a"]], 1, 1)):
            provider = self.provider("{}")
            self.assertEqual((self.polished(provider, faults), len(self.asked)), (used, asked))
        self.assertIn("DRAFT", self.asked[0])

    def test_a_failed_rewrite_keeps_the_valid_draft_and_counts_no_failure(self):
        provider = self.provider(pe.ProviderInvalid("incomplete:length"))
        self.assertEqual(self.polished(provider, [["a"]]), 1)
        self.assertEqual(provider.failures, {"r": {"http-429": 1}})
        provider = self.provider(pe.ProviderInvalid("unverified-free-response"))
        self.assertEqual(self.polished(provider, [["a"]]), 1)
        self.assertIn("incomplete:length", provider.failures["r"])


class ProductTest(Base):
    def receipts(self, *texts, sales=SALES, **baseline):
        return q.product_receipts(company(**baseline), sales, texts, financials=self.folder)

    def test_products_the_evidence_mentions_come_first_and_lose_their_gross_profit(self):
        self.write()
        rows = self.receipts("Pain injection safety letter", "dermatology rivals")
        self.assertEqual([row["excerpt"].split("）：")[1].split(" 全年")[0] for row in rows], ["Dermatology", "Pain And Sedation", "Vaccines"])
        rows = self.receipts("Sedation")
        self.assertIn("Pain And Sedation", rows[0]["excerpt"])
        # A tenth of sales takes 20 of 200 gross profit, over 80 of pre-tax income.
        self.assertEqual((rows[0]["number"], rows[0]["cap"], rows[0]["period"]), ("25.0%", .25, "2025FY"))
        self.assertTrue(q.contextual_number(rows[0]["excerpt"], "25.0%"))

    def test_the_most_talked_about_product_leads_and_a_whole_company_line_is_left_out(self):
        self.write()
        sales = dict(SALES, products=SALES["products"] | {"Companion Animal": 7e8})
        rows = self.receipts("vaccine and companion animal sales", "pain injection", "pain relief", "painted vaccines", sales=sales)
        self.assertEqual([row["excerpt"].split("）：")[1].split(" 全年")[0] for row in rows],
                         ["Vaccines", "Pain And Sedation", "Diagnostics"])

    def test_nothing_without_sales_profit_or_dollars(self):
        self.write()
        self.assertEqual(self.receipts(sales=None), [])
        self.assertEqual(self.receipts(currency="TWD"), [])
        self.write(grossProfit=[None] * 5)
        self.assertEqual(self.receipts(), [])

    def answer(self, concern, evidence, ratio):
        self.write()
        facts = self.receipts("sedation")[:1]
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="Test pain drug")]
        with patch.object(pe, "reported_trend", return_value=None):
            prompt, sources, _ = pe.build_prompt(company(), q.EvidenceNews(news, facts), None)
        self.assertIn("A product-loss quantitativeSource", prompt)
        return pe.validate_answer(json.dumps(dict(
            concern=concern, evidence=evidence, affectedEarningsRatio=ratio, confidence="low", news=["N1"],
            segmentEvidence=None, riskEvidence=None, quantitativeEvidence=[{"id": "Q1", "number": "25.0%"}])), sources, None)

    def test_the_whole_product_counts_only_when_the_product_itself_is_threatened(self):
        whole = "假設完全停賣，淨利減少25.0%[Q1]。"
        self.assertEqual(self.answer("止痛針副作用爭議恐讓產品停用", whole, .25)["affectedEarningsRatio"], .25)
        milder = self.answer("對手降價搶走止痛針訂單", "假設完全沒有銷售，淨利減少25.0%[Q1]。", .25)
        self.assertEqual(milder["affectedEarningsRatio"], .125)
        self.assertTrue(milder["evidence"].endswith("這裡只假設流失其中約 50%，年度淨利約少 12.5%。"))
        said = "假設流失三分之一，完全沒有銷售會少25.0%[Q1]；淨利少8.3%。"
        self.assertEqual(self.answer("對手降價搶走止痛針訂單", said, .083)["evidence"], said)

    def test_a_business_being_sold_takes_its_costs_with_it(self):
        sold = self.answer("公司宣布出售止痛針業務，之後不再貢獻營收", "該業務占10%，假設完全停賣，淨利少25.0%[Q1]。", .25)
        self.assertEqual(sold["affectedEarningsRatio"], .1)  # its share of sales, not its whole gross profit
        self.assertTrue(sold["evidence"].endswith("所以只假設它的獲利率和全公司一樣，年度淨利約少 10.0%。"))
        rival = self.answer("對手降價搶走訂單，情境是", "假設完全停賣，淨利減少25.0%[Q1]。", .25)
        self.assertEqual(rival["affectedEarningsRatio"], .125)  # naming the size asked for is not a threat
        banned = self.answer("止痛針恐遭召回，公司也考慮出售該業務", "假設完全停賣，淨利減少25.0%[Q1]。", .25)
        self.assertEqual(banned["affectedEarningsRatio"], .25)


class ProductSalesParserTest(unittest.TestCase):
    revenue = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"

    @staticmethod
    def context(name, *members, end="2025-12-31"):
        dims = "".join(f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>' for axis, member in members)
        return (f'<xbrli:context id="{name}"><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>'
                f'{dims}</xbrli:context>')

    def fact(self, context, value):
        return f'<ix:nonFraction name="{self.revenue}" contextRef="{context}" unitRef="u" scale="6">{value}</ix:nonFraction>'

    def parse(self, *parts):
        return pe.product_sales(('<html><xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
                                 + "".join(parts) + "</html>").encode(), "2025-12-31", "USD")

    def test_reads_named_products_of_the_whole_year_only(self):
        axis, c, f = "srt:ProductOrServiceAxis", self.context, self.fact
        parts = [c("t"), c("d", (axis, "test:DermatologyMember")), c("p", (axis, "test:PainAndSedationMember")),
                 c("o", (axis, "test:OtherPharmaceuticalsMember")), c("s", (axis, "us-gaap:ServiceMember")),
                 c("x", (axis, "test:VaccinesMember"), (pe.SEGMENT_AXIS, "test:USMember")),
                 c("old", (axis, "test:OldMember"), end="2024-12-31"),
                 f("t", "1,000"), f("d", 200), f("p", 100), f("o", 50), f("s", 60), f("x", 70), f("old", 80)]
        sales = self.parse(*parts)
        self.assertEqual(sales, {"revenue": 1e9, "products": {"Dermatology": 2e8, "Pain And Sedation": 1e8}})
        self.assertTrue(pe.valid_product_sales(sales))
        self.assertEqual(self.parse(*parts[1:7], *parts[8:]), {})  # no company total to compare with
        self.assertEqual(self.parse(c("t"), f("t", 1000)), {})
        for broken in ({}, None, {"revenue": 1, "products": {"A": 2}}, {"revenue": 2, "products": {}}):
            self.assertFalse(pe.valid_product_sales(broken))


class CashContextTest(Base):
    def test_profit_without_cash_and_jumping_debt_are_shown(self):
        base = dict(costOfRevenue=[50] * 5, operatingIncome=[20] * 5)
        self.write(**base, operatingCashFlow=[16, 10, 10, 10, -5], totalDebt=[50, 60, 70, 80, 100])
        latest = pe.reported_trend("TEST", self.folder)[0]
        self.assertEqual((latest["fourQuarterOperatingCashToNetIncome"], latest["totalDebtYoY"]), ("39%", "+100.0%"))
        self.write(**base, operatingCashFlow=[16] * 5, totalDebt=[50] * 5)
        latest = pe.reported_trend("TEST", self.folder)[0]
        self.assertFalse({"fourQuarterOperatingCashToNetIncome", "totalDebtYoY"} & latest.keys())

    def test_a_year_of_net_income_sets_the_scale_for_announced_amounts(self):
        self.write(netIncome=[1e6, 2e6, 3e6, 4e6, 5e6])
        self.assertEqual(pe.yearly_net_income("TEST", self.folder), "USD 14 million")
        self.write(netIncome=[1e6, None, 3e6, 4e6, 5e6])
        self.assertIsNone(pe.yearly_net_income("TEST", self.folder))
        self.assertIsNone(pe.yearly_net_income("NONE", self.folder))


if __name__ == "__main__":
    unittest.main()

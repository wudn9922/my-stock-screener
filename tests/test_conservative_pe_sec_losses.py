"""A bank's credit losses and interest margin, and an insurer's claims, back at the company's own bad year."""
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q
from scripts import conservative_pe_sec_losses as losses
from scripts import conservative_pe_sec_releases as releases

ENDS = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
TODAY = date(2026, 12, 24)
CIK = "0000036270"
FACTS = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json"


def bank(symbol="BANK", market="US"):
    return {"symbol": symbol, "market": market, "companyName": "Test Bank", "baseline": dict(
        eps=10, basis="ttm", end=ENDS[-1], annualEnd="2025-12-31", currency="USD", shareBasis="us-reported", adrRatio=None)}


def flow(years, now, before):
    """Fiscal years 2016-2025, then nine months of 2026 and of 2025 beside a lone quarter."""
    rows = [dict(start=f"{y}-01-01", end=f"{y}-12-31", val=v, filed=f"{y + 1}-02-20") for y, v in zip(range(2016, 2026), years, strict=True)]
    return {"units": {"USD": [*rows, dict(start="2026-01-01", end="2026-09-30", val=now, filed="2026-11-01"),
                              dict(start="2025-01-01", end="2025-09-30", val=before, filed="2025-11-01"),
                              dict(start="2026-07-01", end="2026-09-30", val=1e6, filed="2026-11-01")]}}


def stock(value=100e9):
    return {"units": {"USD": [*(dict(end=f"{y}-12-31", val=value, filed="x") for y in range(2016, 2026)),
                              dict(end="2026-09-30", val=value, filed="2026-11-01")]}}


LOST = [200e6] * 4 + [900e6, 100e6, 200e6, 700e6, 300e6, 300e6]
BANK_FACTS = {"facts": {"us-gaap": {"Assets": stock(), "ProvisionForLoanLeaseAndOtherLosses": flow(LOST, 150e6, 250e6),
                                    "InterestIncomeExpenseNet": flow([3.0e9] * 7 + [2.5e9] * 2 + [3.0e9], 2.3e9, 2.2e9)}}}
INSURER_FACTS = {"facts": {"us-gaap": {"PremiumsEarnedNet": flow([10e9] * 10, 7.5e9, 7.5e9),
                                       "PolicyholderBenefitsAndClaimsIncurredNet": flow([6e9] * 7 + [7e9] * 3, 4.5e9, 5e9)}}}


class LossesTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.root, self.financials = root, root / "financials"
        self.financials.mkdir()
        self.write()

    def write(self, *, annual=None, **values):
        values = dict(dict(revenue=[1.2e9] * 5, netIncome=[400e6] * 5, pretaxIncome=[500e6] * 5, totalAssets=[100e9] * 5,
                           equity=[10e9] * 5), **values)
        if annual is None:
            # The fixture's second-lowest interest/assets year is 2024, a genuine earnings decline.
            annual = {"end": ["2022-12-31", "2023-12-31", "2024-12-31"], "values": {"netIncome": [900e6, 1.5e9, 1.2e9]}}
        (self.financials / "BANK.json").write_text(json.dumps({"currency": "USD", "quarterly": {"end": ENDS, "values": values},
                                                             "annual": annual}))

    def rows(self, facts, **changes):
        return losses.receipts(bank(**changes), losses.summary(facts), TODAY, financials=self.financials)

    def test_utility_same_tag_both_years_and_sic_required(self):
        def annual(a, b):
            return {"units": {"USD": [dict(start=f"{y-1}-10-01", end=f"{y}-09-30", val=v)
                                      for y, v in ((2025, a), (2026, b)) if v is not None]}}

        def data(sic="4911", **tags):
            return losses.summary({"facts": {"us-gaap": tags}}, sic)

        tags = dict(Depreciation=annual(400e6, 550e6), InterestExpense=annual(100e6, 150e6))
        self.write(costOfRevenue=[600e6]*5)
        releases.keep(self.root, "BANK", None, TODAY, sic="4911")
        self.assertTrue(releases.losses_due(self.root, "BANK", TODAY, self.financials))
        result, = losses.receipts(bank(), data(**tags), TODAY, financials=self.financials)
        self.assertEqual((result["kind"], result["cap"]), ("rate-lag", .1))
        self.assertFalse(data("1234", **tags))
        self.assertFalse(data(InterestExpense=tags["InterestExpense"]))
        self.assertFalse(data(Depreciation=annual(1, None), DepreciationAndAmortization=annual(None, 2),
                              InterestExpense=tags["InterestExpense"]))
        lower = data(Depreciation=annual(2, 1), InterestExpense=annual(3, 1))
        self.assertFalse(losses.receipts(bank(), lower, TODAY, financials=self.financials))
        self.write(netIncome=[-1]*5)
        self.assertFalse(losses.receipts(bank(), data(**tags), TODAY, financials=self.financials))

    def test_four_quarters_come_from_the_last_year_and_the_year_to_date(self):
        data = losses.summary(BANK_FACTS)
        self.assertEqual(sorted(data), ["credit", "spread"])
        self.assertEqual(data["credit"]["now"], ["2026-09-30", 200e6, 100e9])  # 300 + 150 - 250
        self.assertEqual(len(data["credit"]["years"]), 10)
        self.assertTrue(losses.valid(json.loads(json.dumps(data))))
        self.assertFalse(losses.valid({"credit": dict(data["credit"], now=["2026-09-30", 1, 0])}))

    def test_a_bank_s_own_bad_year_for_bad_loans_and_for_its_interest_margin(self):
        loss, spread = self.rows(BANK_FACTS)
        # The second worst of ten years is 0.70% of assets; 0.50% more on 100 billion, four fifths kept, of 1,600 million.
        self.assertEqual((loss["kind"], loss["source"], loss["number"], loss["cap"]), ("loss-year", losses.LOSS_SOURCE, "25.0%", .25))
        self.assertIn("呆帳提存占總資產 0.20%", loss["excerpt"])
        self.assertIn("第二差的是 2023 年度的 0.70%", loss["excerpt"])
        self.assertEqual((spread["kind"], spread["number"]), ("spread-year", "30.0%"))
        self.assertIn("第二差的是 2024 年度的 2.50%", spread["excerpt"])
        for row in (loss, spread):
            self.assertTrue(q.contextual_number(row["excerpt"], row["number"]))
            self.assertEqual(pe.chosen_scenario({"affectedEarningsRatio": row["cap"]}, [row])[0], row)
        self.assertIn("A loss-year quantitativeSource", pe.build_prompt(bank(), q.EvidenceNews([], [loss]), None)[0])
        sizes = q.own_size_receipts(bank(), TODAY, financials=self.financials, losses=losses.summary(BANK_FACTS))
        self.assertEqual([row["kind"] for row in sizes][:2], ["loss-year", "spread-year"])

    def test_spread_requires_the_selected_year_to_have_a_real_annual_earnings_decline(self):
        loss, original = self.rows(BANK_FACTS)
        cases = (
            ([100, 200], False),       # rising earnings
            ([100, 100], False),       # unchanged
            ([100, 80], True),         # genuine decline; the old size and year are unchanged
            ([-100, -200], False),     # preceding year was a loss
            ([None, 80], False),       # no preceding earnings
            ([100, None], False),      # no current earnings
        )
        for nets, keep in cases:
            with self.subTest(nets=nets):
                # 2023 itself was weaker than 2022. Do not move the selected 2024 reference to another year.
                self.write(annual={"end": ["2022-12-31", "2023-12-31", "2024-12-31"],
                                   "values": {"netIncome": [1000, *nets]}})
                self.assertEqual(self.rows(BANK_FACTS), [loss, original] if keep else [loss])

    def test_spread_does_not_skip_missing_annual_years_or_use_the_wrong_sec_end(self):
        loss, original = self.rows(BANK_FACTS)
        for annual, keep in (
            ({"end": ["2022-12-31", "2024-12-31"], "values": {"netIncome": [100, 80]}}, False),
            ({}, False),
            ({"end": ["2023-12-31", "2024-12-31"], "secEnd": ["2023-12-29", "2024-12-31"],
              "values": {"netIncome": [100, 80]}}, True),
            ({"end": ["2023-12-31", "2024-12-30"], "secEnd": [None, "2024-12-31"],
              "values": {"netIncome": [100, 80]}}, True),
            ({"end": ["2023-12-31", "2024-12-31"], "secEnd": [None, "2024-12-17"],
              "values": {"netIncome": [100, 80]}}, False),
            ({"end": ["2023-12-31", "2024-12-30"], "values": {"netIncome": [100, 80]}}, True),
        ):
            with self.subTest(annual=annual):
                self.write(annual=annual)
                self.assertEqual(self.rows(BANK_FACTS), [loss, original] if keep else [loss])

    def test_an_insurer_s_claims_are_measured_on_its_premiums(self):
        row, = self.rows(INSURER_FACTS)
        self.assertEqual((row["kind"], row["number"]), ("loss-year", "25.0%"))  # half a billion more claims than now
        self.assertIn("理賠占保費收入 65.0%", row["excerpt"])

    def test_no_row_when_now_is_the_bad_year_or_the_figures_are_older(self):
        now = {"facts": {"us-gaap": dict(BANK_FACTS["facts"]["us-gaap"], ProvisionForLoanLeaseAndOtherLosses=flow(LOST, 900e6, 250e6))}}
        self.assertEqual([row["kind"] for row in self.rows(now)], ["spread-year"])
        self.assertEqual(self.rows(BANK_FACTS, market="TW"), [])
        old = losses.summary(BANK_FACTS)
        old["credit"]["now"][0] = "2026-06-30"
        self.assertEqual([row["kind"] for row in losses.receipts(bank(), old, TODAY, financials=self.financials)], ["spread-year"])
        for facts in ({}, {"facts": {"us-gaap": {}}}, {"facts": {"us-gaap": {"Assets": stock()}}}, [], {"facts": {"us-gaap": {"Assets": {"units": {"USD": [{}]}}}}}):
            self.assertEqual(losses.summary(facts), {})

    def test_sic_backfill_sizes_a_cached_utility_in_the_same_sweep(self):
        cache, reports, radar = self.root / "cache", self.root / "reports", self.root / "radar.json"
        reports.mkdir()
        self.write(costOfRevenue=[600e6] * 5)
        (self.financials / "BANK.json").rename(self.financials / "MGEE.json")
        radar.write_text(json.dumps({"events": [], "checkedSymbols": {"MGEE": {"cik": CIK}}}))
        checked = TODAY.isoformat()
        releases.keep(cache, "MGEE", None, TODAY, history_read_on=checked,
                      legal_checked_on=checked, risks_checked_on=checked,
                      loss_figures=dict(checkedOn=checked, data={}))
        def amounts(old, new):
            return {"units": {"USD": [dict(start=f"{y-1}-10-01", end=f"{y}-09-30", val=v)
                                      for y, v in ((2025, old), (2026, new))]}}
        facts = dict(Depreciation=amounts(400e6, 550e6), InterestExpense=amounts(100e6, 150e6))
        url = f"https://data.sec.gov/submissions/CIK{CIK}.json"
        pages = {url: {"cik": int(CIK), "sic": "4911"}, FACTS: {"facts": {"us-gaap": facts}}}
        http = Mock(get=Mock(side_effect=lambda url: json.dumps(pages[url])))
        def fetch():
            return releases.fetch(cache, radar, reports, http=http, today=TODAY, financials=self.financials)

        self.assertEqual(fetch(), (1, 0))
        public = bank("MGEE")
        data = releases.load_losses(public, cache=cache)
        result, = losses.receipts(public, data, TODAY, financials=self.financials)
        self.assertEqual((result["kind"], result["cap"]), ("rate-lag", .1))
        self.assertEqual(releases.read_document(cache, "MGEE")["sic"], "4911")
        self.assertEqual(fetch(), (0, 0))
        self.assertEqual([call.args[0] for call in http.get.call_args_list], [url, FACTS])

    def test_sic_backfill_has_40_extra_slots_and_remembers_non_utilities(self):
        cache, reports, radar = self.root / "cache", self.root / "reports", self.root / "radar.json"
        reports.mkdir()
        symbols = [f"AA{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(41)]
        ciks = {s: str(i).zfill(10) for i, s in enumerate(symbols, 1)}
        radar.write_text(json.dumps({"checkedSymbols": {s: {"cik": cik} for s, cik in ciks.items()}}))
        for symbol in symbols:
            (self.financials / f"{symbol}.json").write_text("{}")
            releases.keep(cache, symbol, None, TODAY, history_read_on=TODAY.isoformat(),
                          legal_checked_on=TODAY.isoformat(), risks_checked_on=TODAY.isoformat())
        def read(url):
            return json.dumps({"cik": url.split("CIK")[1][:10], "sic": "3571"})
        http = Mock(get=Mock(side_effect=read))
        def fetch():
            releases.fetch(cache, radar, reports, http=http, today=TODAY, financials=self.financials,
                           us_sec=self.root / "none", focus=[symbols[-1]], planned=[symbols[-2]])
        fetch()
        self.assertEqual(http.get.call_count, 40)
        self.assertEqual([c.args[0] for c in http.get.call_args_list[:2]],
                         [f"https://data.sec.gov/submissions/CIK{ciks[s]}.json" for s in symbols[-2:][::-1]])
        self.assertEqual(releases.read_document(cache, symbols[-1])["sic"], "3571")
        fetch()
        fetch()
        self.assertEqual(http.get.call_count, 41)

    def test_planned_bank_gets_the_first_slot(self):
        radar = self.root / "radar.json"
        reports = self.root / "reports"
        reports.mkdir()
        symbols = ["AAA", "BBB", "BANK"]
        for symbol in symbols[:2]:
            (self.financials / f"{symbol}.json").write_bytes((self.financials / "BANK.json").read_bytes())
        radar.write_text(json.dumps({"events": [], "checkedSymbols": {s: {"cik": CIK} for s in symbols}}))
        with patch.object(releases, "LOSSES_LIMIT", 1), patch.object(releases, "read_losses", return_value=True) as read:
            releases.fetch(self.root / "cache", radar, reports, http=Mock(), today=TODAY, financials=self.financials,
                           planned=["BANK"], history=0)
            self.assertEqual(read.call_args.args[2], "BANK")

    def test_figures_are_read_once_a_quarter_and_only_for_banks_and_insurers(self):
        cache, reports, radar = self.root / "cache", self.root / "reports", self.root / "radar.json"
        reports.mkdir()
        (reports / "BANK.json").write_text(json.dumps({"halfYearReviewedOn": "2026-12-20"}))
        radar.write_text(json.dumps({"events": [], "checkedSymbols": {"BANK": {"cik": CIK}}}))
        pages = {FACTS: json.dumps(BANK_FACTS).encode()}
        http = Mock(get=Mock(side_effect=lambda url: pages[url]))
        asked = lambda: [c.args[0] for c in http.get.call_args_list].count(FACTS)  # noqa: E731

        def fetch(today=TODAY):
            releases.fetch(cache, radar, reports, http=http, today=today, financials=self.financials)
        fetch()
        self.assertEqual(asked(), 1)
        found = releases.load_losses(bank(), cache=cache)
        self.assertEqual(sorted(found), ["credit", "spread"])
        fetch()
        self.assertEqual(asked(), 1)
        self.write(costOfRevenue=[600e6] * 5)
        self.assertIsNone(releases.lender_quarter("BANK", self.financials))
        self.write(totalAssets=[15e9] * 5)
        self.assertIsNone(releases.lender_quarter("BANK", self.financials))
        self.assertEqual(releases.load_losses(bank(market="TW"), cache=cache), {})


if __name__ == "__main__":
    unittest.main()

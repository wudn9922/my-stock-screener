"""
Taiwan statements from FinMind: atlas/scripts/build_financials_tw_finmind.py (income statement, balance sheet and
cash flow → docs/report/financials/<code>.TW(O).json as "finmind" periods) and its merge with Yahoo's files,
build_financials' official-source rules, and build_growth's tie-break for the FinMind growth history.

Offline: the FinMind answers are synthetic (tests/financials_tw_synth.py, long-table layout); the Yahoo payloads
are the synthetic ones of tests/financials_synth.py. Run: python3 -m unittest discover -s tests
"""
import copy
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest import mock
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "atlas", "scripts")
TESTS = os.path.join(ROOT, "tests")
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import build_financials as fin  # noqa: E402
import build_financials_tw_finmind as ftw  # noqa: E402
import build_growth as growth  # noqa: E402
import financials_synth as synth  # noqa: E402
import financials_tw_synth as tsynth  # noqa: E402

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
QUIET = lambda *_: None  # noqa: E731


def statements_of(code, mode, seed, years=tsynth.DEFAULT_YEARS, extra=(), finance=False):
    """Synthetic three datasets (rows by name) and the truth quarters of one stock."""
    quarters = tsynth.truth(seed, years=years, extra=extra, finance=finance)
    rows = tsynth.rows_of(code, tsynth.publish(quarters, mode))
    if finance:
        rows = {name: [row for row in items if row["origin_name"] not in ("營業成本", "營業毛利（毛損）")]
                for name, items in rows.items()}
    return rows, quarters


def parsed_of(code, mode, seed, **kwargs):
    rows, quarters = statements_of(code, mode, seed, **kwargs)
    return ftw.parse_stock(code, rows), quarters


def verdicts_of(codes_seeds, mode):
    held = []
    for code, seed in codes_seeds:
        parsed, _ = parsed_of(code, mode, seed)
        held.append((code, code + ".TW", parsed))
    modes, _ = ftw.decide(held, {"pl": None, "cf": None, "evidence": {}}, None, QUIET)
    return {"pl": modes["pl"], "cf": modes["cf"]}


class ParseTest(unittest.TestCase):
    def test_interest_expense_exact_origin_precedes_type_and_excludes_other_interest(self):
        rows = [
            tsynth.row("2024-03-31", "2330", "InterestExpense", 500, "其他費用"),
            tsynth.row("2024-03-31", "2330", "Other", -61, " 利 息 費 用 "),
            tsynth.row("2024-06-30", "2330", "InterestExpense", 100, ""),
        ]
        rows.extend(tsynth.row("2024-09-30", "2330", "InterestExpense", 999, name)
                    for name in ("利息收入", "支付之利息", "收取之利息", "資本化利息", "租賃負債利息費用"))
        parsed = ftw.parse_dataset("cf", rows, "2330")
        self.assertEqual(parsed["fields"], {"2024Q1": {"interestExpense": -61}, "2024Q2": {"interestExpense": 100}})

    def test_three_statements_map_to_fields_with_outflows_positive(self):
        parsed, quarters = parsed_of("2330", "ytd", 7)
        pl = parsed["pl"]["2018Q2"]
        self.assertEqual(pl["rev"], quarters[(2018, 1)]["rev"] + quarters[(2018, 2)]["rev"])   # published cumulative
        self.assertEqual(pl["kind"], 0)
        bs = parsed["bs"]["2018Q2"]
        self.assertEqual((bs["totalAssets"], bs["cash"]), (quarters[(2018, 2)]["assets"], quarters[(2018, 2)]["cash"]))
        truth = quarters[(2018, 2)]
        self.assertEqual(bs["debt.short"] + bs["debt.long"] + bs["debt.bonds"],
                         truth["short"] + truth["long"] + truth["bonds"])
        cf = parsed["cf"]["2018Q2"]
        self.assertEqual(cf["capex"], quarters[(2018, 1)]["capex"] + quarters[(2018, 2)]["capex"])
        self.assertEqual(cf["dividendsPaid"], quarters[(2018, 2)]["div"])          # -div in FinMind, stored positive

    def test_unknown_lines_are_counted_and_bad_rows_skipped(self):
        rows, _ = statements_of("2330", "quarter", 3, years=range(2019, 2020), extra=())
        rows["pl"] += [
            {"date": "2019-03-31", "stock_id": "2317", "type": "EPS", "value": 9.0, "origin_name": "基本每股盈餘（元）"},
            {"date": "2019-02-14", "stock_id": "2330", "type": "Revenue", "value": 9, "origin_name": "營業收入"},
            {"date": "2019-06-30", "stock_id": "2330", "type": "OperatingIncome", "value": None,
             "origin_name": "營業利益（損失）"},
            "garbage",
        ]
        parsed = ftw.parse_stock("2330", rows)
        self.assertEqual(dict(parsed["parsed"]["pl"]["skipped"]),
                         {"other stock_id": 1, "date not a quarter end": 1, "no value": 1, "not an object": 1})
        self.assertIn(("NoncontrollingInterests", "淨利（淨損）歸屬於非控制權益"), parsed["parsed"]["pl"]["unmatched"])
        self.assertIn(("Inventories", "存貨"), parsed["parsed"]["bs"]["unmatched"])
        self.assertIn(("InterestReceived", "收取之利息"), parsed["parsed"]["cf"]["unmatched"])

    def test_a_dividend_received_is_not_a_dividend_paid(self):
        rows = {"pl": [], "bs": [], "cf": [
            {"date": "2019-03-31", "stock_id": "2330", "type": "CashDividendsReceived", "value": 500,
             "origin_name": "收取之股利"},
            {"date": "2019-03-31", "stock_id": "2330", "type": "CashDividendsPaid", "value": -300,
             "origin_name": "發放現金股利"},
        ]}
        self.assertEqual(ftw.parse_stock("2330", rows)["cf"]["2019Q1"], {"dividendsPaid": 300})


class DerivationTest(unittest.TestCase):
    def test_interest_expense_uses_ytd_sign_and_q4_annual_even_with_gaps(self):
        rows = [tsynth.row(end, "2330", "InterestExpense", value, "利息費用")
                for end, value in (("2024-03-31", 10), ("2024-06-30", 8), ("2024-12-31", 21),
                                   ("2025-03-31", 10), ("2025-06-30", 15), ("2025-09-30", 18),
                                   ("2025-12-31", 18), ("2026-12-31", -6))]
        amounts = ftw.interest_periods(ftw.parse_dataset("cf", rows, "2330")["fields"])
        self.assertEqual(amounts["annual"], {2024: 21, 2025: 18, 2026: -6})
        self.assertEqual(amounts["quarterly"], {(2024, 1): 10, (2024, 2): -2,
                                               (2025, 1): 10, (2025, 2): 5, (2025, 3): 3, (2025, 4): 0})

    def test_financial_net_revenue_can_be_negative_in_all_publication_modes(self):
        for mode, raw in [('quarter', {1: 100, 2: -30, 3: 40, 4: 50}),
                          ('ytd', {1: 100, 2: 70, 3: 110, 4: 160}),
                          ('q4annual', {1: 100, 2: -30, 3: 40, 4: 160})]:
            with self.subTest(mode=mode):
                singles, _ = ftw.views(raw, mode, {q: 1 for q in raw}, raw)
                self.assertEqual(singles[2], -30)
                self.assertEqual(sum(singles.values()), 160)
        # Ordinary gross revenue is deliberately rejected, represented explicitly.
        self.assertIsNone(ftw.views({1: 100, 2: -30}, 'quarter', {1: 0, 2: 0})[0][2])
        self.assertEqual(ftw.views({1: 100, 2: -30}, 'quarter', {1: 2, 2: 2})[0][2], -30)

    def test_negative_financial_revenue_rebuilds_annual_sum(self):
        parsed, _ = parsed_of('2883', 'quarter', 7, finance=True, years=range(2025, 2026))
        for q, value in enumerate([100, -30, 40, 50], 1):
            parsed['pl'][f'2025Q{q}'].update(rev=value, kind=1)
        annual, quarterly, _ = ftw.derive(parsed, {'pl': 'quarter', 'cf': 'ytd'})
        self.assertEqual(quarterly[(2025, 2)]['revenue'], -30)
        self.assertEqual(annual[2025]['revenue'], 160)

    def test_explicit_source_null_cannot_be_overwritten_by_old_finmind_or_yahoo(self):
        with tempfile.TemporaryDirectory() as tmp:
            annual = [fin.period('2025-12-31', {'revenue': 999, 'netIncome': 10}, 'finmind')]
            quarterly = [fin.period('2025-06-30', {'revenue': 999, 'netIncome': 3}, 'finmind')]
            ftw.write_stock(tmp, '2883.TW', annual, quarterly, set(), NOW, TODAY)
            a = [fin.period('2025-12-31', {'revenue': None, 'netIncome': 10}, 'finmind')]
            q = [fin.period('2025-06-30', {'revenue': -357222000, 'netIncome': 3}, 'finmind')]
            ftw.write_stock(tmp, '2883.TW', a, q, set(), NOW, TODAY)
            stored = json.loads(Path(tmp, '2883.TW.json').read_text())
            self.assertIsNone(stored['annual']['values'].get('revenue', [None])[0])
            self.assertEqual(stored['quarterly']['values']['revenue'][0], -357222000)
            self.assertTrue(any(e['field']=='revenue' and e['new']==-357222000 for e in stored['sourceCorrections']))
            count = len(stored['sourceCorrections'])
            ftw.write_stock(tmp, '2883.TW', a, q, set(), NOW, TODAY)
            self.assertEqual(len(json.loads(Path(tmp, '2883.TW.json').read_text())['sourceCorrections']), count)

    def test_each_publication_style_gives_the_single_quarters(self):
        for mode in ("ytd", "quarter", "q4annual"):
            with self.subTest(mode=mode):
                # the income statement verdict follows the data; the cash flow is always year to date (CF_MODE)
                self.assertEqual(verdicts_of([(str(1100 + i), i) for i in range(30)], mode), {"pl": mode, "cf": "ytd"})
                parsed, quarters = parsed_of("2330", mode, 7)
                annual, quarterly, flags = ftw.derive(parsed, {"pl": mode, "cf": mode})
                for (year, quarter), truth in quarters.items():
                    if year > 2025:
                        continue
                    got = quarterly[(year, quarter)]
                    self.assertEqual(got["revenue"], truth["rev"], (year, quarter))
                    self.assertEqual(got["operatingIncome"], truth["oi"])
                    self.assertEqual(got["netIncome"], truth["ni"])
                    self.assertEqual(got["operatingCashFlow"], truth["ocf"])
                    self.assertEqual(got["capex"], truth["capex"])
                    self.assertAlmostEqual(got["epsBasic"], truth["ni"] / tsynth.SHARES, delta=0.001)
                self.assertTrue({"q4-derived", "eps-annual-summed"} <= flags)

    def test_annual_is_the_sum_of_four_singles_and_the_balance_sheet_is_q4(self):
        parsed, quarters = parsed_of("2330", "ytd", 9)
        annual, _, _ = ftw.derive(parsed, {"pl": "ytd", "cf": "ytd"})
        year = 2020
        quarter_rows = [quarters[(year, q)] for q in (1, 2, 3, 4)]
        self.assertEqual(annual[year]["revenue"], sum(row["rev"] for row in quarter_rows))
        self.assertEqual(annual[year]["netIncome"], sum(row["ni"] for row in quarter_rows))
        self.assertEqual(annual[year]["capex"], sum(row["capex"] for row in quarter_rows))
        self.assertEqual(annual[year]["totalAssets"], quarters[(year, 4)]["assets"])
        self.assertAlmostEqual(annual[year]["epsBasic"], sum(row["ni"] for row in quarter_rows) / tsynth.SHARES, delta=0.001)

    def test_missing_first_quarter_leaves_no_single_second_quarter(self):
        rows, quarters = statements_of("2330", "ytd", 5, years=range(2015, 2026), extra=())
        # Q1 2019 cumulative revenue is missing: Q2 2019 cannot be derived (nothing is inferred); Q3 still is (Q3 - Q2)
        rows["pl"] = [row for row in rows["pl"] if not (row["date"] == "2019-03-31" and row["origin_name"] == "營業收入")]
        annual, quarterly, _ = ftw.derive(ftw.parse_stock("2330", rows), {"pl": "ytd", "cf": "ytd"})
        self.assertNotIn("revenue", quarterly[(2019, 1)])
        self.assertNotIn("revenue", quarterly[(2019, 2)])
        self.assertEqual(quarterly[(2019, 3)]["revenue"], quarters[(2019, 3)]["rev"])
        self.assertNotIn("revenue", annual[2019])                  # four singles needed for the year

    def test_too_little_evidence_decides_nothing(self):
        # 11 company-years < 20: no income statement verdict; the cash flow is year to date by regulation
        self.assertEqual(verdicts_of([("1101", 1)], "ytd"), {"pl": None, "cf": "ytd"})

    def test_percent_of_total_columns_are_skipped(self):
        rows = [{"stock_id": "2330", "date": "2024-12-31", "type": "TotalAssets", "origin_name": "資產總額",
                 "value": 6691764700000},
                {"stock_id": "2330", "date": "2024-12-31", "type": "TotalAssets_per", "origin_name": "資產總額",
                 "value": 100}]
        for order in (rows, rows[::-1]):
            parsed = ftw.parse_dataset("bs", order, "2330")
            self.assertEqual(parsed["fields"]["2024Q4"]["totalAssets"], 6691764700000)
            self.assertEqual(parsed["skipped"]["percent of total column"], 1)
            self.assertEqual(parsed["conflicts"], 0)

    def test_tickers_plan_is_exactly_those_stocks(self):
        state = {"fetch": {"2330": ["2026-10-01", "2026Q2", "ok"]}}
        chosen = ftw.plan(state, ["1101", "2317", "2330"], TODAY, {"2330", "2317"})
        self.assertEqual(chosen, [("2317", "new"), ("2330", "forced")])

    def test_eps_of_a_quarter_without_its_cumulative_eps_stays_empty(self):
        self.assertEqual(ftw.eps_singles({1: 1.0, 2: None}, {1: 10.0, 2: 20.0}, "ytd"), {1: 1.0})


class CumulativeAndAnnualEpsTest(unittest.TestCase):
    """Reuse the growth builder's F1/F2 helpers when producing full financial statements."""

    MODES = {"pl": "quarter", "cf": "ytd"}

    @staticmethod
    def stock(quarters):
        return {
            "pl": {f"{year}Q{quarter}": {"rev": rev, "eps": eps, "ni": ni, "kind": 0,
                                           "operatingIncome": oi}
                   for year, quarter, rev, eps, ni, oi in quarters},
            "bs": {}, "cf": {},
        }

    def test_single_quarters_after_a_gap_are_not_emitted(self):
        stock = self.stock([
            (2024, 2, 200, 2.0, 20, 20), (2024, 4, 400, 4.0, 40, 40),  # 0101 before listing
            (2025, 1, 100, 1.0, 10, 10), (2025, 2, 110, 1.1, 11, 11),
            (2025, 3, 120, 1.2, 12, 12), (2025, 4, 130, 1.3, 13, 13),
        ])
        annual, quarterly, _ = ftw.derive(stock, self.MODES)
        for period in ((2024, 2), (2024, 4)):
            self.assertFalse(quarterly.get(period, {}))
        self.assertEqual(quarterly[(2025, 2)]["revenue"], 110)
        self.assertEqual(quarterly[(2025, 4)]["revenue"], 130)

        # 0111 drops the first half in Q2 but retains Q3/Q4; 0001 drops the full-year Q4.
        partial = self.stock([(2024, 2, 200, 2.0, 20, 20), (2024, 3, 120, 1.2, 12, 12),
                              (2024, 4, 130, 1.3, 13, 13)])
        _, quarterly, _ = ftw.derive(partial, self.MODES)
        self.assertFalse(quarterly.get((2024, 2), {}))
        self.assertEqual(quarterly[(2024, 3)]["revenue"], 120)
        self.assertEqual(quarterly[(2024, 4)]["revenue"], 130)
        annual_only = self.stock([(2024, 4, 400, 4.0, 40, 40)])
        _, quarterly, _ = ftw.derive(annual_only, self.MODES)
        self.assertFalse(quarterly.get((2024, 4), {}))

    def test_field_views_share_the_growth_builders_gap_rule(self):
        for mode in ("quarter", "q4annual"):
            with self.subTest(mode=mode):
                single, _ = ftw.views({2: 200, 4: 400}, mode, quarters_of_year={2: {}, 4: {}})
                self.assertNotIn(2, single)
                self.assertNotIn(4, single)
                single, _ = ftw.views({2: 200, 3: 120, 4: 130}, mode,
                                      quarters_of_year={2: {}, 3: {}, 4: {}})
                self.assertNotIn(2, single)
                self.assertEqual(single.get(3), 120)
                if mode == "quarter":
                    self.assertEqual(single.get(4), 130)

    def test_annual_eps_uses_the_official_full_year_value(self):
        stock = self.stock([(2025, 1, 100, 1.0, 10, 10), (2025, 2, 100, 1.0, 10, 10),
                            (2025, 3, 100, 1.0, 20, 20), (2025, 4, 100, 1.0, 20, 20)])
        official_store = ftw.tw.empty_store()
        official_store["data"] = {"2330": {"2025Q4": [400, 3.5, 60, 0]}}
        official = ftw.tw.dump_store(official_store, ["2025Q4"])
        by_code = ftw.fmo.official_annual_eps(official)

        annual, _, flags = ftw.derive(stock, self.MODES, by_code["2330"])
        self.assertEqual(annual[2025]["epsBasic"], 3.5)
        self.assertEqual(annual[2025]["revenue"], 400)
        self.assertNotIn("eps-annual-summed", flags)

    def test_annual_eps_sum_requires_stable_q1_to_q3_share_counts(self):
        stable = self.stock([(2025, 1, 100, 1.0, 10.0, 10), (2025, 2, 100, 1.0, 10.0, 10),
                             (2025, 3, 100, 1.0, 10.05, 10), (2025, 4, 100, 1.0, 10.0, 10)])
        annual, _, flags = ftw.derive(stable, self.MODES)
        self.assertEqual(annual[2025]["epsBasic"], 4.0)
        self.assertIn("eps-annual-summed", flags)

        unstable = self.stock([(2025, 1, 100, 1.0, 10.0, 10), (2025, 2, 100, 1.0, 10.0, 10),
                               (2025, 3, 100, 1.0, 10.5, 10), (2025, 4, 100, 1.0, 10.0, 10)])
        annual, _, flags = ftw.derive(unstable, self.MODES)
        self.assertIsNone(annual[2025].get("epsBasic"))
        self.assertEqual(annual[2025]["revenue"], 400)
        self.assertNotIn("eps-annual-summed", flags)


class FinanceAndDebtTest(unittest.TestCase):
    def test_financial_company_has_no_gross_profit_and_is_marked_so(self):
        rows, _ = statements_of("2881", "quarter", 11, finance=True)
        annual, quarterly, flags = ftw.derive(ftw.parse_stock("2881", rows), {"pl": "quarter", "cf": "quarter"})
        annual_p, quarterly_p = ftw.periods_of(annual, quarterly)
        out = tempfile.mkdtemp()
        self.assertEqual(ftw.write_stock(out, "2881.TW", annual_p, quarterly_p, flags, NOW, TODAY), "written")
        with open(os.path.join(out, "2881.TW.json"), encoding="utf-8") as file:
            document = json.load(file)
        self.assertIn("financial-sector-format", document["quality"]["issues"])
        self.assertNotIn("grossProfit", document["quarterly"]["values"])

    def test_debt_is_approximate_when_lines_exist_and_missing_when_not(self):
        rows, _ = statements_of("2330", "quarter", 4, years=range(2019, 2020), extra=())
        annual, quarterly, flags = ftw.derive(ftw.parse_stock("2330", rows), {"pl": "quarter", "cf": "quarter"})
        self.assertIn("debt-approx", flags)
        self.assertNotIn("debt-missing", flags)
        self.assertIn("totalDebt", quarterly[(2019, 1)])
        rows["bs"] = [row for row in rows["bs"] if row["origin_name"] not in ("短期借款", "長期借款", "應付公司債")]
        annual, quarterly, flags = ftw.derive(ftw.parse_stock("2330", rows), {"pl": "quarter", "cf": "quarter"})
        self.assertIn("debt-missing", flags)
        self.assertNotIn("totalDebt", quarterly[(2019, 1)])


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = self.tmp.name
        self.yahoo_payload = synth.build("2330.TW", synth.TW_ANNUAL, synth.TW_QUARTERLY, synth.TW_RATIOS, "TWD")

    def tearDown(self):
        self.tmp.cleanup()

    def path(self):
        return os.path.join(self.out, "2330.TW.json")

    def read(self):
        with open(self.path(), encoding="utf-8") as file:
            return json.load(file)

    def write_yahoo_file(self, split=None):
        document, _ = fin.update_document(None, copy.deepcopy(self.yahoo_payload), "2330.TW", NOW)
        document["checkedAt"] = "2026-01-05"
        if split is not None:
            document["split"] = split
        fin.write_atomic(self.path(), document)
        return document

    def finmind_periods(self):
        parsed, _ = parsed_of("2330", "ytd", 13, years=range(2015, 2026), extra=())
        annual, quarterly, flags = ftw.derive(parsed, {"pl": "ytd", "cf": "ytd"})
        annual_p, quarterly_p = ftw.periods_of(annual, quarterly)
        return annual_p, quarterly_p, flags

    def test_history_only_updates_old_periods_and_is_idempotent(self):
        modes = {"pl": "quarter", "cf": "ytd"}
        recent, _ = parsed_of("2330", "quarter", 7, years=range(2015, 2017))
        early_and_recent, _ = parsed_of("2330", "quarter", 13, years=range(2013, 2017))
        annual, quarterly, flags = ftw.derive(recent, modes)
        ftw.write_stock(self.out, "2330.TW", *ftw.periods_of(annual, quarterly), flags, NOW, TODAY)
        before = self.read()
        before["quarterly"]["fieldSrc"] = [{"revenue": "mops"}] + [None] * 7
        before["annual"]["values"]["interestExpense"] = [None, None]
        fin.write_atomic(self.path(), before)
        official = {2013: 14.2, 2014: 15.3, 2015: 999}
        self.assertEqual(ftw.write_history(self.out, "2330.TW", early_and_recent, modes, official, NOW, True),
                         "written")
        updated = self.read()
        self.assertEqual(updated["annual"]["fy"], list(range(2013, 2017)))
        self.assertEqual(updated["annual"]["values"]["epsBasic"][:2], [14.2, 15.3])
        self.assertEqual(updated["annual"]["fieldSrc"][:2], [{"epsBasic": "mops"}] * 2)
        for kind in ("annual", "quarterly"):
            count = len(before[kind]["end"])
            for field, cells in before[kind]["values"].items():
                self.assertEqual(updated[kind]["values"][field][-count:], cells)
            for key, value in before[kind].items():
                if key != "values":
                    self.assertEqual(updated[kind][key][-count:], value)
        same_input = {name: {**early_and_recent[name], **recent[name]} for name in ftw.DATASETS}
        _, combined, _ = ftw.derive(same_input, modes)
        self.assertEqual(quarterly[2015, 1], combined[2015, 1])
        self.assertEqual(ftw.write_history(self.out, "2330.TW", early_and_recent, modes, official, NOW, True),
                         "unchanged")
        self.assertEqual(self.read(), updated)

    def test_interest_replaces_only_yahoo_and_preserves_official_cells_and_metadata(self):
        annual = [fin.period(f"{year}-12-31", {"interestExpense": year, "revenue": 25}, source)
                  for year, source in ((2021, "finmind"), (2022, "mops"), (2023, "sec"),
                                       (2024, "finmind"), (2025, "yahoo"))]
        for item in annual:
            item["fy"] = int(item["end"][:4])
        annual[0]["extra"]["fieldSrc"] = {"interestExpense": "yahoo", "revenue": "finmind"}
        annual[3]["extra"]["fieldSrc"] = {"interestExpense": "mops"}
        document = {"version": 1, "symbol": "2330.TW", "market": "TW", "currency": "TWD",
                    "annual": fin.write_section(annual, {}, False), "quality": {"issues": ["short-history"]}}
        original = copy.deepcopy(document)
        fin.write_atomic(self.path(), document)
        amounts = {"annual": dict.fromkeys(range(2021, 2026), 800)}
        stats = {"compared": 0, "over_10pct": 0}
        self.assertEqual(ftw.write_interest(self.out, "2330.TW", amounts, stats), "written")
        updated = self.read()
        self.assertEqual(updated["annual"]["values"]["interestExpense"], [800, 2022, 2023, 2024, 800])
        self.assertEqual(updated["annual"]["fieldSrc"][0], {"interestExpense": "finmind", "revenue": "finmind"})
        self.assertEqual(updated["annual"]["fieldSrc"][-1], {"interestExpense": "finmind"})
        self.assertEqual(updated["annual"]["values"]["revenue"], original["annual"]["values"]["revenue"])
        self.assertEqual(updated["quality"], original["quality"])
        self.assertEqual(stats, {"compared": 2, "over_10pct": 2})
        before = Path(self.path()).read_bytes()
        self.assertEqual(ftw.write_interest(self.out, "2330.TW", amounts, stats), "unchanged")
        self.assertEqual(Path(self.path()).read_bytes(), before)
        updated["quality"]["issues"].append("financial-sector-format")
        fin.write_atomic(self.path(), updated)
        before = Path(self.path()).read_bytes()
        self.assertEqual(ftw.write_interest(self.out, "2330.TW", {"annual": {2021: 10}}, stats), "unchanged")
        self.assertEqual(Path(self.path()).read_bytes(), before)

    def test_yahoo_update_preserves_finmind_interest_in_yahoo_period(self):
        old = [fin.period("2025-12-31", {"interestExpense": 11, "revenue": 25}, "yahoo",
                          {"fieldSrc": {"interestExpense": "finmind"}})]
        incoming = [fin.period("2025-12-31", {"interestExpense": 99, "revenue": 28})]
        updated, _ = fin.merge_section(old, incoming, "annual", TODAY.isoformat())
        self.assertEqual(updated[0]["values"], {"interestExpense": 11, "revenue": 28})

    def test_finmind_wins_yahoo_fills_gaps_and_newer_quarters_are_added(self):
        self.write_yahoo_file(split={"adjusted": True, "events": [["2025-06-01", 10.0]]})
        annual, quarterly, flags = self.finmind_periods()
        self.assertEqual(ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW, TODAY), "written")
        document = self.read()
        self.assertEqual(document["source"], fin.SOURCE_FINMIND_MIXED)
        revenue = dict(zip(document["annual"]["end"], document["annual"]["values"]["revenue"], strict=False))
        truth = tsynth.truth(13, years=range(2015, 2026), extra=())
        self.assertEqual(revenue["2025-12-31"], sum(truth[(2025, q)]["rev"] for q in (1, 2, 3, 4)))
        self.assertNotEqual(revenue["2025-12-31"], 3600 * synth.BN)                 # Yahoo's FY2025 value
        src = dict(zip(document["quarterly"]["end"], document["quarterly"]["src"], strict=False))
        self.assertEqual(src["2025-12-31"], "finmind")
        self.assertEqual(src["2026-03-31"], "yahoo")                              # newer than the official periods
        # split events kept; the Yahoo-era "adjusted" flag is not carried over: FinMind EPS are never split-adjusted
        self.assertEqual(document["split"], {"adjusted": False, "events": [["2025-06-01", 10.0]]})
        self.assertNotIn("split-adjusted", document["quality"]["issues"])
        self.assertEqual(document["checkedAt"], TODAY.isoformat())                # content changed: today
        self.assertIn("q4-derived", document["quality"]["issues"])
        self.assertIn("eps-annual-summed", document["quality"]["issues"])

    def test_split_adjusted_flag_is_not_carried_over_files_with_finmind_periods(self):
        finmind, yahoo = [{"src": "finmind"}, {"src": "yahoo"}], [{"src": "yahoo"}]
        self.assertFalse(fin.split_adjusted(False, True, finmind))      # 8422.TW: Yahoo-era flag, FinMind EPS
        self.assertTrue(fin.split_adjusted(False, True, yahoo))         # a Yahoo-only file keeps its adjustment
        self.assertTrue(fin.split_adjusted(True, False, finmind))       # adjusted by this run
        self.assertFalse(fin.split_adjusted(False, False, yahoo))

    def test_same_content_again_is_unchanged_and_keeps_the_checked_day(self):
        self.write_yahoo_file()
        annual, quarterly, flags = self.finmind_periods()
        ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW, TODAY)
        status = ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW + timedelta(days=1),
                                 TODAY + timedelta(days=1))
        self.assertEqual(status, "unchanged")
        self.assertEqual(self.read()["checkedAt"], TODAY.isoformat())

    def test_a_file_without_yahoo_is_finmind_only_and_a_corrupt_file_is_never_touched(self):
        annual, quarterly, flags = self.finmind_periods()
        self.assertEqual(ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW, TODAY), "written")
        self.assertEqual(self.read()["source"], fin.SOURCE_FINMIND)
        corrupt = os.path.join(self.out, "2881.TW.json")
        with open(corrupt, "w", encoding="utf-8") as file:
            file.write("{not json")
        self.assertEqual(ftw.write_stock(self.out, "2881.TW", annual, quarterly, flags, NOW, TODAY), "corrupt")
        with open(corrupt, encoding="utf-8") as file:
            self.assertEqual(file.read(), "{not json")

    def test_yahoo_daily_update_never_overwrites_finmind_values(self):
        annual, quarterly, flags = self.finmind_periods()
        ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW, TODAY)
        stored = self.read()
        changed = copy.deepcopy(self.yahoo_payload)
        for entry in changed["timeseries"]["result"]:
            if entry["meta"]["type"][0] == "annualTotalRevenue":
                for item in entry["annualTotalRevenue"]:
                    item["reportedValue"]["raw"] = item["reportedValue"]["raw"] * 2
        document, _ = fin.update_document(stored, changed, "2330.TW", NOW)
        before = dict(zip(stored["annual"]["end"], stored["annual"]["values"]["revenue"], strict=False))
        after = dict(zip(document["annual"]["end"], document["annual"]["values"]["revenue"], strict=False))
        self.assertEqual(after["2025-12-31"], before["2025-12-31"])
        self.assertEqual(document["source"], fin.SOURCE_FINMIND_MIXED)
        self.assertIn("eps-annual-summed", document["quality"]["issues"])          # carried across the Yahoo rewrite
        self.assertIn("q4-derived", document["quality"]["issues"])

    def test_yahoo_fills_null_official_values_only(self):
        old = [fin.period("2025-03-31", {"revenue": 5, "netIncome": None}, "finmind")]
        new = [fin.period("2025-03-31", {"revenue": 7, "netIncome": 3}, "yahoo")]
        filled = []
        merged, revisions = fin.merge_section(old, new, "quarterly", TODAY.isoformat(), None, filled)
        self.assertEqual(merged[0]["values"], {"revenue": 5, "netIncome": 3})
        self.assertEqual(filled, [("2025-03-31", "netIncome")])
        self.assertEqual([item["kind"] for item in revisions], ["yahoo-differs"])
        self.assertEqual(fin.source_label(merged, filled), fin.SOURCE_FINMIND_MIXED)
        self.assertEqual(merged[0]["extra"]["fieldSrc"], {"netIncome": "yahoo"})
        self.assertEqual(fin.source_label(merged, []), fin.SOURCE_FINMIND_MIXED)
        self.assertEqual(fin.source_label([fin.period("2025-03-31", {}, "finmind")], []), fin.SOURCE_FINMIND)

    def test_only_files_with_official_periods_are_protected_from_the_unlisted_rule(self):
        annual, quarterly, flags = self.finmind_periods()
        ftw.write_stock(self.out, "2330.TW", annual, quarterly, flags, NOW, TODAY)
        self.assertTrue(fin.has_official(self.read()))
        yahoo_only = fin.update_document(None, copy.deepcopy(self.yahoo_payload), "2330.TW", NOW)[0]
        self.assertFalse(fin.has_official(yahoo_only))


class FakeHttp:
    """FinMind stand-in: {(dataset, code): rows | (status, body) | callable(query)}; records requests."""

    def __init__(self, answers, clock):
        self.answers, self.clock, self.requests = answers, clock, []

    def get(self, url, headers):
        query = {key: values[0] for key, values in parse_qs(urlparse(url).query).items()}
        self.requests.append((query["dataset"], query["data_id"], headers))
        self.clock.now += 0.5
        answer = self.answers.get((query["dataset"], query["data_id"]), [])
        if callable(answer):
            answer = answer(query)
        if isinstance(answer, tuple):
            if isinstance(answer[0], Exception):
                raise answer[0]
            return answer
        return 200, json.dumps({"msg": "success", "status": 200, "data": answer}).encode()


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class RunTest(unittest.TestCase):
    CODES = ["1101", "1102", "1103", "1104", "1105", "1106", "1107", "2881", "6488"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.report = self.tmp.name
        os.makedirs(os.path.join(self.report, "fundamentals"))
        os.makedirs(os.path.join(self.report, "financials"))
        rows = [[f"{code}.TWO" if code == "6488" else f"{code}.TW", "industry"] for code in self.CODES]
        rows.append(["00631L.TW", "ETF"])                       # ETFs have no statements: never requested
        with open(os.path.join(self.report, "universe.json"), "w", encoding="utf-8") as file:
            json.dump({"fields": ["symbol", "industry"], "markets": {"TW": {"rows": rows}}}, file)
        self.answers = {}
        for index, code in enumerate(self.CODES):
            statements, _ = statements_of(code, "ytd", 100 + index, finance=(code == "2881"))
            for name, dataset in ftw.DATASETS.items():
                self.answers[(dataset, code)] = statements[name]
        self.saved = (ftw.WARMUP_STOCKS, ftw.WARMUP_LIMIT)
        ftw.WARMUP_STOCKS, ftw.WARMUP_LIMIT = 5, 20            # five stocks decide the verdicts in these tests

    def tearDown(self):
        ftw.WARMUP_STOCKS, ftw.WARMUP_LIMIT = self.saved
        self.tmp.cleanup()

    def args(self, **kwargs):
        values = {"report_dir": self.report, "out_dir": None, "budget": 3600.0, "limit": None, "tickers": None,
                  "probe": None, "dry_run": False}
        values.update(kwargs)
        return SimpleNamespace(**values)

    def go(self, answers=None, **kwargs):
        clock, logs = Clock(), []
        http = FakeHttp(self.answers if answers is None else answers, clock)
        code = ftw.run(self.args(**kwargs), http=http, now=NOW, sleep=clock.sleep, clock=clock, log=logs.append,
                       token="")
        return code, http, logs

    def state(self):
        with open(os.path.join(self.report, "fundamentals", ftw.STATE_FILE), encoding="utf-8") as file:
            return json.load(file)

    def file_of(self, symbol):
        return os.path.join(self.report, "financials", symbol + ".json")

    def set_official_eps(self, code, figures):
        store = ftw.tw.empty_store()
        store["data"][code] = {f"{year}Q4": [100, eps, 10, 1] for year, eps in figures.items()}
        path = Path(self.report, "fundamentals", "tw.json")
        path.write_text(json.dumps(ftw.tw.dump_store(store, ftw.tw.target_seasons(TODAY))), encoding="utf-8")

    def interest_migration_fixture(self):
        state = ftw.empty_state()
        state["modes"].update(pl="ytd", cf="ytd")
        current = ftw.fmo.open_season(TODAY)
        for code in self.CODES[1:]:
            age = 40 if code == "1103" else 10 if code == "1102" else 0
            state["fetch"][code] = [(TODAY - timedelta(days=age)).isoformat(), current, "ok"]
        tracked = ("1102", "1103", "1105", "1106", "1107", "2881")
        for code in tracked:
            parsed, _ = parsed_of(code, "ytd", 13, years=range(2025, 2026), finance=code == "2881")
            annual, quarterly, flags = ftw.derive(parsed, state["modes"])
            if code == "2881":
                annual[2025].pop("operatingIncome", None)
                for values in quarterly.values():
                    values.pop("operatingIncome", None)
            ftw.write_stock(os.path.join(self.report, "financials"), f"{code}.TW",
                            *ftw.periods_of(annual, quarterly), flags, NOW, TODAY)
        for code in ("1101", *tracked):
            cf = self.answers[(ftw.DATASETS["cf"], code)]
            cf.extend(tsynth.row(f"2025-{end}", code, "InterestExpense", q * 100, "利息費用")
                      for q, end in tsynth.ENDS.items())
        receipt = {"entries": [{"symbol": "1105.TW"}],
                   "previousRuns": [{"changes": [{"symbol": "1107.TW"}]}]}
        fin.write_atomic(os.path.join(self.report, ftw.FINANCIAL_CORRECTIONS), receipt)
        universe_path = Path(self.report, "universe.json")
        universe = json.loads(universe_path.read_text())
        for row in universe["markets"]["TW"]["rows"]:
            if row[0] == "1106.TW":
                row[1] = "金融保險"
        fin.write_atomic(str(universe_path), universe)
        document = ftw.dump_state(state, NOW)
        document.pop("interestRules")  # v1 state written before this cash-flow rule
        fin.write_atomic(os.path.join(self.report, "fundamentals", ftw.STATE_FILE), document)
        return {code: Path(self.file_of(f"{code}.TW")) for code in tracked}, document["fetch"]

    def test_rule_upgrade_uses_remaining_budget_after_daily_updates_and_resumes_cf_only(self):
        files, original_fetch = self.interest_migration_fixture()
        original = {code: path.read_bytes() for code, path in files.items()}
        budget = 3 * (ftw.request_interval("") + .5) + .6
        result, client, logs = self.go(budget=budget)
        self.assertEqual(result, 0)
        self.assertEqual([(dataset, code) for dataset, code, _ in client.requests],
                         [(dataset, "1101") for dataset in ftw.DATASETS.values()] + [(ftw.DATASETS["cf"], "1103")])
        self.assertTrue(any("time budget" in line for line in logs))
        self.assertEqual(self.state()["interestRules"], {"1101": ftw.RULES_VERSION, "1103": ftw.RULES_VERSION})
        daily_annual = json.loads(Path(self.file_of("1101.TW")).read_text())["annual"]
        index = daily_annual["fy"].index(2025)
        self.assertEqual(daily_annual["values"]["interestExpense"][index], 400)
        self.assertEqual(daily_annual["fieldSrc"][index]["interestExpense"], "finmind")
        changed = json.loads(files["1103"].read_bytes())
        self.assertEqual(changed["annual"]["values"].pop("interestExpense"), [400])
        self.assertEqual(changed["quarterly"]["values"].pop("interestExpense"), [100] * 4)
        for section in ("annual", "quarterly"):
            self.assertTrue(all(fields["interestExpense"] == "finmind" for fields in changed[section].pop("fieldSrc")))
        self.assertEqual(changed, json.loads(original["1103"]))
        self.assertTrue(all(self.state()["fetch"][code] == info for code, info in original_fetch.items()))
        untouched = ("1105", "1106", "1107", "2881")
        self.assertTrue(all(files[code].read_bytes() == original[code] for code in untouched))

        result, client, _ = self.go()
        self.assertEqual(result, 0)
        self.assertEqual([(dataset, code) for dataset, code, _ in client.requests], [(ftw.DATASETS["cf"], "1102")])
        self.assertEqual(self.state()["interestRules"], dict.fromkeys(("1101", "1102", "1103"), ftw.RULES_VERSION))
        before = {code: path.read_bytes() for code, path in files.items()}
        state = self.state()
        state["historyStart"].update(dict.fromkeys(state["fetch"], ftw.START_DATE))
        fin.write_atomic(os.path.join(self.report, "fundamentals", ftw.STATE_FILE), state)
        state_bytes = Path(self.report, "fundamentals", ftw.STATE_FILE).read_bytes()
        result, client, _ = self.go()
        self.assertEqual((result, client.requests), (0, []))
        self.assertEqual({code: path.read_bytes() for code, path in files.items()}, before)
        self.assertEqual(Path(self.report, "fundamentals", ftw.STATE_FILE).read_bytes(), state_bytes)

    def test_backfill_waits_for_interest_and_resumes_each_three_request_stock(self):
        files, _ = self.interest_migration_fixture()
        initial = {code: files[code].read_bytes() for code in ("1102", "1103")}
        queries = []
        for code in initial:
            for name, dataset in ftw.DATASETS.items():
                ordinary = self.answers[dataset, code]
                earlier, _ = statements_of(code, "ytd", 10, years=range(2013, 2016))

                def response(query, ordinary=ordinary, historical=earlier[name]):
                    queries.append(query)
                    return historical if query.get("end_date") else ordinary

                self.answers[dataset, code] = response
        result, _, _ = self.go()
        self.assertEqual(result, 0)
        self.assertFalse(any(query.get("end_date") for query in queries))
        self.assertEqual(set(self.state()["historyStart"]), {"1101"})
        after_interest = files["1102"].read_bytes()

        result, _, _ = self.go(limit=4)
        self.assertEqual(result, 0)
        self.assertEqual(self.state()["historyStart"], dict.fromkeys(("1101", "1103"), ftw.START_DATE))
        self.assertEqual(files["1102"].read_bytes(), after_interest)
        self.assertIn(2013, json.loads(files["1103"].read_bytes())["annual"]["fy"])
        historical = [query for query in queries if query.get("end_date")]
        self.assertTrue(all(query["start_date"] == "2013-01-01" and query["end_date"] == "2014-12-31"
                            for query in historical))
        self.assertEqual(self.go()[0], 0)
        self.assertIn("1102", self.state()["historyStart"])
        self.assertEqual(self.go()[1].requests, [])

    def financial_sector_record(self):
        parsed, _ = parsed_of("2881", "quarter", 7, finance=True, years=range(2015, 2020), extra=())
        parsed["pl"]["2016Q2"].update(rev=-30, kind=1)
        annual, quarterly, flags = ftw.derive(parsed, {"pl": "quarter", "cf": "ytd"})
        annual[2015].pop("epsBasic")
        periods = ftw.periods_of(annual, quarterly)
        out_dir = os.path.join(self.report, "financials")
        ftw.write_stock(out_dir, "2881.TW", *periods, flags, NOW, TODAY)
        path = Path(self.file_of("2881.TW"))
        old = json.loads(path.read_text(encoding="utf-8"))
        old["quality"]["issues"].append("financial-sector-format")
        old["sourceCorrections"] = [
            {"period": "quarterly", "end": "2016-06-30", "field": "revenue", "old": None,
             "new": -30, "source": "FinMind"},
            {"period": "annual", "end": "2019-12-31", "field": "epsBasic",
             "new": old["annual"]["values"]["epsBasic"][-1], "source": "MOPS"},
        ]
        path.write_text(json.dumps(old), encoding="utf-8")
        return path, old

    def test_official_annual_eps_dry_run_then_backfill_without_fetching(self):
        path, original = self.financial_sector_record()
        eps = original["annual"]["values"]["epsBasic"]
        self.set_official_eps("2881", {2015: 8.03, 2016: eps[1] + 0.25, 2017: None,
                                       2018: eps[3] + 0.01, 2019: eps[4] + 0.5})
        before = path.read_bytes()
        code, http, logs = self.go(official_eps_dry_run=True)
        self.assertEqual((code, http.requests, path.read_bytes()), (0, [], before))
        self.assertIn("Official annual EPS: 1 filled, 1 replaced, 1 files", logs)
        self.assertIn("Official annual EPS 2015: 1 filled, 0 replaced", logs)
        self.assertIn("Official annual EPS 2016: 0 filled, 1 replaced", logs)

        code, http, logs = self.go(only_after_backfill=True, tickers=["1101"])
        self.assertEqual((code, http.requests), (0, []))
        self.assertTrue(any("backfill not finished" in line for line in logs))
        actual = json.loads(path.read_text(encoding="utf-8"))
        expected = copy.deepcopy(original)
        expected["annual"]["values"]["epsBasic"][:2] = [8.03, round(eps[1] + 0.25, 4)]
        events = actual.pop("sourceCorrections")
        self.assertEqual(events[:2], expected.pop("sourceCorrections"))
        self.assertEqual([(e["end"], e["field"], e["source"]) for e in events[2:]],
                         [("2015-12-31", "epsBasic", "MOPS"), ("2016-12-31", "epsBasic", "MOPS")])
        self.assertEqual(actual, expected)

        after = path.read_bytes(), path.stat().st_mtime_ns
        code, http, logs = self.go(only_after_backfill=True)
        self.assertEqual((code, http.requests), (0, []))
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), after)
        self.assertIn("Official annual EPS: 0 filled, 0 replaced, 0 files", logs)

    def test_official_annual_eps_applies_even_if_finmind_has_no_requests_left(self):
        path, _ = self.financial_sector_record()
        self.set_official_eps("2881", {2015: 8.03})
        code, http, logs = self.go(limit=0)
        self.assertEqual((code, http.requests), (0, []))
        self.assertTrue(any(line.startswith("PAUSED: --limit 0") for line in logs))
        self.assertEqual(json.loads(path.read_text())["annual"]["values"]["epsBasic"][0], 8.03)

    def test_non_sum_disagreements_stop_the_batch_before_any_write(self):
        path, original = self.financial_sector_record()
        original["annual"]["values"]["epsBasic"][1] = 1.23  # cannot be reproduced by the four quarters
        path.write_text(json.dumps(original), encoding="utf-8")
        self.set_official_eps("2881", {2015: 8.03, 2016: 9.8})
        before = path.read_bytes()
        code, http, logs = self.go(only_after_backfill=True)
        self.assertEqual((code, http.requests, path.read_bytes()), (1, [], before))
        self.assertIn("Official annual EPS non-sum FinMind disagreements: 1/1 company-years", logs)
        self.assertTrue(any("more than 5%" in line for line in logs))

    def test_full_run_writes_every_stock_then_the_second_run_asks_nothing(self):
        code, http, logs = self.go()
        self.assertEqual(code, 0)
        self.assertEqual(len(http.requests), 3 * len(self.CODES))                # 9 stocks, the ETF skipped
        self.assertNotIn("00631L", {req[1] for req in http.requests})
        self.assertTrue(any(line.startswith("FinMind statements DONE") for line in logs), logs[-2:])
        self.assertTrue(os.path.exists(self.file_of("1101.TW")))
        self.assertTrue(os.path.exists(self.file_of("6488.TWO")))
        state = self.state()
        self.assertEqual((state["modes"]["pl"], state["modes"]["cf"]), ("ytd", "ytd"))
        self.assertIn("EPS", state["types"]["pl"])
        code, http, _ = self.go()
        self.assertEqual((code, http.requests), (0, []))

    def test_budget_pauses_after_the_first_decided_stocks_and_the_next_run_finishes(self):
        code, http, logs = self.go(budget=200.0)
        self.assertEqual(code, 0)
        self.assertLess(len(http.requests), 3 * len(self.CODES))
        self.assertTrue(any(line.startswith("PAUSED: time budget") for line in logs), logs[-3:])
        self.assertEqual(len(self.state()["fetch"]), 5)                           # the first five decided the verdicts
        code, http, logs = self.go()
        self.assertEqual(len(http.requests), 3 * (len(self.CODES) - 5))          # the partly fetched stock is asked again
        self.assertTrue(any(line.startswith("FinMind statements DONE") for line in logs), logs[-2:])

    def test_token_refused_stops_the_run_with_status_one(self):
        answers = dict(self.answers)
        answers[(ftw.DATASETS["bs"], self.CODES[2])] = (403, b"Forbidden")
        code, _, logs = self.go(answers=answers)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("STOPPED: FinMind refused") for line in logs), logs[-3:])

    def test_request_limit_is_a_pause_and_keeps_the_stocks_already_written(self):
        answers = dict(self.answers)
        answers[(ftw.DATASETS["pl"], "1107")] = (402, json.dumps(
            {"msg": "Requests reach the upper limit.", "status": 402}).encode())
        code, _, logs = self.go(answers=answers)
        self.assertEqual(code, 0)
        self.assertTrue(any(line.startswith("PAUSED: FinMind request limit") for line in logs), logs[-3:])
        self.assertTrue(os.path.exists(self.file_of("1101.TW")))
        self.assertNotIn("1107", self.state()["fetch"])

    def test_limit_counts_requests(self):
        code, http, logs = self.go(limit=4)
        self.assertEqual(len(http.requests), 4)
        self.assertTrue(any(line.startswith("PAUSED: --limit 4") for line in logs), logs[-3:])

    def test_probe_prints_every_type_and_writes_nothing(self):
        code, http, logs = self.go(probe=["1101", "2881"])
        self.assertEqual((code, len(http.requests)), (0, 6))
        text = "\n".join(logs)
        self.assertIn("CashDividendsPaid | 發放現金股利", text)
        self.assertIn("dividendsPaid(0)", text)
        self.assertIn("NoncontrollingInterests | 淨利（淨損）歸屬於非控制權益 | ", text)
        self.assertIn("— (not used)", text)
        self.assertIn("nothing written", text)
        self.assertFalse(os.path.exists(self.file_of("1101.TW")))
        self.assertFalse(os.path.exists(os.path.join(self.report, "fundamentals", ftw.STATE_FILE)))

    def test_dry_run_is_offline_and_states_the_estimate(self):
        code, http, logs = self.go(dry_run=True)
        self.assertEqual((code, http.requests), (0, []))
        text = "\n".join(logs)
        self.assertIn("dry run (offline): 9 listed stocks, 9 to fetch now", text)
        self.assertIn("full backfill: 9 stocks x 3 = 27 requests", text)
        self.assertIn("300 per hour without", text)
        self.assertFalse(os.path.exists(os.path.join(self.report, "fundamentals", ftw.STATE_FILE)))

    def test_dry_run_limits_the_plan_to_the_requested_tickers(self):
        code, http, logs = self.go(dry_run=True, tickers=["1102", "2881"])
        self.assertEqual((code, http.requests), (0, []))
        text = "\n".join(logs)
        self.assertIn("2 to fetch now", text)
        self.assertIn("6 requests", text)
        self.assertIn("first stocks: 1102, 2881", text)
        self.assertFalse(os.path.exists(os.path.join(self.report, "fundamentals", ftw.STATE_FILE)))

    def test_only_after_backfill_waits_for_the_manual_backfill(self):
        code, http, logs = self.go(only_after_backfill=True)
        self.assertEqual((code, http.requests), (0, []))
        self.assertTrue(any("backfill not finished (0/9 stocks fetched)" in line for line in logs), logs)
        code, _, _ = self.go()                                                  # the manual backfill
        self.assertEqual(code, 0)
        code, http, logs = self.go(only_after_backfill=True)                    # now the daily run goes ahead
        self.assertEqual(code, 0)
        self.assertFalse(any("backfill not finished" in line for line in logs), logs)

    def current_answers(self):
        answers = {}
        for index, code in enumerate(self.CODES):
            statements, _ = statements_of(code, "ytd", 100 + index, extra=((2026, 1), (2026, 2)), finance=(code == "2881"))
            answers.update({(dataset, code): statements[name] for name, dataset in ftw.DATASETS.items()})
        return answers

    def test_a_partly_published_quarter_already_marked_ok_is_fetched_again_and_heals(self):
        self.answers = self.current_answers()
        balance = (ftw.DATASETS["bs"], "1103")
        partial = {**self.answers, balance: [row for row in self.answers[balance] if row["date"] != "2026-06-30"]}
        self.assertEqual(self.go(answers=partial)[0], 0)
        state = self.state()
        self.assertEqual(state["fetch"]["1103"], [TODAY.isoformat(), "2026Q2", "ok"])
        self.assertEqual(self.go()[1].requests, [])                               # not before the cadence allows it
        for info in state["fetch"].values():
            info[0] = "2026-09-10"
        Path(self.report, "fundamentals", ftw.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
        _, http, _ = self.go()
        self.assertEqual([request[1] for request in http.requests], ["1103"] * 3)
        with open(self.file_of("1103.TW"), encoding="utf-8") as file:
            self.assertIsNotNone(json.load(file)["quarterly"]["values"]["totalAssets"][-1])
        self.assertEqual(self.go()[1].requests, [])

    def null_quarter_with_mops(self):
        """1103's newest revenue is null and tw.json has both year-to-date figures → the quarter MOPS gives."""
        path = Path(self.file_of("1103.TW"))
        document = json.loads(path.read_text())
        revenue = document["quarterly"]["values"]["revenue"]
        first, second = revenue[-2:]
        revenue[-1] = None
        fin.write_atomic(str(path), document)
        store = ftw.tw.empty_store()
        store["data"]["1103"] = {"2026Q1": [first / 1000, None, None, 0], "2026Q2": [(first + second) / 1000, None, None, 0]}
        Path(self.report, "fundamentals", "tw.json").write_text(
            json.dumps(ftw.tw.dump_store(store, ["2026Q1", "2026Q2"])), encoding="utf-8")
        return second

    def assert_filled(self, expected):
        with open(self.file_of("1103.TW"), encoding="utf-8") as file:
            section = json.load(file)["quarterly"]
        self.assertAlmostEqual(section["values"]["revenue"][-1], expected, delta=1000)
        self.assertEqual(section["fieldSrc"][-1]["revenue"], "mops")

    def run_workflow(self, answers=None):
        """The daily workflow's own command line."""
        clock, logs = Clock(), []
        http = FakeHttp(self.answers if answers is None else answers, clock)
        args = ftw.parse_args(["--report-dir", self.report, "--budget", "1500", "--only-after-backfill"])
        code = ftw.run(args, http=http, now=NOW, sleep=clock.sleep, clock=clock, log=logs.append, token="")
        return code, http, logs

    def test_workflow_run_fills_from_mops_with_an_empty_finmind_plan(self):
        self.answers = self.current_answers()
        self.go()
        expected = self.null_quarter_with_mops()
        code, http, logs = self.run_workflow()
        self.assertEqual((code, http.requests), (0, []))
        self.assertTrue(any("plan: 0 daily stocks" in line for line in logs), logs)
        self.assert_filled(expected)

    def test_workflow_run_fills_from_mops_when_finmind_stops_early(self):
        self.answers = self.current_answers()
        self.go()
        limit = json.dumps({"msg": "Requests reach the upper limit.", "status": 402}).encode()
        path = Path(self.file_of("1103.TW"))
        original, state = path.read_text(encoding="utf-8"), self.state()
        for info in state["fetch"].values():
            info[:2] = ["2026-08-01", "2026Q1"]                                    # every stock is due again
        for answer, status, marker in (((402, limit), 0, "PAUSED: FinMind request limit"),
                                       ((403, b"Forbidden"), 1, "STOPPED: FinMind refused")):
            with self.subTest(marker):
                Path(self.report, "fundamentals", ftw.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
                path.write_text(original, encoding="utf-8")
                expected = self.null_quarter_with_mops()
                code, _, logs = self.run_workflow(dict.fromkeys(self.answers, answer))
                self.assertEqual(code, status)
                self.assertTrue(any(line.startswith(marker) for line in logs), logs[-3:])
                self.assertEqual(self.state()["fetch"], state["fetch"])             # nothing was fetched
                self.assert_filled(expected)

    def test_undecided_verdicts_stop_the_run_and_write_nothing(self):
        ftw.WARMUP_LIMIT = 5
        answers = dict(self.answers)
        for code in self.CODES:                                                  # one EPS line per stock: no evidence
            answers[(ftw.DATASETS["pl"], code)] = [row for row in self.answers[(ftw.DATASETS["pl"], code)]
                                                   if row["origin_name"] == "基本每股盈餘（元）"][:1]
        code, _, logs = self.go(answers=answers)
        self.assertEqual(code, 1)
        self.assertTrue(any("not decided" in line for line in logs), logs[-3:])
        self.assertFalse(os.path.exists(self.file_of("1101.TW")))


class PlanTest(unittest.TestCase):
    def test_never_fetched_first_then_behind_then_empty_and_current_skipped(self):
        target = ftw.fmo.due_season(TODAY)
        state = ftw.load_state(None)
        state["fetch"] = {
            "1101": [TODAY.isoformat(), target, "ok"],                                   # current: skipped
            "1102": [(TODAY - timedelta(days=10)).isoformat(), "2026Q1", "ok"],          # a quarter behind
            "1103": [(TODAY - timedelta(days=40)).isoformat(), None, "empty"],           # rechecked after 30 days
            "1104": [(TODAY - timedelta(days=2)).isoformat(), None, "empty"],            # not yet
        }
        chosen = ftw.plan(state, ["1101", "1102", "1103", "1104", "1105"], TODAY)
        self.assertEqual(chosen, [("1105", "new"), ("1102", f"behind {target}"), ("1103", "empty")])

    def test_incomplete_quarters_are_rechecked_weekly_then_monthly_and_forgotten_once_complete(self):
        # 2026Q3 is due on 2026-11-21: weekly until 2026-12-21, monthly after it.
        def chosen(today, checked, incomplete):
            state = ftw.load_state(None)
            state["fetch"] = {"6214": [checked, "2026Q3", "ok"]}
            return ftw.plan(state, ["6214"], today, (), incomplete)

        partial = {"6214": ("revenue",)}
        due = [("6214", "incomplete 2026Q3")]
        self.assertEqual(chosen(date(2026, 11, 18), "2026-11-12", partial), [])
        self.assertEqual(chosen(date(2026, 11, 19), "2026-11-12", partial), due)
        self.assertEqual(chosen(date(2026, 12, 21), "2026-12-01", partial), [])
        self.assertEqual(chosen(date(2026, 12, 31), "2026-12-01", partial), due)
        self.assertEqual(chosen(date(2026, 12, 31), "2026-12-01", {}), [])

    def test_a_state_file_of_another_version_is_refused(self):
        with self.assertRaises(ftw.StoreError):
            ftw.load_state({"version": 9})


def quarter_document(columns, field_sources=None, year=2026, **extra):
    """A FinMind file with quarters 1..n of `year`; columns: {field: [value per quarter]}."""
    count = len(next(iter(columns.values())))
    section = {"end": [ftw.tw.quarter_end(year, q).isoformat() for q in range(1, count + 1)], "fy": [year] * count,
               "fq": list(range(1, count + 1)), "src": ["finmind"] * count, "values": copy.deepcopy(columns)}
    if field_sources:
        section["fieldSrc"] = field_sources
    return {"version": fin.VERSION, "symbol": "6214.TW", "market": "TW", "currency": "TWD", "fyEndMonth": 12,
            "annual": {"end": [], "fy": [], "values": {}}, "quarterly": section,
            "split": {"adjusted": False, "events": []}, "quality": {"level": "good", "issues": []}, **extra}


class MissingCellsTest(unittest.TestCase):
    def missing(self, nulls=(), field_sources=None, **columns):
        values = {**{field: [1, 2, 3] for field in ftw.EXPECTED_CELLS}, **{field: [1, 2, None] for field in nulls}, **columns}
        return ftw.missing_cells(quarter_document(values, field_sources), "2026Q3")

    def test_every_statement_of_the_quarter_is_needed(self):
        self.assertEqual(self.missing(), ())
        self.assertEqual(self.missing(["totalAssets", "equity"]), ("totalAssets", "equity"))
        self.assertEqual(self.missing(["operatingCashFlow"]), ("operatingCashFlow",))

    def test_a_line_the_format_never_has_is_not_expected(self):
        self.assertEqual(self.missing(revenue=[None] * 3), ())
        self.assertEqual(self.missing(revenue=[None, 2, None]), ("revenue",))

    def test_yahoo_supplement_or_mops_fill_does_not_hide_a_missing_finmind_statement(self):
        yahoo = [None, None, {"totalAssets": "yahoo", "equity": "yahoo"}]
        self.assertEqual(self.missing(field_sources=yahoo), ("totalAssets", "equity"))
        mops = [None, None, {"revenue": "mops", "netIncome": "mops"}]
        self.assertEqual(self.missing(["pretaxIncome"], field_sources=mops), ("pretaxIncome",))
        self.assertEqual(self.missing(field_sources=mops), ())


# 6214, 2026: tw.json year-to-date rows (NT$ thousand) and the stored FinMind singles
YTD_6214 = {"2026Q1": [11968686, 2.64, 718327, 0], "2026Q2": [27367791, 6.15, 1673093, 0],
            "2026Q3": [46384555, 7.38, 2008880, 0]}
STORED_6214 = {1: {"revenue": 11968686000, "netIncome": 718327000, "epsBasic": 2.64},
               2: {"revenue": 15399105000, "netIncome": 954766000, "epsBasic": 3.51}, 3: {}}


class MopsQuarterTest(unittest.TestCase):
    def values(self, rows=None, stored=None, quarter=3, **kwargs):
        return ftw.mops_quarter_values(2026, quarter, {**YTD_6214, **(rows or {})},
                                       copy.deepcopy({**STORED_6214, **(stored or {})}), **kwargs)

    def test_third_quarter_is_nine_months_less_six(self):
        self.assertEqual(self.values(), ({"revenue": 19016764000, "netIncome": 335787000, "epsBasic": 1.23}, {}))

    def test_first_quarter_is_the_published_figure(self):
        self.assertEqual(self.values(stored={1: {}}, quarter=1)[0],
                         {"revenue": 11968686000, "netIncome": 718327000, "epsBasic": 2.64})

    def test_stored_values_are_not_proposed(self):
        self.assertEqual(self.values(stored={3: {"revenue": 1, "epsBasic": 1.0}})[0], {"netIncome": 335787000})

    def test_both_year_to_date_values_must_be_official_mops_figures(self):
        values, held = self.values(rows={"2026Q2": [27367791, 6.15, None, 0]})
        self.assertEqual((sorted(values), held), (["epsBasic", "revenue"], {"netIncome": "no official year-to-date pair"}))
        values, held = self.values(rows={"2026Q2": None})
        self.assertEqual((values, len(held)), ({}, 3))
        values, held = self.values(rows={"2026Q3": [46384555, 7.38, 2008880, ftw.tw.FLAG_OPENAPI]})
        self.assertEqual((values, set(held.values())), ({}, {"provisional OpenAPI figure"}))

    def test_earlier_stored_quarters_must_be_present_and_agree(self):
        values, held = self.values(stored={2: {"revenue": 14000000000, "netIncome": None, "epsBasic": 3.4}})
        self.assertEqual(values, {})
        self.assertEqual(held, {"revenue": "stored quarters disagree with MOPS", "netIncome": "earlier quarter missing",
                                "epsBasic": "stored quarters disagree with MOPS"})

    def test_financial_format_or_negative_revenue_is_held(self):
        for kwargs in ({"financial": True}, {"rows": {"2026Q3": [46384555, 7.38, 2008880, 1 << 1]}}):
            values, held = self.values(**kwargs)
            self.assertEqual((sorted(values), held), (["epsBasic", "netIncome"], {"revenue": "financial-format revenue"}))
        values, held = self.values(rows={"2026Q3": [27000000, 7.38, 2008880, 0]})
        self.assertEqual((sorted(values), held), (["epsBasic", "netIncome"], {"revenue": "negative revenue"}))

    def test_eps_is_held_when_the_share_count_moves_in_the_year(self):
        held = self.values(rows={"2026Q3": [46384555, 6.9, 2008880, 0]})[1]              # 272m → 291m shares
        self.assertEqual(held, {"epsBasic": "share count changed in the year"})
        held = self.values(splits=[(date(2026, 8, 1), 2.0)])[1]
        self.assertEqual(held, {"epsBasic": "split in the year"})
        # A yearly EPS near zero says little about the shares; the best report of the year still does (6591, 2026).
        rows = {"2026Q1": [325120, 0.75, 30943, 0], "2026Q2": [544167, 0.73, 30178, 0], "2026Q3": [822817, -0.05, -1989, 0]}
        stored = {1: {"netIncome": 30943000, "epsBasic": 0.75}, 2: {"netIncome": -765000, "epsBasic": -0.02},
                  3: {"netIncome": -32167000, "revenue": 1}}
        self.assertEqual(self.values(rows, stored), ({"epsBasic": -0.78}, {}))
        stored[1]["netIncome"] = None
        rows["2026Q1"][2] = None
        self.assertEqual(self.values(rows, stored)[1], {"epsBasic": "share count not verifiable"})

    def test_update_records_provenance_and_a_later_finmind_answer_coexists(self):
        columns = {field: [STORED_6214[q].get(field) for q in (1, 2, 3)] for field in ftw.MOPS_FIELDS}
        columns["epsBasic"][2] = 1.22
        official = {"6214": YTD_6214}
        with tempfile.TemporaryDirectory() as out:
            path = os.path.join(out, "6214.TW.json")
            fin.write_atomic(path, quarter_document(columns))
            before = json.loads(Path(path).read_text())
            updates, held = ftw.mops_quarter_updates(out, {"6214": "6214.TW"}, official, set(), NOW, QUIET)
            self.assertEqual((list(updates), held), ([path], []))
            self.assertEqual(json.loads(Path(path).read_text()), before)                 # planned, not written
            fin.write_atomic(path, updates[path])
            section = updates[path]["quarterly"]
            self.assertEqual(section["values"]["revenue"], [11968686000, 15399105000, 19016764000])
            self.assertEqual(section["values"]["epsBasic"][2], 1.22)
            self.assertEqual(section["fieldSrc"], [None, None, {"revenue": "mops", "netIncome": "mops"}])
            self.assertEqual([(row["field"], row["old"], row["source"]) for row in updates[path]["sourceCorrections"]],
                             [("revenue", None, "MOPS"), ("netIncome", None, "MOPS")])
            self.assertEqual(ftw.mops_quarter_updates(out, {"6214": "6214.TW"}, official, set(), NOW, QUIET)[0], {})
            answer = [fin.period("2026-09-30", {"revenue": 19016764000, "netIncome": 335787000, "pretaxIncome": 5}, "finmind")]
            self.assertEqual(ftw.write_stock(out, "6214.TW", [], answer, set(), NOW, TODAY), "written")
            section = json.loads(Path(path).read_text())["quarterly"]
            self.assertEqual((section["values"]["revenue"][2], section["values"]["pretaxIncome"][2]), (19016764000, 5))
            self.assertEqual(section["fieldSrc"][2]["revenue"], "mops")

    def test_a_cell_corrected_before_is_left_alone(self):
        columns = {field: [STORED_6214[q].get(field) for q in (1, 2, 3)] for field in ftw.MOPS_FIELDS}
        corrections = [{"period": "quarterly", "end": "2026-09-30", "field": "revenue", "old": 5, "new": None}]
        with tempfile.TemporaryDirectory() as out:
            path = os.path.join(out, "6214.TW.json")
            fin.write_atomic(path, quarter_document(columns, sourceCorrections=corrections))
            updates, held = ftw.mops_quarter_updates(
                out, {"6214": "6214.TW"}, {"6214": YTD_6214}, set(), NOW, QUIET)
        self.assertIsNone(updates[path]["quarterly"]["values"]["revenue"][2])
        self.assertEqual(held, [("6214.TW", "2026Q3", "revenue", "cell already corrected")])


# 2006, 2026 (NT$ thousand): FinMind's third "quarter" is the nine-month income statement; EPS alone is the quarter
YTD_2006 = {"2026Q1": [13602390, 1.66, 1211982, 0], "2026Q2": [29865731, 4.07, 2971876, 0],
            "2026Q3": [45638071, 6.47, 4721418, 0]}
STORED_2006 = {"revenue": [13602390, 16263341, 45638071], "costOfRevenue": [11598009, 13331981, 37822132],
               "grossProfit": [2004381, 2931360, 7815939], "operatingIncome": [1390762, 2222219, 5652901],
               "nonOperating": [130372, 123392, 365318], "pretaxIncome": [1521134, 2345611, 6018219],
               "taxProvision": [302993, 571411, 1259841], "netIncome": [1211982, 1759894, 4721418]}
EMPTIED_2006 = ("costOfRevenue", "grossProfit", "pretaxIncome", "taxProvision", "operatingIncome", "nonOperating")


class CumulativeQuarterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "2006.TW.json")
        columns = {field: [value * 1000 for value in values] for field, values in STORED_2006.items()}
        fin.write_atomic(str(self.path), {**quarter_document({
            **columns, "epsBasic": [1.66, 2.41, 2.4], "operatingCashFlow": [2364921000, 1298528000, 1461496000],
            "totalAssets": [1, 2, 3], "equity": [1, 2, 3]}), "symbol": "2006.TW"})

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def last(self, document=None):
        section = (document or self.read())["quarterly"]
        return {field: values[2] for field, values in section["values"].items()}

    def repair(self, rows=None, financial=()):
        updates = ftw.cumulative_updates(self.tmp.name, {"2006": "2006.TW"}, {"2006": {**YTD_2006, **(rows or {})}},
                                         set(financial), NOW, QUIET)
        for path, document in updates.items():
            fin.write_atomic(path, document)
        return updates

    def raw(self, fourth=None):
        """The same answer as fmo / parse_stock seasons, optionally with a fourth quarter."""
        names = {"revenue": "rev", "netIncome": "ni"}
        rows = {f"2026Q{q}": {names.get(field, field): values[q - 1] * 1000 for field, values in STORED_2006.items()}
                | {"eps": [1.66, 2.41, 2.4][q - 1], "kind": 0} for q in (1, 2, 3)}
        if fourth:
            rows["2026Q4"] = {**rows["2026Q1"], **fourth}
        return rows

    def test_repair_replaces_the_proven_amounts_and_empties_the_lines_cumulative_with_them(self):
        self.repair()
        last = self.last()
        self.assertEqual((last["revenue"], last["netIncome"]), (15772340000, 1749542000))
        self.assertEqual((last["epsBasic"], last["operatingCashFlow"], last["totalAssets"]), (2.4, 1461496000, 3))
        self.assertTrue(all(last[field] is None for field in EMPTIED_2006))
        document = self.read()
        self.assertEqual(document["quarterly"]["fieldSrc"][2], {"revenue": "mops", "netIncome": "mops"})
        audit = {row["field"]: (row["old"], row["new"], row["source"]) for row in document["sourceCorrections"]}
        self.assertEqual(audit["revenue"], (45638071000, 15772340000, "MOPS"))
        self.assertEqual(audit["pretaxIncome"], (6018219000, None, "MOPS"))
        self.assertEqual(set(audit), {"revenue", "netIncome", *EMPTIED_2006})
        self.assertEqual(self.repair(), {})
        self.assertIn("pretaxIncome", ftw.missing_cells(document, "2026Q3"))             # asked again

    def test_without_the_full_proof_nothing_is_replaced(self):
        for rows in ({"2026Q2": [None, 4.07, None, 0]}, {"2026Q2": [29865731, 4.07, 2971876, ftw.tw.FLAG_OPENAPI]},
                     {"2026Q2": [29865700, 4.07, 2971800, 0]}, {"2026Q3": [45638070 + 5, 6.47, 4721418 + 5, 0]}):
            self.assertEqual(self.repair(rows), {}, rows)
        self.assertEqual(self.repair(financial=["2006.TW"]), {})
        # A real quarter after a negligible half-year is not distinguishable from a cumulative one.
        self.assertEqual(ftw.cumulative_fields({"2026Q1": [10, 0.1, 10, 0], "2026Q2": [1010, 1, 1010, 0]}, 2026, 2,
                                               {1: {"revenue": 10000}, 2: {"revenue": 1010000}}), {})

    # 5439 2024 (NT$ thousand): tw.json has no net income before Q4, and FinMind's fourth "quarter" is the full year.
    YTD_5439 = {"2024Q1": [923978, 1.08, None, 0], "2024Q2": [1926238, 2.05, None, 0], "2024Q3": [2983451, 2.5, None, 0],
                "2024Q4": [4177705, 3.51, 326769, 0]}
    INCOME_5439 = [99959000, 90258000, 42070000, 326769000]

    def income_file(self, rows, eps=(1.08, 0.97, 0.45, 1.01), revenue=(923978000, 1002260000, 1057213000, 1194254000)):
        document = {**quarter_document({"revenue": list(revenue), "netIncome": self.INCOME_5439, "epsBasic": list(eps)}, year=2024),
                    "symbol": "5439.TWO"}
        document["annual"] = {"end": ["2024-12-31"], "fy": [2024], "src": ["finmind"],
                              "values": {"revenue": [4177705000], "netIncome": [559056000], "epsBasic": [3.51]}}
        path = Path(self.tmp.name, "5439.TWO.json")
        fin.write_atomic(str(path), document)
        return ftw.cumulative_updates(self.tmp.name, {"5439": "5439.TWO"}, {"5439": rows}, set(), NOW, QUIET).get(str(path))

    def test_a_full_year_income_stored_as_the_fourth_quarter_is_split_and_the_year_no_longer_counts_it_twice(self):
        document = self.income_file(self.YTD_5439)
        self.assertEqual(document["quarterly"]["values"]["netIncome"], [*self.INCOME_5439[:3], 94482000])
        self.assertEqual(document["annual"]["values"]["netIncome"], [326769000])
        self.assertEqual(document["annual"]["values"]["revenue"], [4177705000])
        self.assertEqual([(row["period"], row["old"], row["new"], row["source"]) for row in document["sourceCorrections"]],
                         [("quarterly", 326769000, 94482000, "MOPS"), ("annual", 559056000, 326769000, "MOPS")])
        raw = {f"2024Q{q}": {"rev": 1, "ni": self.INCOME_5439[q - 1], "eps": (1.08, 0.97, 0.45, 1.01)[q - 1], "kind": 0}
               for q in (1, 2, 3, 4)}
        self.assertEqual(ftw.drop_cumulative(raw, "quarter", self.YTD_5439), {"2024Q4": ("netIncome",)})
        self.assertEqual(raw["2024Q4"]["ni"], 94482000)

    def test_a_full_year_income_needs_the_eps_behind_it(self):
        rows = self.YTD_5439
        self.assertIsNone(self.income_file({**rows, "2024Q4": [4177705, 3.51, 326700, 0]}))
        self.assertIsNone(self.income_file({**rows, "2024Q4": [4177705, 3.51, 326769, ftw.tw.FLAG_OPENAPI]}))
        self.assertIsNone(self.income_file(rows, eps=(1.08, 0.97, None, 1.01)))
        self.assertIsNone(self.income_file(rows, eps=(0.01, -0.02, 0.03, 3.49)))       # the earlier incomes are what is wrong
        # A cumulative revenue is repaired by its own proof first; the income follows in the next run.
        document = self.income_file(rows, revenue=(923978000, 1002260000, 1057213000, 4177705000))
        self.assertEqual(document["quarterly"]["values"]["revenue"][3], 1194254000)
        self.assertEqual(document["quarterly"]["values"]["netIncome"], self.INCOME_5439)
        self.assertEqual(document["annual"]["values"]["revenue"], [4177705000])

    # 6763 2023 (NT$ thousand): tw.json only has the full year, and FinMind's third "quarter" is the nine-month income.
    INCOME_6763 = [91994, 94803, 288595, 108228]

    def in_year(self, income=None, eps=(5.09, 5.15, 5.53, 5.89), full=(1549005, 21.66, 396823, 0), quarter=3):
        stored = {q: {"revenue": 388156000, "netIncome": n and n * 1000, "epsBasic": e}
                  for q, n, e in zip((1, 2, 3, 4), income or self.INCOME_6763, eps, strict=True)}
        return ftw.cumulative_fields({"2023Q4": list(full)}, 2023, quarter, stored)

    def test_a_middle_quarter_is_split_when_the_official_year_shows_what_was_counted_twice(self):
        self.assertEqual(self.in_year(), {"netIncome": 101798000})
        self.assertEqual(sum(self.INCOME_6763) - 288595 + 101798, 396823)
        self.assertEqual(self.in_year(quarter=2), {})                                         # only the quarter that explains it
        self.assertEqual(self.in_year(income=[91994, 94803, 101798, 108228]), {})             # agrees with the year
        self.assertEqual(self.in_year(income=[91994, 94803, 288605, 108228]), {})             # not exactly the earlier quarters
        self.assertEqual(self.in_year(income=[91994, None, 288595, 108228]), {})
        self.assertEqual(self.in_year(eps=(5.09, 5.15, 15.7, 5.89)), {})                      # its EPS is that of the stored amount
        self.assertEqual(self.in_year(full=(1549005, 21.66, 396823, ftw.tw.FLAG_OPENAPI)), {})

    def test_the_stored_year_follows_the_middle_quarter(self):
        columns = {"revenue": [382264000, 375556000, 388156000, 403029000], "epsBasic": [5.09, 5.15, 5.53, 5.89],
                   "netIncome": [value * 1000 for value in self.INCOME_6763]}
        document = {**quarter_document(columns, year=2023), "symbol": "6763.TWO"}
        document["annual"] = {"end": ["2023-12-31"], "fy": [2023], "src": ["finmind"], "values": {"netIncome": [583620000]}}
        path = str(Path(self.tmp.name, "6763.TWO.json"))
        fin.write_atomic(path, document)

        def run():
            return ftw.cumulative_updates(self.tmp.name, {"6763": "6763.TWO"}, {"6763": {"2023Q4": [1549005, 21.66, 396823, 0]}},
                                          set(), NOW, QUIET)
        repaired = run()[path]
        self.assertEqual(repaired["quarterly"]["values"]["netIncome"], [91994000, 94803000, 101798000, 108228000])
        self.assertEqual(repaired["annual"]["values"]["netIncome"], [396823000])
        fin.write_atomic(path, repaired)
        self.assertEqual(run(), {})

    def test_lines_that_do_not_add_up_on_the_cumulative_basis_stay(self):
        document = self.read()
        for field, value in (("costOfRevenue", 12892142000), ("pretaxIncome", 2151474000), ("taxProvision", 385437000)):
            document["quarterly"]["values"][field][2] = value
        fin.write_atomic(str(self.path), document)
        self.repair()
        last = self.last()
        self.assertEqual((last["costOfRevenue"], last["pretaxIncome"], last["operatingIncome"]),
                         (12892142000, 2151474000, 5652901000))

    def finmind_again(self, raw):
        annual, quarterly, flags = ftw.answer_periods({"pl": raw, "bs": {}, "cf": {}}, {"pl": "quarter", "cf": "ytd"},
                                                      None, YTD_2006)
        ftw.write_stock(self.tmp.name, "2006.TW", annual, quarterly, flags, NOW, TODAY)

    def test_the_same_wrong_answer_or_yahoo_value_does_not_come_back(self):
        self.repair()
        before = self.last()
        self.finmind_again(self.raw())
        self.assertEqual(self.last(), before)
        yahoo = [fin.period("2026-09-30", {"revenue": 45638071000, "netIncome": 4721418000})]
        merged, _ = fin.merge_section(fin.read_section(self.read()["quarterly"])[0], yahoo, "quarterly", TODAY.isoformat())
        self.assertEqual((merged[2]["values"]["revenue"], merged[2]["values"]["netIncome"]), (15772340000, 1749542000))

    def test_year_totals_use_the_real_third_quarter(self):
        self.repair()
        self.finmind_again(self.raw({"rev": 14000000000, "ni": 1500000000}))
        annual = self.read()["annual"]["values"]
        self.assertEqual((annual["revenue"], annual["netIncome"]), ([59638071000], [6221418000]))
        self.assertNotIn("costOfRevenue", annual)                                 # Q3 unknown → no total
        self.assertEqual(self.read()["quarterly"]["values"]["revenue"][3], 14000000000)

    def test_a_corrected_finmind_answer_fills_the_emptied_lines(self):
        self.repair()
        raw = self.raw()
        raw["2026Q3"].update(rev=15772340000, ni=1749542000, costOfRevenue=12892142000, grossProfit=2880198000,
                             pretaxIncome=2151474000, taxProvision=385437000, operatingIncome=2039920000,
                             nonOperating=111554000)
        self.finmind_again(raw)
        last = self.last()
        self.assertEqual((last["revenue"], last["costOfRevenue"], last["pretaxIncome"]),
                         (15772340000, 12892142000, 2151474000))
        self.assertEqual(ftw.missing_cells(self.read(), "2026Q3"), ())

    def test_a_single_quarter_mode_is_required(self):
        raw = self.raw()
        self.assertEqual(ftw.drop_cumulative(raw, "ytd", YTD_2006), {})
        self.assertEqual(raw, self.raw())

    def test_other_disagreements_with_mops_only_ask_for_another_fetch(self):
        document = self.read()
        document["quarterly"]["values"]["revenue"][2] = 14000000000
        document["quarterly"]["values"]["netIncome"][2] = 1749540000                      # rounding: fine
        fin.write_atomic(str(self.path), document)
        self.assertEqual(self.repair(), {})
        state = ftw.load_state(None)
        state["fetch"] = {"2006": ["2026-11-01", "2026Q3", "ok"]}
        found = ftw.incomplete_stocks(state, {"2006": "2006.TW"}, self.tmp.name, {"2006": YTD_2006})
        self.assertEqual(found, {"2006": ("revenue differs from MOPS",)})
        self.assertEqual(self.read(), document)


class GrowthTieTest(unittest.TestCase):
    def finmind_document(self, eps):
        ends = [ftw.tw.quarter_end(year, quarter).isoformat() for year, quarter in
                [(2024, 1), (2024, 2), (2024, 3), (2024, 4), (2025, 1), (2025, 2), (2025, 3), (2025, 4), (2026, 1), (2026, 2)]]
        return {"version": 1, "quality": {"level": "good"}, "annual": {"end": [], "fy": []},
                "quarterly": {"end": ends, "fy": [2024] * 4 + [2025] * 4 + [2026] * 2,
                              "fq": [1, 2, 3, 4, 1, 2, 3, 4, 1, 2], "src": ["finmind"] * 10,
                              "values": {"epsBasic": eps, "revenue": [100 + i for i in range(10)]}}}

    def test_statement_files_with_finmind_src_are_finmind_candidates(self):
        document = self.finmind_document([1.0 + i * 0.1 for i in range(10)])
        level, quarterly, _ = growth.financials_blocks(document, date(2026, 10, 15))
        self.assertEqual(quarterly["src"], "finmind")
        self.assertEqual(level, "good")

    def test_on_a_tie_of_source_tier_the_growth_history_candidate_wins(self):
        document = self.finmind_document([1.0 + i * 0.1 for i in range(10)])
        growth_history = (None, {"eps": [9.0], "rev": [], "mask": 0, "end": "2026-06-30", "src": "finmind",
                                 "derived": 0}, None)
        result = growth.build_document([("2330.TW", document)], NOW, {"2330.TW": [growth_history]})
        row = dict(zip(growth.FIELDS, result["rows"][0], strict=False))
        self.assertEqual(row["src"], "finmind")
        self.assertEqual(row["epsQ"], [9.0])                                     # not the statement file's YoY
        without = growth.build_document([("2330.TW", document)], NOW, {})
        self.assertNotEqual(dict(zip(growth.FIELDS, without["rows"][0], strict=False))["epsQ"], [9.0])

    def test_the_growth_history_uses_the_quarters_the_statement_file_corrected(self):
        fmo = ftw.fmo
        document = self.finmind_document([1.0] * 5 + [1.25] + [1.0] * 4)
        section = document["quarterly"]
        section["fieldSrc"] = [None] * 10
        section["values"]["revenue"][5] = 210
        section["fieldSrc"][5] = {"epsBasic": "mops", "revenue": "mops"}
        document["sourceCorrections"] = [
            {"period": "quarterly", "end": "2025-06-30", "field": "epsBasic", "reason": ftw.gaps.WRONG_QUARTER},
            {"period": "quarterly", "end": "2025-06-30", "field": "revenue", "reason": ftw.gaps.CUMULATIVE_QUARTER}]
        corrected = growth.corrected_quarters([("2330.TW", document), ("AAPL", document)])
        self.assertEqual(corrected, {"2330.TW": {"2025Q2": {"epsBasic": 1.25, "revenue": 210}}})
        store = {**fmo.empty_store(), "data": {"2330": {
            ftw.tw.season_key(year, quarter): [105, 1.0, 100, 0]
            for year, quarter in zip(section["fy"], section["fq"], strict=True)}}}
        modes = dict.fromkeys(fmo.FIELDS, "quarter")
        with mock.patch.object(fmo, "detect_modes", return_value=(modes, {})), \
                mock.patch.object(fmo, "describe_modes", return_value=[]), \
                mock.patch.object(fmo, "verdict_exclusions", return_value=({}, [])):
            def block(corrected):
                rows, _ = fmo.growth_candidates(fmo.dump_store(store), {"2330": "2330.TW"}, date(2026, 10, 15),
                                                log=lambda *_: None, corrected=corrected)
                return rows["2330.TW"][1]

            self.assertEqual((block(None)["eps"][0], block(None)["rev"][0]), (0.0, 0.0))
            self.assertEqual((block(corrected)["eps"][0], block(corrected)["rev"][0]), (-20.0, -50.0))
            modes["rev"] = modes["eps"] = "ytd"                                  # a single quarter fits no YTD cell
            self.assertEqual(block(corrected)["rev"], block(None)["rev"])


if __name__ == "__main__":
    unittest.main()

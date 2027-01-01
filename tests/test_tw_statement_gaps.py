"""Gap record and MOPS balance sheet / cash flow fills of the Taiwan statement files (synthetic pages, no network)."""
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "atlas" / "scripts"))

import build_financials_tw_finmind as ftw  # noqa: E402
import build_fundamentals_tw as tw  # noqa: E402
import tw_statement_gaps as gaps  # noqa: E402

TODAY = date(2027, 1, 6)                     # 2026Q3 is final (2026-12-31)
NOW = datetime(2027, 1, 6, 19, tzinfo=timezone.utc)
SEASONS = ["2025Q4", "2026Q1", "2026Q2", "2026Q3"]
CODES = [str(code) for code in range(1101, 1131)]
BS_HEADER = ["公司代號", "公司名稱", "流動資產", "非流動資產", "資產總計", "負債總計", "歸屬於母公司業主之權益合計",
             "非控制權益", "權益總計", "每股參考淨值"]
BANK_HEADER = ["公司代號", "公司名稱", "現金及約當現金", "資產總額", "負債總額", "歸屬於母公司業主之權益", "非控制權益", "權益總額"]
CF_HEADER = ["公司代號", "公司名稱", "營業活動之淨現金流入（流出）", "投資活動之淨現金流入（流出）", "期末現金及約當現金餘額"]


def html(*tables):
    body = "".join("<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in table)
                   + "</table>" for table in tables)
    return f"<html><body>{body}</body></html>"


def bs_row(code, assets, equity, minority=10):
    return [code, "甲", 1, 1, f"{assets:,}", f"{assets - equity - minority:,}", f"{equity:,}", minority,
            f"{equity + minority:,}", "12.3"]


def parse(kind, text, minimum=0):
    return gaps.report_parser(kind, ftw.hits_of)(text, minimum)


def quarter(code, season):
    """The made-up truth of one company and quarter in NT$ thousand: (assets, equity, single operating cash flow)."""
    rng = random.Random(f"{code}{season}")
    return rng.randrange(10**6, 10**7), rng.randrange(10**5, 9 * 10**5), rng.randrange(-10**5, 10**5)


def year_to_date(code, season):
    year, last = tw.parse_season(season)
    return sum(quarter(code, tw.season_key(year, q))[2] for q in range(1, last + 1))


def page(kind, season, codes=CODES):
    rows = [bs_row(code, *quarter(code, season)[:2]) if kind == "bs" else [code, "甲", year_to_date(code, season), 5, 6]
            for code in codes]
    return html([BS_HEADER if kind == "bs" else CF_HEADER, *rows])


ALL_SEASONS = [f"2025Q{q}" for q in (1, 2, 3, 4)] + SEASONS[1:]


def document(code, nulls=(), seasons=ALL_SEASONS):
    values = {field: [] for field in gaps.FIELDS}
    for season in seasons:
        assets, equity, cash_flow = quarter(code, season)
        row = {"revenue": 100, "pretaxIncome": 12, "netIncome": 10, "epsBasic": 1.0, "totalAssets": assets * 1000,
               "equity": equity * 1000, "cash": 7, "operatingCashFlow": cash_flow * 1000}
        for field in gaps.FIELDS:
            values[field].append(None if (season, field) in nulls else row[field])
    years = [tw.parse_season(season) for season in seasons]
    annual = {field: [column[seasons.index("2025Q4")]] for field, column in values.items()} if "2025Q4" in seasons else {}
    return {"version": 1, "symbol": f"{code}.TW", "market": "TW", "currency": "TWD", "fyEndMonth": 12,
            "annual": {"end": ["2025-12-31"] if annual else [], "fy": [2025] if annual else [],
                       "src": ["finmind"] if annual else [], "values": annual},
            "quarterly": {"end": [tw.quarter_end(*year).isoformat() for year in years], "fy": [y for y, _ in years],
                          "fq": [q for _, q in years], "src": ["finmind"] * len(seasons), "values": values},
            "split": {"adjusted": False, "events": []}, "quality": {"level": "good", "issues": []}}


def official(rows=None, seasons=None, final=True, at="2026-12-20"):
    """tw.json with every company in every season unless `rows` says otherwise."""
    seasons = seasons or ALL_SEASONS
    store = {"data": {code: {season: [100, 1.0, 10, 0] for season in seasons} for code in CODES},
             "fetch": {season: {market: {"src": "mops", "at": at, "n": 30, "final": final} for market in gaps.MARKETS}
                       for season in seasons}}
    for code, filed in (rows or {}).items():
        store["data"][code] = {season: [100, 1.0, 10, 0] for season in filed}
    return tw.dump_store(store, seasons)


def state_of(checked="2027-01-05", last="2026Q3"):
    state = ftw.empty_state()
    state["fetch"] = {code: [checked, last, "ok"] for code in CODES}
    state["gapsSince"] = "2027-01-01"
    return state


class ReportParserTest(unittest.TestCase):
    def test_columns_are_matched_by_name_in_every_format(self):
        entries = parse("bs", html([BS_HEADER, bs_row("1101", 5000, 3000)],
                                   [BANK_HEADER, ["2801", "銀", "70", "9,000", "8,000", "990", "10", "1,000"]]))
        self.assertEqual(entries, {"1101": [5000, 3000, None], "2801": [9000, 990, 70]})
        self.assertEqual(parse("cf", html([CF_HEADER, ["1101", "甲", "(1,234)", 5, 6]])), {"1101": [-1234]})

    def test_total_equity_is_the_parents_only_without_minority_interests(self):
        def equity(minority, total):
            return parse("bs", html([BS_HEADER, ["1101", "甲", 1, 1, 5000, 5000 - total, "--", minority, total, 1]]))["1101"][1]

        self.assertEqual(equity("--", 3000), 3000)
        self.assertIsNone(equity("10", 3000))

    def test_rows_that_do_not_add_up_are_unreadable(self):
        wrong = bs_row("1101", 5000, 3000)
        wrong[4] = "50,000"
        entries = parse("bs", html([BS_HEADER, wrong, bs_row("1102", 5000, 3000)[:-1], bs_row("1103", 5000, 3000),
                                    bs_row("1103", 6000, 3000)]))
        self.assertEqual(entries, {"1101": [], "1102": [], "1103": []})

    def test_an_unexpected_layout_is_refused(self):
        without = [cell for cell in BS_HEADER if cell != "歸屬於母公司業主之權益合計"]
        twice = [*BS_HEADER[:-1], "資產總額"]
        for header in (without, twice):
            with self.subTest(header), self.assertRaises(tw.MopsFormatError):
                parse("bs", html([header, ["1101"] + ["1"] * (len(header) - 1)]))
        with self.assertRaises(tw.MopsFormatError):
            parse("cf", page("bs", "2026Q3"))
        with self.assertRaises(tw.MopsBlocked):
            parse("cf", "<html>FOR SECURITY REASONS</html>")
        # A table that is not understood does not spoil the others, and its companies are not "absent".
        self.assertEqual(parse("bs", html([without, ["2801"] + ["1"] * 8], [BS_HEADER, bs_row("1101", 5000, 3000)])),
                         {"2801": [], "1101": [5000, 3000, None]})

    def test_filing_roster_never_reads_amounts_or_treats_a_bad_response_as_absence(self):
        table = [["公司代號", "基本每股盈餘", "營業收入"], ["1101", "--", "--"]]
        self.assertEqual(gaps.filing_roster(html(table), 1), {"1101": [1]})
        self.assertEqual(gaps.filing_roster("<html>查無資料</html>", 0), {})
        for text, minimum, error in ((html(table), 2, tw.MopsTransportError),
                                     (page("bs", "2025Q3"), 0, tw.MopsFormatError),
                                     (html([table[0]]), 0, tw.MopsFormatError),
                                     (html(table)[:-7], 0, tw.MopsTransportError),
                                     ("<html>FOR SECURITY REASONS</html>", 0, tw.MopsBlocked)):
            with self.subTest(error=error, minimum=minimum), self.assertRaises(error):
                gaps.filing_roster(text, minimum)


class OfficialValuesTest(unittest.TestCase):
    def pages(self, kind, *seasons, codes=CODES, market="sii", **values):
        return {f"{kind}:{season}:{market}": {"at": "2027-01-05", "final": True, "status": "ok", "values": {
            "1101": values.get(season, [*quarter("1101", season)[:2], None] if kind == "bs"
                               else [year_to_date("1101", season)])}} for season in seasons}

    def values(self, kind, pages, nulls, season="2026Q3"):
        stored, _ = gaps.quarters_of(document("1101", nulls))
        return gaps.official_values(pages, kind, season, "1101.TW", stored, TODAY)

    BS_NULLS = [("2026Q3", field) for field in gaps.BALANCE]
    CF_NULLS = [("2026Q3", "operatingCashFlow")]

    def test_balance_sheet_needs_the_neighbouring_report_to_agree(self):
        assets, equity, _ = quarter("1101", "2026Q3")
        values, held, _ = self.values("bs", self.pages("bs", "2026Q3", "2026Q2"), self.BS_NULLS)
        self.assertEqual((values, held), ({"totalAssets": assets * 1000, "equity": equity * 1000}, {"cash": "no-line"}))
        neighbour = [quarter("1101", "2026Q2")[0] * 2, quarter("1101", "2026Q2")[1], None]
        values, held, _ = self.values("bs", self.pages("bs", "2026Q3", "2026Q2", **{"2026Q2": neighbour}), self.BS_NULLS)
        self.assertEqual((values, held["totalAssets"]), ({}, "neighbour-disagrees"))

    def test_a_field_the_neighbour_does_not_confirm_stays_empty(self):
        values, held, _ = self.values("bs", self.pages("bs", "2026Q3", "2026Q2", **{
            "2026Q2": [quarter("1101", "2026Q2")[0], None, None]}), self.BS_NULLS)
        self.assertEqual((set(values), held["equity"]), ({"totalAssets"}, "no-neighbour"))

    def test_a_stored_cell_of_the_same_quarter_must_agree(self):
        nulls = [("2026Q3", "equity")]
        pages = self.pages("bs", "2026Q3", "2026Q2", **{"2026Q3": [1, 1, None]})
        self.assertEqual(self.values("bs", pages, nulls)[:2], ({}, {"equity": "neighbour-disagrees"}))

    def test_cash_flow_is_the_year_to_date_difference(self):
        values, _, _ = self.values("cf", self.pages("cf", "2026Q3", "2026Q2"), self.CF_NULLS)
        self.assertEqual(values, {"operatingCashFlow": quarter("1101", "2026Q3")[2] * 1000})
        # First quarter: the figure itself, checked against the full year before.
        values, _, _ = self.values("cf", self.pages("cf", "2026Q1", "2025Q4"), [("2026Q1", "operatingCashFlow")], "2026Q1")
        self.assertEqual(values, {"operatingCashFlow": quarter("1101", "2026Q1")[2] * 1000})

    def test_cash_flow_without_the_earlier_quarters_is_held(self):
        pages = self.pages("cf", "2026Q3", "2026Q2")
        self.assertEqual(self.values("cf", pages, [*self.CF_NULLS, ("2026Q1", "operatingCashFlow")])[:2],
                         ({}, {"operatingCashFlow": "no-neighbour"}))
        wrong = self.pages("cf", "2026Q3", "2026Q2", **{"2026Q2": [10**9]})
        self.assertEqual(self.values("cf", wrong, self.CF_NULLS)[1], {"operatingCashFlow": "neighbour-disagrees"})

    def test_the_other_markets_are_read_before_a_company_is_absent(self):
        pages, order = {}, []
        for _ in range(3):
            _, _, needed = self.values("bs", pages, self.BS_NULLS)
            order += needed
            pages |= self.pages("bs", "2026Q3", market=needed[0].split(":")[2], **{"2026Q3": None})
        self.assertEqual(order, ["bs:2026Q3:sii", "bs:2026Q3:otc", "bs:2026Q3:rotc"])
        self.assertEqual(self.values("bs", pages, self.BS_NULLS)[1:], (dict.fromkeys(gaps.BALANCE, "no-line"), []))
        for stored in pages.values():
            stored["at"] = "2026-10-01"                                          # the slow recheck of a settled gap
        self.assertEqual(self.values("bs", pages, self.BS_NULLS)[2], ["bs:2026Q3:sii"])


class MopsHttp:
    """MOPS stand-in: {(report, "115:03", market): text | Exception}; records the requests."""

    def __init__(self, answers):
        self.answers, self.requests = answers, []

    def post(self, url, data, headers, timeout):
        report = url.rsplit("ajax_", 1)[1]
        self.requests.append((report, f"{int(data['year']) + 1911}Q{int(data['season'])}", data["TYPEK"]))
        assert report in headers["Referer"]
        answer = self.answers.get(self.requests[-1], html([["公司代號"]]))
        if isinstance(answer, Exception):
            raise answer
        return 200, answer.encode(), "text/html; charset=utf-8"


class HealTest(unittest.TestCase):
    """repair_gaps on a small report directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.report = Path(tmp.name)
        (self.report / "fundamentals").mkdir()
        (self.report / "financials").mkdir()
        self.nulls, self.state, self.rows = {}, state_of(), None
        self.listing = {code: f"{code}.TW" for code in CODES}
        self.answers = {(report, season, "sii"): page(kind, season)
                        for kind, (report, _) in gaps.REPORTS.items() for season in SEASONS}
        self.clock = 0.0

    def go(self, enabled=True, budget=600.0, write=True, today=NOW):
        ftw.write_atomic(str(self.report / "fundamentals" / "tw.json"), self.rows or official())
        for code in CODES:
            path = self.report / "financials" / f"{code}.TW.json"
            if not path.exists():
                ftw.write_atomic(str(path), document(code, self.nulls.get(code, ())))
        http, logs = MopsHttp(self.answers), []

        def sleep(seconds):
            self.clock += seconds

        args = ftw.parse_args(["--report-dir", str(self.report), *(["--mops-statements"] if enabled else [])])
        ftw.repair_gaps(args, self.state, self.listing, str(self.report / "financials"), str(self.report), set(), today,
                        logs.append, write=write, mops_http=http, deadline=self.clock + budget, sleep=sleep,
                        clock=lambda: self.clock)
        return http.requests, logs

    def stored(self, code):
        return json.loads((self.report / "financials" / f"{code}.TW.json").read_text(encoding="utf-8"))

    def test_only_the_seasons_with_a_gap_are_requested_and_filled_with_provenance(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets"), ("2026Q3", "equity")], "1102": [("2026Q3", "operatingCashFlow")]}
        requests, _ = self.go()
        self.assertEqual(sorted(requests), [("t163sb05", "2026Q2", "sii"), ("t163sb05", "2026Q3", "sii"),
                                            ("t163sb20", "2026Q2", "sii"), ("t163sb20", "2026Q3", "sii")])
        section = self.stored("1101")["quarterly"]
        self.assertEqual(section["values"]["totalAssets"][-1], quarter("1101", "2026Q3")[0] * 1000)
        self.assertEqual(section["fieldSrc"][-1], {"totalAssets": "mops", "equity": "mops"})
        self.assertEqual([(row["field"], row["old"], row["report"]) for row in self.stored("1101")["sourceCorrections"]],
                         [("totalAssets", None, "t163sb05"), ("equity", None, "t163sb05")])
        self.assertEqual(self.stored("1102")["quarterly"]["values"]["operatingCashFlow"][-1],
                         quarter("1102", "2026Q3")[2] * 1000)
        self.assertEqual(self.state["gaps"], {})
        self.assertEqual(self.go()[0], [])

    def test_no_gap_and_no_flag_mean_no_request(self):
        self.assertEqual(self.go()[0], [])
        self.nulls = {"1101": [("2026Q3", "totalAssets")]}
        (self.report / "financials" / "1101.TW.json").unlink()
        self.assertEqual(self.go(enabled=False)[0], [])
        self.assertEqual(self.state["gaps"], {"1101": [["2026Q3", "totalAssets", "pending", "mops-unread"]]})
        before = self.stored("1101")
        self.assertEqual(self.go(write=False)[0], [])
        self.assertEqual(self.stored("1101"), before)

    def test_the_year_is_filled_with_its_fourth_quarter(self):
        self.nulls = {"1101": [("2025Q4", "totalAssets"), ("2025Q4", "operatingCashFlow")]}
        self.answers |= {(report, "2025Q3", "sii"): page(kind, "2025Q3") for kind, (report, _) in gaps.REPORTS.items()}
        self.go()
        annual = self.stored("1101")["annual"]["values"]
        self.assertEqual(annual["totalAssets"], [quarter("1101", "2025Q4")[0] * 1000])
        self.assertEqual(annual["operatingCashFlow"], [year_to_date("1101", "2025Q4") * 1000])

    def test_a_page_that_contradicts_the_other_companies_is_not_used(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets")]}
        self.answers["t163sb05", "2026Q3", "sii"] = page("bs", "2026Q2")        # MOPS answered another season
        self.go()
        self.assertIsNone(self.stored("1101")["quarterly"]["values"]["totalAssets"][-1])
        self.assertEqual(self.state["mopsPages"]["bs:2026Q3:sii"]["status"], "mops-page-disagrees")
        self.assertEqual(self.state["gaps"]["1101"], [["2026Q3", "totalAssets", "person", "mops-page-disagrees"]])
        self.assertEqual(self.go()[0], [])                                       # not every day

    def test_too_few_comparable_companies_prove_nothing(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets")]}
        self.answers["t163sb05", "2026Q3", "sii"] = page("bs", "2026Q3", codes=["1101", "1102"])
        store = official()
        store["fetch"]["2026Q3"]["sii"]["n"] = 2
        self.rows = store
        self.go()
        self.assertIsNone(self.stored("1101")["quarterly"]["values"]["totalAssets"][-1])

    def test_an_unreadable_page_needs_a_person_and_the_run_goes_on(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets")], "1102": [("2026Q3", "operatingCashFlow")]}
        self.answers["t163sb05", "2026Q3", "sii"] = page("cf", "2026Q3")
        self.go()
        self.assertEqual(self.state["gaps"]["1101"][0][2:], ["person", "mops-layout"])
        self.assertNotIn("1102", self.state["gaps"])

    def test_a_refusal_is_retried_once_then_ends_the_part(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets")]}
        self.answers["t163sb05", "2026Q3", "sii"] = "<html>FOR SECURITY REASONS</html>"
        requests, logs = self.go()
        self.assertEqual(requests, [("t163sb05", "2026Q3", "sii")] * 2)
        self.assertGreaterEqual(self.clock, tw.BLOCK_WAIT)
        self.assertTrue(any("part stopped" in line for line in logs))
        self.assertEqual(self.state["mopsPages"], {})
        self.assertEqual(self.state["gaps"]["1101"][0][2:], ["pending", "mops-unread"])

    def test_requests_are_bounded_and_resume(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets"), ("2026Q3", "operatingCashFlow")]}
        saved, gaps.MAX_PAGES = gaps.MAX_PAGES, 2
        self.addCleanup(setattr, gaps, "MAX_PAGES", saved)
        first, second = self.go()[0], self.go()[0]
        self.assertEqual((len(first), len(second), len({*first, *second})), (2, 2, 4))
        self.assertEqual(self.state["gaps"], {})
        self.nulls = {"1103": [("2026Q3", "totalAssets")]}
        (self.report / "financials" / "1103.TW.json").unlink()
        self.assertEqual(self.go(budget=0)[0], [])

    def test_q4_missing_q3_filing_gets_real_pages_within_same_budget_and_resumes(self):
        # The annual filing is known. The historical Q3 income backfill was read in all markets, but
        # compacting it discarded the issuer roster. That receipt alone does NOT prove this issuer was absent.
        def income(codes):
            return html([["公司代號", "營業收入", "基本每股盈餘"], *[[code, "--", "--"] for code in codes]])
        without_q3 = [q for q in ALL_SEASONS if q != "2025Q3"]
        self.rows = official(seasons=without_q3)
        ftw.write_atomic(str(self.report / "fundamentals/tw-mops-backfill.json"),
                         {"pages": {f"2025Q3:{m}": None for m in gaps.MARKETS}})
        for code in ("1101", "1102"):
            stored = document(code, [("2025Q4", "revenue"), ("2025Q4", "operatingCashFlow")], without_q3)
            stored["annual"]["values"]["revenue"] = [100_000]  # annual filing is already present
            ftw.write_atomic(str(self.report / f"financials/{code}.TW.json"), stored)
        # Only 1102 reported on another market. No amounts are taken from this roster.
        self.answers.update({("t163sb04", "2025Q3", m): income(CODES[2:] + (["1102"] if m == "otc" else []))
                             for m in gaps.MARKETS})
        initial = self.stored("1101")
        requests, logs = self.go(write=False)
        self.assertEqual(requests, [])
        self.assertIn('MOPS report pages needed: ["filing:2025Q3:sii"]', logs[-1])
        self.assertIn(["2025Q4", "revenue,operatingCashFlow", "pending", "mops-unread"], self.state["gaps"]["1101"])
        with mock.patch.object(gaps, "MAX_PAGES", 1):
            self.assertEqual(self.go()[0], [("t163sb04", "2025Q3", "sii")])
            self.assertIn(["2025Q4", "revenue,operatingCashFlow", "pending", "mops-unread"], self.state["gaps"]["1101"])
            self.assertEqual(self.go()[0], [("t163sb04", "2025Q3", "otc")])
            self.assertIn(["2025Q4", "revenue,operatingCashFlow", "person", "earlier-quarter-missing"],
                          self.state["gaps"]["1102"])
            requests, logs = self.go()
            self.assertEqual(requests, [("t163sb04", "2025Q3", "rotc")])
        self.assertIn(["2025Q4", "revenue,operatingCashFlow", "none", "half-year"], self.state["gaps"]["1101"])
        self.assertIn(["2025Q3", "*", "none", "not-filed"], self.state["gaps"]["1101"])
        self.assertIn(["2025Q3", "*", "person", "filed-not-in-finmind"], self.state["gaps"]["1102"])
        self.assertIn("MOPS report pages needed: []", logs[-1])
        self.assertNotIn("mops-unread", str(self.state["gaps"]))
        self.assertEqual(self.stored("1101"), initial)
        self.assertEqual(self.go()[0], [])

    def test_a_corrected_cell_is_left_alone(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets")]}
        self.go(enabled=False)
        stored = self.stored("1101")
        stored["sourceCorrections"] = [{"period": "quarterly", "end": "2026-09-30", "field": "totalAssets"}]
        ftw.write_atomic(str(self.report / "financials" / "1101.TW.json"), stored)
        self.go()
        self.assertEqual(self.state["gaps"]["1101"], [["2026Q3", "totalAssets", "person", "corrected-cell"]])

    def test_a_later_finmind_answer_keeps_the_filled_cells(self):
        self.nulls = {"1101": [("2026Q3", "totalAssets"), ("2026Q3", "equity")]}
        self.go()
        filled = self.stored("1101")["quarterly"]["values"]["totalAssets"][-1]
        answer = [ftw.fin.period("2026-09-30", {"totalAssets": 1, "netIncome": 10}, "finmind")]
        ftw.write_stock(str(self.report / "financials"), "1101.TW", [], answer, set(), NOW, TODAY)
        self.assertEqual(self.stored("1101")["quarterly"]["values"]["totalAssets"][-1], filled)

    def test_null_annual_income_comes_from_the_final_full_year_report(self):
        for code, eps in (("1101", 1.0), ("1102", 2.0)):
            stored = document(code)
            stored["annual"]["values"].update(netIncome=[None], epsBasic=[eps])
            ftw.write_atomic(str(self.report / "financials" / f"{code}.TW.json"), stored)
        self.go(enabled=False)
        self.assertEqual(self.stored("1101")["annual"]["values"]["netIncome"], [10000])
        self.assertEqual(self.stored("1101")["annual"]["fieldSrc"], [{"netIncome": "mops"}])
        self.assertEqual(self.stored("1102")["annual"]["values"]["netIncome"], [None])       # another report's EPS


class ReplaceDisagreementsTest(unittest.TestCase):
    """A FinMind quarter MOPS proves wrong (8071 2024Q2 / 6776 2026Q2 pattern)."""
    MOPS = (100, 200, 300, 400)                     # single quarters, NT$ thousand

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = tmp.name

    def stored(self, quarters, year=2025, total=None, field="netIncome", **section):
        result = document("1101", seasons=[f"{year}Q{q}" for q in range(1, len(quarters) + 1)])
        result["quarterly"]["values"][field] = [value * 1000 for value in quarters]
        result["quarterly"].update(section)
        result["annual"] = {"end": [f"{year}-12-31"], "fy": [year], "src": ["finmind"],
                            "values": {field: [(total or sum(quarters)) * 1000]}}
        return result

    def replace(self, stored, season, field="netIncome", rows=None, checked="2027-01-05", at="2027-01-01", final=True,
                today=TODAY, financial=(), monthly=None):
        year, _ = tw.parse_season(season)
        store = official(seasons=[f"{year}Q{q}" for q in (1, 2, 3, 4)], at=at, final=final)
        store["data"]["1101"] = [[sum(self.MOPS[:q]), 1.0, sum(self.MOPS[:q]), 0] for q in (1, 2, 3, 4)]
        for q, entry in (rows or {}).items():
            store["data"]["1101"][q - 1] = entry
        evidence = gaps.Evidence(store, None, state_of(checked=checked), today)
        changed, waiting = gaps.replace_disagreements({"1101": ("1101.TW", stored)}, evidence, set(financial),
                                                      {("1101", season, field)}, NOW, lambda *_: None, monthly)
        return bool(changed), waiting.get(("1101", season, field))

    def test_the_following_quarter_proves_it_without_another_answer(self):
        stored = self.stored([100, 150, 300, 400])
        self.assertEqual(self.replace(stored, "2025Q2", checked="2025-08-01"), (True, None))
        self.assertEqual(stored["quarterly"]["values"]["netIncome"], [100000, 200000, 300000, 400000])
        self.assertEqual(stored["quarterly"]["fieldSrc"][1], {"netIncome": "mops"})
        self.assertEqual((stored["annual"]["values"]["netIncome"], stored["annual"]["fieldSrc"]),
                         ([1000000], [{"netIncome": "mops"}]))
        self.assertEqual([(row["period"], row["old"], row["new"], row["source"], row["reason"])
                          for row in stored["sourceCorrections"]],
                         [("quarterly", 150000, 200000, "MOPS", gaps.WRONG_QUARTER),
                          ("annual", 950000, 1000000, "MOPS", gaps.WRONG_QUARTER)])

    def test_a_year_that_is_not_the_sum_of_its_quarters_stays(self):
        stored = self.stored([100, 150, 300, 400], total=999)
        self.assertTrue(self.replace(stored, "2025Q2")[0])
        self.assertEqual(stored["annual"]["values"]["netIncome"], [999000])

    def test_without_a_following_quarter_finmind_has_to_repeat_it_after_the_final_page(self):
        def last(**kwargs):
            return self.replace(self.stored([100, 200, 300, 350]), "2025Q4", **kwargs)

        self.assertEqual(last(), (True, None))
        self.assertEqual(last(checked="2027-01-01"), (False, "refetch"))                # not after the page
        self.assertEqual(last(final=False), (False, "income-refresh"))  # t163sb04 producer, not BS / CF queue
        self.assertEqual(last(today=date(2026, 3, 1)), (False, "filing-open"))

    def test_incomplete_proof_replaces_nothing(self):
        openapi = [300, 1.0, 300, tw.FLAG_OPENAPI]
        kind = [300, 1.0, 300, tw.flags_of(1, False)]
        cases = (("an earlier quarter differs", [102, 150, 300, 400], {}, "netIncome", ()),
                 ("provisional figure", [100, 150, 300, 400], {2: openapi}, "netIncome", ()),
                 ("another revenue kind", [100, 150, 300, 400], {2: kind}, "revenue", ()),
                 ("financial format revenue", [100, 150, 300, 400], {}, "revenue", ("1101.TW",)))
        for name, quarters, rows, field, financial in cases:
            with self.subTest(name):
                stored = self.stored(quarters, field=field)
                before = json.dumps(stored)
                self.assertEqual(self.replace(stored, "2025Q2", field, rows, financial=financial), (False, None))
                self.assertEqual(json.dumps(stored), before)
        for section in ({"src": ["yahoo"] * 4}, {"fieldSrc": [None, {"netIncome": "mops"}, None, None]}):
            self.assertFalse(self.replace(self.stored([100, 150, 300, 400], **section), "2025Q2")[0])
        corrected = self.stored([100, 150, 300, 400])
        corrected["sourceCorrections"] = [{"period": "quarterly", "end": "2025-06-30", "field": "netIncome", "source": "issuer"}]
        self.assertFalse(self.replace(corrected, "2025Q2")[0])

    @staticmethod
    def monthly(*amounts):
        """Monthly revenue of 2025 from April on, NT$ thousand; None = not reported."""
        return {"items": {"1101.TW": {"rows": [
            {"month": f"2025-{month:02d}", "reported": amount is not None, "revenue": amount and amount * 1000}
            for month, amount in enumerate(amounts, 4)]}}}

    def test_revenue_follows_mops_only_with_the_monthly_revenue_behind_it(self):
        # MOPS says 200 for the quarter, the file 150 (6776 2026Q2: the half-year report restated the first quarter).
        cases = (("monthly agrees with MOPS", self.monthly(60, 70, 71), (True, None)),
                 ("monthly agrees with the file", self.monthly(50, 50, 50), (False, "monthly-confirms")),
                 ("monthly agrees with neither", self.monthly(100, 100, 100), (False, None)),
                 ("a month is missing", self.monthly(60, None, 71), (False, None)),
                 ("no monthly revenue", None, (False, None)))
        for name, monthly, expected in cases:
            with self.subTest(name):
                stored = self.stored([100, 150, 300, 400], field="revenue")
                self.assertEqual(self.replace(stored, "2025Q2", "revenue", monthly=monthly), expected)
                self.assertEqual(stored["quarterly"]["values"]["revenue"][1], 200000 if expected[0] else 150000)

    def test_a_revenue_replacement_the_monthly_revenue_disproves_is_undone(self):
        original = self.stored([100, 150, 300, 400], field="revenue")
        stored = json.loads(json.dumps(original))
        for period, end, value in (("quarterly", "2025-06-30", 200000), ("annual", "2025-12-31", 1000000)):
            gaps.replace(stored, period, end, "revenue", value, NOW)

        def restore(monthly):
            return gaps.restore_revenue({"1101": ("1101.TW", stored)}, monthly, NOW, lambda *_: None)

        replaced = json.dumps(stored)
        for monthly in (None, self.monthly(60, 70, 71), self.monthly(100, 100, 100), self.monthly(50, None, 50)):
            self.assertEqual(restore(monthly), set())
            self.assertEqual(json.dumps(stored), replaced)
        self.assertEqual(restore(self.monthly(50, 50, 50)), {"1101"})
        self.assertEqual({key: stored[key]["values"] for key in ("quarterly", "annual")},
                         {key: original[key]["values"] for key in ("quarterly", "annual")})
        self.assertEqual((stored["quarterly"]["fieldSrc"], stored["annual"]["fieldSrc"]), ([None] * 4, [None]))
        self.assertNotIn("sourceCorrections", stored)
        self.assertEqual(restore(self.monthly(50, 50, 50)), set())

    def test_the_wrong_answer_or_yahoo_cannot_bring_it_back(self):
        stored = self.stored([100, 200, 250], year=2026)
        stored["annual"] = {"end": [], "fy": [], "values": {}}
        self.assertTrue(self.replace(stored, "2026Q3")[0])
        path = Path(self.out, "1101.TW.json")
        ftw.write_atomic(str(path), stored)
        raw = {f"2026Q{q}": {"rev": 1000 * q, "eps": 1.0, "ni": ni * 1000, "kind": 0}
               for q, ni in ((1, 100), (2, 200), (3, 250), (4, 400))}
        annual, quarterly, flags = ftw.answer_periods({"pl": raw, "bs": {}, "cf": {}}, {"pl": "quarter", "cf": "ytd"},
                                                      None, {}, stored)
        ftw.write_stock(self.out, "1101.TW", annual, quarterly, flags, NOW, TODAY)
        after = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(after["quarterly"]["values"]["netIncome"], [100000, 200000, 300000, 400000])
        self.assertEqual(after["annual"]["values"]["netIncome"], [1000000])      # the new year uses the real quarter
        self.assertEqual(after["quarterly"]["fieldSrc"][2]["netIncome"], "mops")
        yahoo = [ftw.fin.period("2026-09-30", {"netIncome": 250000})]
        merged, _ = ftw.fin.merge_section(ftw.fin.read_section(after["quarterly"])[0], yahoo, "quarterly", TODAY.isoformat())
        self.assertEqual(merged[2]["values"]["netIncome"], 300000)

    def eps(self, eps, ytd_eps):
        """Net income corrected first, then the EPS → (epsBasic column, held, document)."""
        stored = self.stored([100, 150, 300, 400])
        stored["quarterly"]["values"]["epsBasic"] = list(eps)
        rows = {q: [sum(self.MOPS[:q]), value, sum(self.MOPS[:q]), 0] for q, value in enumerate(ytd_eps, 1)}
        self.assertTrue(self.replace(stored, "2025Q2", rows=rows)[0])
        store = official(seasons=[f"2025Q{q}" for q in (1, 2, 3, 4)])
        store["data"]["1101"] = list(rows.values())
        evidence = gaps.Evidence(store, None, state_of(), TODAY)
        documents = {"1101": ("1101.TW", stored)}

        def run():
            return gaps.correct_eps(documents, evidence, ftw.mops_quarter_eps, ftw.MOPS_EPS_TOLERANCE, NOW, lambda *_: None)

        changed, held = run()
        self.assertEqual(bool(changed), stored["quarterly"]["values"]["epsBasic"] != list(eps))
        self.assertEqual(run(), (set(), held))                                    # settled, or reported again
        return stored["quarterly"]["values"]["epsBasic"], held, stored

    def test_the_eps_follows_a_corrected_net_income(self):
        column, held, stored = self.eps([1.0, 1.5, 3.0, 4.0], [1.0, 3.0, 6.0, 10.0])
        self.assertEqual((column, held), ([1.0, 2.0, 3.0, 4.0], {}))
        self.assertEqual(stored["quarterly"]["fieldSrc"][1], {"netIncome": "mops", "epsBasic": "mops"})
        self.assertEqual({key: stored["sourceCorrections"][-1][key] for key in ("period", "field", "old", "new", "reason")},
                         {"period": "quarterly", "field": "epsBasic", "old": 1.5, "new": 2.0, "reason": gaps.WRONG_QUARTER})
        self.assertNotIn("epsBasic", stored["annual"]["values"])
        # FinMind's next answer does not bring it back
        raw = {f"2025Q{q}": {"rev": 1000, "eps": eps, "ni": ni * 1000, "kind": 0}
               for q, eps, ni in ((1, 1.0, 100), (2, 1.5, 150), (3, 3.0, 300), (4, 4.0, 400))}
        annual, quarterly, flags = ftw.answer_periods({"pl": raw, "bs": {}, "cf": {}}, {"pl": "quarter", "cf": "ytd"},
                                                      None, {}, stored)
        path = Path(self.out, "1101.TW.json")
        ftw.write_atomic(str(path), stored)
        ftw.write_stock(self.out, "1101.TW", annual, quarterly, flags, NOW, TODAY)
        values = json.loads(path.read_text(encoding="utf-8"))["quarterly"]["values"]
        self.assertEqual((values["epsBasic"], values["netIncome"]), ([1, 2, 3, 4], [100000, 200000, 300000, 400000]))

    def test_an_eps_one_share_count_does_not_explain_stays_and_is_reported(self):
        cell = ("1101", "2025Q2", "epsBasic")
        column, held, stored = self.eps([1.0, 1.5, 3.0, 4.0], [1.0, 2.5, 6.0, 10.0])
        self.assertEqual((column, held), ([1.0, 1.5, 3.0, 4.0], {}))              # already the MOPS difference
        column, held, stored = self.eps([1.0, 0.9, 3.0, 4.0], [1.0, 2.5, 6.0, 10.0])
        self.assertEqual((column, held), ([1.0, 0.9, 3.0, 4.0], {cell: "share-count"}))
        evidence = gaps.Evidence(official(), None, state_of(), TODAY)
        rows = gaps.classify({"1101": ("1101.TW", stored)}, evidence, held, set(held))["1101"]
        self.assertIn(["2025Q2", "epsBasic", "person", "share-count"], rows)
        with mock.patch.object(tw.growth, "split_events", return_value=[(date(2025, 5, 2), 2.0)]):
            self.assertEqual(self.eps([1.0, 1.5, 3.0, 4.0], [1.0, 3.0, 6.0, 10.0])[1], {cell: "split-in-year"})

    def test_a_case_waiting_for_evidence_is_pending_not_for_a_person(self):
        stored = document("1101")
        evidence = gaps.Evidence(official(), None, state_of(), TODAY)
        cell = ("1101", "2026Q3", "netIncome")
        rows = gaps.classify({"1101": ("1101.TW", stored)}, evidence, {cell: "refetch"}, {cell})
        self.assertEqual(rows, {"1101": [["2026Q3", "netIncome", "pending", "refetch"]]})


class FourthQuarterEpsTest(unittest.TestCase):
    """FinMind Q4 EPS that still contain earlier quarters; published figures of the named companies."""
    ENDS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]

    def correct(self, eps, income, annual, source="finmind"):
        document = {"annual": {"end": ["2025-12-31"], "values": {"epsBasic": [annual]}},
                    "quarterly": {"end": self.ENDS, "src": ["finmind"] * 4, "fieldSrc": [None, None, None, {"epsBasic": source}],
                                  "values": {"epsBasic": list(eps), "netIncome": [n and n * 1000 for n in income]}}}
        changed = gaps.fourth_quarter_updates({"1": ("1.TW", document)}, NOW, lambda *_: None)
        return document["quarterly"]["values"]["epsBasic"][3] if changed else None, document

    def test_the_quarters_left_in_are_taken_out(self):
        for name, eps, income, annual, expected in (
                ("3583 2025: Q3 left in", (3.2, 2.85, 3.66, 7.77), (257326, 228855, 293908, 329723), 13.82, 4.11),
                ("2474 2024: the full year", (6.73, 5.05, 2.1, 19.4), (4575569, 3435322, 1430066, 3757975), 19.4, 5.52),
                ("6108 2024: a loss shown as a profit", (0.4, 1.36, 0.46, 0.93), (64000, 217000, 73000, -206000), 0.93, -1.29)):
            with self.subTest(name):
                value, document = self.correct(eps, income, annual)
                self.assertEqual(value, expected)
                self.assertEqual([(row["old"], row["new"], row["source"], row["reason"]) for row in document["sourceCorrections"]],
                                 [(eps[3], expected, "FinMind", gaps.LEFT_IN)])
                self.assertEqual(gaps.fourth_quarter_updates({"1": ("1.TW", document)}, NOW, lambda *_: None), set())

    def test_other_differences_stay(self):
        for name, eps, income, annual, source in (
                ("agrees", (3.2, 2.85, 3.66, 4.11), (257326, 228855, 293908, 329723), 13.82, "finmind"),
                ("stock dividend: Q4 is right on its own shares (1773)", (1.9, 1.6, 1.82, 1.8), (190000, 160000, 182000, 198000), 6.81, "finmind"),
                ("share count moved in the year (8422)", (3.62, 3.33, 3.52, -9.18), (394000, 363000, 384000, 280000), 1.29, "finmind"),
                ("no net income", (3.2, 2.85, 3.66, 7.77), (257326, None, 293908, 329723), 13.82, "finmind"),
                ("no annual EPS", (3.2, 2.85, 3.66, 7.77), (257326, 228855, 293908, 329723), None, "finmind"),
                ("a MOPS figure", (3.2, 2.85, 3.66, 7.77), (257326, 228855, 293908, 329723), 13.82, "mops")):
            with self.subTest(name):
                self.assertIsNone(self.correct(eps, income, annual, source)[0])


class ClassifyTest(unittest.TestCase):
    """What each kind of gap is called; 1101 is the company with the gap."""

    def rows(self, stored, tw_json=None, state=None, today=TODAY, held=None, doubtful=(), backfill=None):
        evidence = gaps.Evidence(tw_json or official(), backfill, state or state_of(), today)
        return gaps.classify({"1101": ("1101.TW", stored)}, evidence, held or {}, set(doubtful)).get("1101", [])

    def without(self, *seasons):
        return document("1101", seasons=[season for season in ALL_SEASONS if season not in seasons])

    def test_a_complete_file_has_no_record(self):
        self.assertEqual(self.rows(document("1101")), [])

    def test_half_year_reporters_are_settled(self):
        filed = [season for season in ALL_SEASONS if season not in ("2026Q1", "2025Q3")]
        nulls = [("2026Q2", field) for field in (*gaps.INCOME, "operatingCashFlow")]
        stored = document("1101", nulls, seasons=[s for s in ALL_SEASONS if s in filed])
        rows = self.rows(stored, official({"1101": filed}))
        self.assertEqual(rows, [["2025Q3,2026Q1", "*", "none", "not-filed"],
                                ["2026Q2", "revenue,pretaxIncome,netIncome,epsBasic,operatingCashFlow", "none", "half-year"]])

    def test_a_filed_quarter_that_is_absent_is_fetched_again_then_reported(self):
        stored = self.without("2026Q1")
        early = state_of(checked="2026-06-01")
        self.assertEqual(self.rows(stored, state=early), [["2026Q1", "*", "pending", "refetch"]])
        self.assertEqual(self.rows(stored), [["2026Q1", "*", "person", "filed-not-in-finmind"]])
        # Also when it is the newest one.
        self.assertEqual(self.rows(self.without("2026Q3"), state=state_of(checked="2026-12-01")),
                         [["2026Q3", "*", "pending", "refetch"]])

    def test_before_tw_json_the_income_backfill_has_to_have_read_the_season(self):
        recent = official(seasons=SEASONS)
        stored = self.without("2025Q3")
        self.assertEqual(self.rows(stored, recent)[0], ["2025Q3", "*", "pending", "mops-unread"])
        backfill = {"pages": {f"2025Q3:{market}": None for market in gaps.MARKETS}}
        self.assertIn(["2025Q3", "*", "none", "no-source"], self.rows(stored, recent, backfill=backfill))

    def test_no_mops_queue_for_cells_its_reader_cannot_fill(self):
        for description, currency, seasons, status in (
                ("no neighbour", "TWD", ["2026Q3"], "no-neighbour"),
                ("US-dollar figures", "USD", ALL_SEASONS, "no-source")):
            with self.subTest(description):
                stored = document("1101", [("2026Q3", "cash")], seasons)
                stored["currency"] = currency
                evidence = gaps.Evidence(official(), None, state_of(), TODAY)
                documents = {"1101": ("1101.TW", stored)}
                scan = gaps.Scan(documents, evidence, {})
                self.assertEqual(scan(), {})
                ledger = gaps.classify(documents, evidence, {}, set(), scan=scan)
                self.assertIn(status, str(ledger))
                self.assertNotIn("mops-unread", str(ledger))

    def test_null_cells_say_which_source_is_still_open(self):
        nulls = [("2026Q3", "revenue"), ("2026Q3", "pretaxIncome"), ("2026Q3", "cash")]
        stored = document("1101", nulls)
        self.assertEqual(self.rows(stored), [["2026Q3", "cash", "pending", "mops-unread"],
                                             ["2026Q3", "revenue", "none", "no-line"],
                                             ["2026Q3", "pretaxIncome", "none", "no-source"]])
        self.assertEqual({row[3] for row in self.rows(stored, today=date(2026, 12, 1))}, {"filing-open"})
        self.assertEqual({row[3] for row in self.rows(stored, state=state_of(checked="2026-12-01"))}, {"refetch"})
        held = {("1101", "2026Q3", "revenue"): "negative-revenue"}
        self.assertIn(["2026Q3", "revenue", "person", "negative-revenue"], self.rows(stored, held=held))

    def test_a_disagreeing_value_needs_a_person(self):
        self.assertEqual(self.rows(document("1101"), doubtful=[("1101", "2026Q2", "netIncome")]),
                         [["2026Q2", "netIncome", "person", "differs-from-mops"]])

    def test_years(self):
        stored = document("1101")
        annual = stored["annual"]
        annual.update(end=["2022-12-31", "2025-12-31"], fy=[2022, 2025], src=["finmind"] * 2,
                      values={field: [1, 1] for field in gaps.FIELDS})
        annual["values"]["operatingCashFlow"] = [None, 1]
        store = official({"1101": [*ALL_SEASONS, "2022Q4", "2024Q4"]}, seasons=["2022Q4", "2023Q4", "2024Q4", *ALL_SEASONS])
        rows = self.rows(stored, store)
        self.assertEqual(rows, [["2022", "operatingCashFlow", "none", "no-source"], ["2023", "*", "none", "not-filed"],
                                ["2024", "*", "person", "filed-not-in-finmind"]])
        state = state_of()
        state["gapsSince"] = "2027-01-05"                 # the last answer was read without the full-year rule
        self.assertIn(["2022", "operatingCashFlow", "pending", "refetch"], self.rows(stored, store, state=state))
        stored["annual"]["values"]["netIncome"] = [None, 1]
        old = official({"1101": [*ALL_SEASONS, "2022Q4"]}, seasons=["2022Q4", *ALL_SEASONS], at="2026-10-15")
        self.assertIn(["2022", "netIncome", "person", "income-unverified"], self.rows(stored, old))
        # Mark the distinct upstream refresh only if the production income-summary planner will read it.
        old["data"]["1101"][0][2] = None
        self.assertIn(["2022", "netIncome", "pending", "income-refresh"], self.rows(stored, old))

    def test_every_reason_has_a_class_and_every_refusal_a_reason(self):
        self.assertLessEqual(set(gaps.HELD.values()), set(gaps.REASONS))
        self.assertEqual(set(gaps.REASONS.values()), {"none", "pending", "person"})


class PlanAndStateTest(unittest.TestCase):
    def test_older_gaps_follow_the_newest_quarter_and_settled_ones_wait_three_months(self):
        today = date(2027, 1, 6)
        state = ftw.empty_state()
        state["fetch"] = {"1101": ["2026-12-01", "2026Q3", "ok"], "1102": ["2026-12-05", "2026Q3", "ok"],
                          "1103": ["2026-10-08", "2026Q3", "ok"], "1104": ["2026-10-09", "2026Q3", "ok"]}
        incomplete = {"1101": ftw.OLDER_GAP, "1102": ("revenue",)}
        self.assertEqual(ftw.plan(state, sorted(state["fetch"]), today, (), incomplete, {"1103": [], "1104": []}),
                         [("1102", "incomplete 2026Q3"), ("1101", "incomplete history"), ("1103", "settled gap")])

    def test_the_record_survives_the_state_file(self):
        state = state_of()
        state["gaps"] = {"1101": [["2026Q3", "cash", "pending", "mops-unread"]]}
        state["mopsPages"] = {"bs:2026Q3:sii": {"at": "2027-01-05", "final": True, "status": "ok", "values": {"1101": None}}}
        loaded = ftw.load_state(json.loads(json.dumps(ftw.dump_state(state, NOW))))
        self.assertEqual([loaded[name] for name in ("gaps", "gapsSince", "mopsPages")],
                         [state[name] for name in ("gaps", "gapsSince", "mopsPages")])

    def test_half_year_reporters_keep_their_published_full_year_cash_flow(self):
        stock = {"pl": {}, "bs": {}, "cf": {"2024Q2": {"operatingCashFlow": 5}, "2024Q4": {"operatingCashFlow": 12}}}
        annual, quarterly, _ = ftw.derive(stock, {"pl": "quarter", "cf": "ytd"})
        self.assertEqual(annual, {2024: {"operatingCashFlow": 12}})
        self.assertEqual(quarterly, {})


class NetIncomeRereadTest(unittest.TestCase):
    """tw.json: final pages read before the 本期淨利 fallback are read once more."""

    def store(self, at, income):
        return {"data": {"1623": {"2025Q2": [100, 1.0, income, 0]}},
                "fetch": {key: {market: {"at": at, "final": True} for market in gaps.MARKETS}
                          for key in tw.target_seasons(TODAY)}}

    def test_only_old_pages_with_a_missing_income_are_planned(self):
        self.assertEqual(tw.mops_plan(self.store("2026-10-15", None), TODAY),
                         [("2025Q2", "sii"), ("2025Q2", "otc"), ("2025Q2", "rotc")])
        self.assertEqual(tw.mops_plan(self.store("2026-12-20", None), TODAY), [])
        self.assertEqual(tw.mops_plan(self.store("2026-10-15", 9), TODAY), [])

    def test_the_second_reading_completes_an_emerging_market_row_only_when_it_is_the_same_report(self):
        store = self.store("2026-10-15", None)
        tw.merge_mops(store, "2025Q2", "rotc", {"entries": {"1623": [101, 1.0, 9, 0]}}, TODAY)
        self.assertIsNone(store["data"]["1623"]["2025Q2"][2])
        tw.merge_mops(store, "2025Q2", "rotc", {"entries": {"1623": [100, 1.0, 9, 0]}}, TODAY)
        self.assertEqual(store["data"]["1623"]["2025Q2"], [100, 1.0, 9, 0])


class WorkflowTest(unittest.TestCase):
    def test_the_job_owns_the_state_file_and_asks_mops_only_when_it_answered(self):
        workflow = (ROOT / ".github/workflows/fundamentals.yml").read_text(encoding="utf-8")
        self.assertIn("mops_transport_ok == 'true' && '--mops-statements'", workflow)
        owners = json.loads((ROOT / ".github/generated-paths.json").read_text(encoding="utf-8"))
        self.assertIn(os.path.join("docs/report/fundamentals", ftw.STATE_FILE), owners["records"]["fundamentals"])


if __name__ == "__main__":
    unittest.main()

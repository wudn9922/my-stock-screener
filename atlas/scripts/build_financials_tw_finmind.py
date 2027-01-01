"""
Taiwan statements from FinMind → docs/report/financials/<code>.TW.json / <code>.TWO.json: the income statement,
balance sheet and cash flow statement of every Taiwan listed / OTC common stock (universe.json), from 2013Q1, as
"finmind" periods (official, see build_financials.py). Yahoo's daily run then fills their null values and adds
newer periods; it never replaces a FinMind value. The growth figures of growth.json read the same files.

  python atlas/scripts/build_financials_tw_finmind.py --budget 1500          fetch and write (resumable)
  python atlas/scripts/build_financials_tw_finmind.py --probe 2330,2881,2317  print every type / origin_name of
                                                  the three datasets and the field each maps to; writes nothing
  python atlas/scripts/build_financials_tw_finmind.py --dry-run             offline: what the next run would fetch
  python atlas/scripts/build_financials_tw_finmind.py --official-eps-dry-run  offline: annual EPS changes from tw.json
  Options: --limit N (at most N requests), --tickers 2330,2881 (fetch these again, full history),
           --report-dir docs/report, --out-dir (default <report-dir>/financials).
  Env: FINMIND_TOKEN (optional; raises the hourly limit to 600). Standard library + the build_* modules.

Fetching: three requests per stock, one per dataset (TaiwanStockFinancialStatements = pl,
TaiwanStockBalanceSheet = bs, TaiwanStockCashFlowsStatement = cf). New stocks start in 2013. Existing stocks
get the regular updates, then the interest-expense backfill, then a bounded 2013–2014 request. Pacing, retries and
refusals are finmind_client.py's. A stock is written only when its three datasets were answered (an empty
answer is a real "no data"); each file is written as soon as its stock is done, so an interrupted run loses at
most the stock in progress. Exit codes: 0 (also when paused or stopped with the progress saved), 1 when FinMind
refused the token or the verdicts could not be decided.

Field rules (RULES): the lines are matched by origin_name first (MOPS wording, normalised) and by FinMind's type
code second; a line matching nothing is counted and logged, never guessed. Income statement revenue / EPS /
net income / revenue kind: build_fundamentals_tw_finmind.parse_rows (shared with the growth file). Total
debt = short-term borrowings + long-term borrowings + bonds payable, each with its current maturities, and
short-term notes payable, when one of them is present (leases excluded; flag "debt-approx"); none present →
null (flag "debt-missing").

Single quarter or cumulative (year-to-date): decided once from the data, with build_fundamentals_tw_finmind's
verdicts (ytd / quarter / q4annual over company-years with four positive quarters): the income statement follows
its revenue verdict, the cash flow statement its operating cash flow verdict. Until both are known, stocks are
held in memory (warm-up: WARMUP_STOCKS stocks, at most WARMUP_LIMIT), then written. The verdicts are kept in
the state file. Singles: the cumulative differences of build_fundamentals_tw (EPS on the share basis of the
later report); a missing earlier cumulative figure leaves the single quarter empty (never inferred), and a
quarter after a missing quarter is not treated as a single. Annual: income statement and cash flow are the sum
of four singles; annual EPS uses official MOPS EPS when available, otherwise it is summed only on a stable Q1–Q3
share basis (flag "eps-annual-summed"). The balance sheet is Q4. Q4 singles are the full year less Q1..Q3
(flag "q4-derived"); the Q4 EPS stays as published (the annual less the Q3 report's year-to-date EPS) even across a
share-basis change: the readers restate it (annual − Q1..Q3, every piece on today's share basis) in one place,
src/fundamentals/epsBasis.ts (build_growth.recompute_derived_q4 for the YoY). Splits: FinMind EPS are never
split-adjusted, so split.adjusted is false (not carried over from a Yahoo-era file, build_financials.split_adjusted).

Completeness: a stock is done for its newest quarter only when FinMind supplied every EXPECTED_CELLS line one of
its previous two quarters had (missing_cells, read from the stored file, so older "ok" records heal themselves).
Otherwise it is asked again every RECHECK_DAYS until SLOW_RECHECK_DAYS after the due date, then every
SLOW_RECHECK_DAYS, until a newer quarter replaces it.
MOPS fills: after fetching, null revenue / net income / basic EPS of the last 20 FinMind quarters are filled from the
official year-to-date figures of tw.json, YTD(Q) - YTD(Q-1) (mops_quarter_values lists the conditions), with
fieldSrc "mops" and a sourceCorrections entry; stored values are never replaced, with one exception: a stored
"single quarter" that is exactly the MOPS year-to-date amount (cumulative_fields) becomes YTD(Q) - YTD(Q-1), and the
other income lines shown to be cumulative with it are emptied (cumulative_lines). The same proof is applied to every
FinMind answer before it is used (drop_cumulative). A newest quarter that disagrees with MOPS otherwise is only
fetched again (mops_disagreements); revenue / net income that the other quarters prove wrong, or that FinMind repeats
after the final MOPS page, becomes the MOPS quarter (gaps.replace_disagreements), and
the EPS with a corrected net income when one share count explains the year (gaps.correct_eps). A Q4 EPS that provably
still contains earlier quarters of the year becomes annual - Q1..Q3 (gaps.fourth_quarter_updates).
Annual conflicts: replay audited cumulative corrections or verify the restated Q1 against the next Q1 comparative,
Q2 single and all later YTDs (tw_annual_reconciliation). --dry-run --comparative-dir replays saved t164sb04 HTML.

Gaps: every null or absent cell of the last 20 quarters and 10 years is classified after each run
(tw_statement_gaps.py: settled / pending / needs a person, with the reason). A gap only FinMind can close makes the
stock due again; settled ones are asked again every SETTLED_DAYS. With --mops-statements, null balance sheet and
operating cash flow cells are filled from the official MOPS summary reports, requested only while such a cell is open.

State: <report-dir>/fundamentals/tw-financials-finmind.json: the verdicts (with evidence), per stock
[checked day, newest quarter, "ok" | "empty"], historyStart for completed history windows, the type / origin_name
pairs seen per dataset, and "gaps" / "gapsSince" / "gapsCheckedOn" / "mopsPages" (format in tw_statement_gaps.py).
Status lines: "FinMind statements DONE" (every listed stock fetched once), "PAUSED" (time budget, --limit, or
FinMind's request limit: run the same command again), "STOPPED" (token refused, or failures in a row).
"""
import argparse
import copy
import json
import os
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import build_financials as fin
import build_fundamentals_tw as tw
import build_fundamentals_tw_finmind as fmo
import build_growth as growth
from build_valuation_us import read_json, write_atomic
import apply_tw_historical_eps as audited_eps
import tw_statement_gaps as gaps
import tw_annual_reconciliation as reconciliation
import tw_quarterly_revenue as revenue_review
import recent_tw_insurance as insurance
from finmind_client import (HOURLY_LIMIT, AuthError, BudgetHttp, BudgetUsedUp, FinMindError, Http, LimitReached,
                            RateLimited, fetch_rows, request_interval)

VERSION = 1
RULES_VERSION = 1
INTEREST_FIELD = "interestExpense"
INTEREST_EXCLUSIONS = ("利息收入", "支付", "付息", "收取", "收到", "資本化", "租賃負債", "收息", "應付", "應收")
FINANCIAL_CORRECTIONS = "tw-financial-sector-corrections.json"
STATE_FILE = "tw-financials-finmind.json"
SRC = "finmind"
START_DATE = fmo.START_DATE
DATASETS = {"pl": "TaiwanStockFinancialStatements", "bs": "TaiwanStockBalanceSheet",
            "cf": "TaiwanStockCashFlowsStatement"}
DEFAULT_BUDGET_SECONDS = 600
SAVE_EVERY = 25
MAX_CONSECUTIVE_ERRORS = 5
# FinMind's balance sheet repeats every line as "<type>_per": the same origin_name, as % of total assets
PERCENT_SUFFIX = "_per"
# Taiwanese cash flow statements are published year to date (Q2 = first half, …) by regulation; the
# operating cash flow can change sign within a year, so the cumulative test of the income statement
# cannot decide it from the data (it came out "ambiguous" on the first 15 real stocks)
CF_MODE = "ytd"
WARMUP_STOCKS = 15          # the verdicts are decided from this many stocks (held in memory until then)
WARMUP_LIMIT = 200          # still undecided after this many: stop, the verdicts need a look (see the probe)
MAX_TYPES_KEPT = 400        # type / origin_name pairs kept in the state file per dataset
PL_LINES = ("costOfRevenue", "grossProfit", "operatingIncome", "pretaxIncome", "taxProvision", "nonOperating")
CF_LINES = ("operatingCashFlow", "capex", "dividendsPaid")
CF_ABSOLUTE = ("capex", "dividendsPaid")       # outflows: stored as positive numbers
BS_LINES = ("totalAssets", "equity", "cash")
# Lines that tell whether FinMind has published each of the three statements of a quarter
EXPECTED_CELLS = ("revenue", "pretaxIncome", "netIncome", "epsBasic", "totalAssets", "equity", "operatingCashFlow")
MOPS_FIELDS = {"revenue": 0, "netIncome": 2, "epsBasic": 1}       # field → index in a tw.json entry
OLDER_GAP = ("history",)         # incomplete_stocks' value for a gap before the newest quarter
MOPS_EPS_TOLERANCE = 0.021      # rounded quarters may add up 1-2 cents apart (fmo.cross_check)
DEBT_LINES = ("debt.short", "debt.long", "debt.longCurrent", "debt.bonds", "debt.bondsCurrent", "debt.cp")


def canon(text):
    """Origin name as matched: normalised (full-width brackets, no spaces) and without the 、 separator."""
    return tw.normalise(text).replace("、", "")


def rule(field, rank, names=(), types=(), must=(), excludes=()):
    """One statement line: canonical field, rank (lower wins), exact origin names, FinMind type codes, and
    fallback words: every group in `must` needs one of its words in the name, no word of `excludes` may occur."""
    return (field, rank, tuple(canon(name) for name in names), tuple(types), tuple(must), tuple(excludes))


RULES = {
    "pl": (
        rule("costOfRevenue", 0, ("營業成本", "營業成本合計"), ("CostOfGoodsSold", "CostOfRevenue", "CostOfSales")),
        rule("costOfRevenue", 1, must=(("營業成本",),), excludes=("以外", "其他", "營業外", "率")),
        rule("grossProfit", 0, ("營業毛利(毛損)", "營業毛利", "毛利(毛損)"), ("GrossProfit",)),
        rule("grossProfit", 1, must=(("毛利",),), excludes=("率", "營業外", "其他", "每股")),
        rule("operatingIncome", 0, ("營業利益(損失)", "營業利益", "營業利益(淨損)"), ("OperatingIncome",)),
        rule("pretaxIncome", 0, ("稅前淨利(淨損)", "稅前淨利(損)", "稅前淨利"), ("PreTaxIncome", "IncomeBeforeTax")),
        rule("pretaxIncome", 1, ("繼續營業單位稅前淨利(淨損)", "繼續營業單位稅前淨利(損)"), ("PreTaxIncomeFromContinuingOperations",)),
        rule("taxProvision", 0, ("所得稅費用(利益)", "所得稅費用", "所得稅費用(利益)合計"), ("TAX", "IncomeTaxExpense")),
        rule("nonOperating", 0, ("營業外收入及支出", "營業外損益"), ("TotalNonoperatingIncomeAndExpense",)),
    ),
    "bs": (
        rule("totalAssets", 0, ("資產總額", "資產總計"), ("TotalAssets",)),
        rule("equity", 0, ("歸屬於母公司業主之權益合計", "歸屬於母公司業主權益合計", "歸屬於母公司業主之權益",
                           "歸屬母公司業主權益合計"), ("EquityAttributableToOwnersOfParent",)),
        rule("equity", 1, ("權益總額", "權益總計", "權益合計"), ("Equity", "TotalEquity")),
        rule("cash", 0, ("現金及約當現金",), ("CashAndCashEquivalents",)),
        rule("debt.short", 0, ("短期借款",), ("ShortTermBorrowings",)),
        rule("debt.long", 0, ("長期借款",), ("LongTermBorrowings",)),
        rule("debt.longCurrent", 0, ("一年或一營業週期內到期長期借款", "一年內到期長期借款", "一年內到期之長期借款",
                                     "一年或一營業週期內到期長期負債", "一年內到期長期負債"),
             ("CurrentPortionOfLongTermBorrowings",)),
        rule("debt.bonds", 0, ("應付公司債",), ("BondsPayable",)),
        rule("debt.bondsCurrent", 0, ("一年或一營業週期內到期應付公司債", "一年內到期應付公司債"),
             ("CurrentPortionOfBondsPayable",)),
        rule("debt.cp", 0, ("應付短期票券",), ("ShortTermNotesAndBillsPayable",)),
    ),
    "cf": (
        rule(INTEREST_FIELD, 0, ("利息費用",)),
        rule(INTEREST_FIELD, 1, types=("InterestExpense",), excludes=INTEREST_EXCLUSIONS),
        rule("operatingCashFlow", 0, ("營業活動之淨現金流入(流出)", "營業活動之淨現金流入(流出)合計", "營業活動之現金流量",
                                      "營業活動之淨現金流入"),
             ("NetCashInflowFromOperatingActivities", "NetCashFlowsFromUsedInOperatingActivities")),
        rule("operatingCashFlow", 1, must=(("營業活動",), ("現金",)), excludes=("調整", "以外", "資產", "負債", "其他")),
        rule("capex", 0, ("取得不動產廠房及設備", "購置不動產廠房及設備"),
             ("AcquisitionOfPropertyPlantAndEquipment", "PurchaseOfPropertyPlantAndEquipment")),
        rule("capex", 1, must=(("取得", "購置"), ("不動產",), ("廠房",)), excludes=("處分", "出售", "折舊", "租賃")),
        rule("dividendsPaid", 0, ("發放現金股利", "發放現金股息", "支付現金股利", "分配現金股利", "發放股利", "現金股利"),
             ("CashDividendsPaid", "DividendsPaid", "PaymentOfCashDividends")),
        rule("dividendsPaid", 1, must=(("發放", "支付", "分配"), ("股利", "股息")),
             excludes=("收取", "收到", "收回", "非控制", "子公司", "特別股")),
    ),
}


def hits_of(dataset, type_name, origin):
    """[(field, rank)] of one row by the RULES of its dataset (exact names and types, then the fallbacks)."""
    name = canon(origin)
    found = []
    for field, rank, names, types, must, excludes in RULES[dataset]:
        # A provider code cannot turn a net finance or cash payment line into gross expense.
        if field == INTEREST_FIELD and rank == 1 and name not in ("", "利息費用", "InterestExpense"):
            continue
        # FinMind uses the GrossProfit code for other financial statement formats, too.
        # An explicit conflicting origin label is not an income-statement gross profit.
        if field == "grossProfit" and name and (("毛利" not in name and "毛損" not in name and name.lower() != "grossprofit")
                                               or any(x in name for x in ("毛利率", "每股", "部門"))):
            continue
        if (name and name in names) or (type_name and type_name in types and not any(word in name for word in excludes)):
            found.append((field, rank))
        elif must and name and all(any(word in name for word in group) for group in must) \
                and not any(word in name for word in excludes):
            found.append((field, rank))
    return found


def core_of(dataset, type_name, origin):
    """Revenue / EPS / net income / revenue kind lines: the income statement's parse_rows roles, as fields."""
    if dataset != "pl":
        return []
    names = {"rev": "revenue", "eps": "epsBasic", "ni": "netIncome", "interest": "revenue", "noninterest": "revenue"}
    return [names[role] for role, _, _ in fmo.roles_of(type_name, origin)]


class StoreError(ValueError):
    """The state file does not have the expected layout."""


# ---------------------------------------------------------------------------------------------
# One stock's rows → published values per season
# ---------------------------------------------------------------------------------------------
def parse_dataset(dataset, rows, code):
    """
    FinMind rows of one stock and statement → {"fields": {season: {field: value}}, "types": Counter,
    "names": {type: origin_name}, "unmatched": Counter((type, origin_name)), "skipped": Counter, "conflicts": n}.
    """
    seasons, types, names, unmatched, skipped, conflicts = {}, Counter(), {}, Counter(), Counter(), 0
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            skipped["not an object"] += 1
            continue
        stock = str(row.get("stock_id") or "").strip().upper()
        if stock and stock != code:
            skipped["other stock_id"] += 1
            continue
        type_name, origin = str(row.get("type") or ""), str(row.get("origin_name") or "")
        if type_name.endswith(PERCENT_SUFFIX):
            skipped["percent of total column"] += 1     # common-size % (e.g. CashAndCashEquivalents_per)
            continue
        types[type_name] += 1
        names.setdefault(type_name, origin)
        hits = hits_of(dataset, type_name, origin)
        if not hits and not core_of(dataset, type_name, origin):
            unmatched[(type_name, origin)] += 1
        key = fmo.season_of(row.get("date"))
        if key is None:
            skipped["date not a quarter end"] += 1
            continue
        value = tw.number(row.get("value"))
        if value is None:
            skipped["no value"] += 1
            continue
        slot = seasons.setdefault(key, {})
        for field, rank in hits:
            known = slot.get(field)
            if known is None or rank < known[0]:
                slot[field] = (rank, value)
            elif rank == known[0] and value != known[1]:
                conflicts += 1                          # the first one is kept
    fields = {}
    for key, slot in seasons.items():
        values = {field: value for field, (_, value) in slot.items()}
        if dataset == "cf":
            for field in CF_ABSOLUTE:
                if field in values:
                    values[field] = abs(values[field])
        if values:
            fields[key] = values
    return {"fields": fields, "types": types, "names": names, "unmatched": unmatched, "skipped": skipped,
            "conflicts": conflicts}


def parse_stock(code, rows_by_dataset):
    """Three datasets of one stock → {"pl": {season: {...}}, "bs": {...}, "cf": {...}, "parsed": {dataset: parse}}.
    The income statement keeps build_fundamentals_tw_finmind's revenue / EPS / net income / kind per season."""
    parsed = {name: parse_dataset(name, rows_by_dataset.get(name) or [], code) for name in DATASETS}
    core = fmo.parse_rows(rows_by_dataset.get("pl") or [], code)["entries"]
    pl = {}
    for key, (rev, eps, ni, kind) in core.items():
        pl[key] = {"rev": rev, "eps": eps, "ni": ni, "kind": kind}
    for key, values in parsed["pl"]["fields"].items():
        if key in pl:
            pl[key].update(values)
    return {"pl": pl, "bs": parsed["bs"]["fields"], "cf": parsed["cf"]["fields"], "parsed": parsed}


# ---------------------------------------------------------------------------------------------
# Verdicts (single quarter or cumulative), decided once from the held stocks
# ---------------------------------------------------------------------------------------------
def cf_quads(cf_data):
    """Company-years with four positive cumulative operating cash flows → [(code, year, quad)]."""
    quads = []
    for code, row in cf_data.items():
        years = {}
        for key, values in row.items():
            year, quarter = tw.parse_season(key)
            years.setdefault(year, {})[quarter] = values.get("operatingCashFlow")
        for year, quarters in years.items():
            if len(quarters) < 4:
                continue
            quad = tuple(quarters.get(q) for q in (1, 2, 3, 4))
            if any(value is None or value <= 0 for value in quad):
                continue
            quads.append((code, year, quad))
    return quads


def decide(held, modes, official, log):
    """Fills the unknown verdicts of `modes` ({"pl", "cf"}) from the held stocks → (modes, evidence)."""
    evidence = dict((modes.get("evidence") or {}))
    pl_data = {code: {key: [row.get("rev"), row.get("eps"), row.get("ni"), row.get("kind")]
                      for key, row in parsed["pl"].items()} for code, _, parsed in held}
    if modes.get("pl") is None:
        found_modes, report = fmo.detect_modes(pl_data)
        for line in fmo.describe_modes(report):
            log(line.replace("FinMind ", "FinMind income statement ", 1))
        verdict = found_modes["rev"]
        if verdict and official is not None:
            check = fmo.cross_check(pl_data, {"rev": verdict, "eps": verdict, "ni": verdict}, official)
            log(f"Cross-check with the official tw.json (year-to-date revenue): {json.dumps(check, ensure_ascii=False)}")
            if check["count"] >= fmo.CROSS_CHECK_MIN and not check["ok"]:
                log("::warning::income statement verdict not used: FinMind's year-to-date revenue differs from tw.json")
                verdict = None
        modes["pl"] = verdict if verdict in fmo.MODES else None
        evidence["pl"] = {key: report["rev"][key] for key in ("n", "ytdQ1Q3", "q4AboveQ3", "q4AboveQ1toQ3")}
    if modes.get("cf") is None:
        cf_data = {code: {key: {"operatingCashFlow": row.get("operatingCashFlow")} for key, row in parsed["cf"].items()}
                   for code, _, parsed in held}
        found = fmo.evidence(cf_quads(cf_data))
        verdict = fmo.verdict_of(found)
        log(f"FinMind cash flow: {CF_MODE} (published year to date); the data test says {verdict} over {found['n']} "
            f"company-years with four positive quarters: Q1<Q2<Q3 & Q3>=2xQ1 in {found['ytdQ1Q3']}, "
            f"Q4>Q3 in {found['q4AboveQ3']}, Q4>=Q1+Q2+Q3 in {found['q4AboveQ1toQ3']}")
        modes["cf"] = CF_MODE
        evidence["cf"] = {key: found[key] for key in ("n", "ytdQ1Q3", "q4AboveQ3", "q4AboveQ1toQ3")}
    return modes, evidence


# ---------------------------------------------------------------------------------------------
# Singles, annual values and periods of one stock
# ---------------------------------------------------------------------------------------------
def views(raw, mode, kinds=None, quarters_of_year=None):
    """{quarter: published value} of one year → ({quarter: single}, {quarter: cumulative}); None when unknown.
    kinds (revenue only): a difference is taken only between quarters of the same revenue kind. For quarter and
    q4annual modes, a raw value is a single only if Q1 or its same-year predecessor is present."""
    raw = {q: value for q, value in raw.items() if value is not None}
    single, cumulative = {}, {}
    present = quarters_of_year if quarters_of_year is not None else raw

    def same(quarters):
        return kinds is None or len({kinds.get(q) for q in quarters}) == 1

    if mode == "ytd":
        cumulative = dict(raw)
        for q in raw:
            if q == 1:
                single[1] = raw[1]
            elif q - 1 in raw and same((q - 1, q)):
                single[q] = raw[q] - raw[q - 1]
    elif mode == "quarter":
        single = {q: raw[q] for q in raw if fmo.can_be_single_quarter(q, present)}
        for q in (1, 2, 3, 4):
            if all(p in single for p in range(1, q + 1)) and same(range(1, q + 1)):
                cumulative[q] = sum(single[p] for p in range(1, q + 1))
    elif mode == "q4annual":
        for q in (1, 2, 3):
            if q in raw and fmo.can_be_single_quarter(q, present):
                single[q] = raw[q]
        for q in (1, 2, 3):
            if all(p in single for p in range(1, q + 1)) and same(range(1, q + 1)):
                cumulative[q] = sum(single[p] for p in range(1, q + 1))
        if 4 in raw:
            cumulative[4] = raw[4]
            if all(p in single for p in (1, 2, 3)) and same((1, 2, 3, 4)):
                single[4] = raw[4] - sum(single[p] for p in (1, 2, 3))
    else:
        return {}, {}
    if kinds is not None:
        # Bank/holding-company net revenue can legitimately be negative. An
        # invalid gross revenue is an explicit source null, not an absent field
        # that may be replaced with an old Yahoo value during merge.
        single = {q: value if value >= 0 or kinds.get(q) in (1, 2, fmo.INTEREST_KIND) else None
                  for q, value in single.items()}
    return single, cumulative


def eps_singles(eps_raw, ni_raw, mode, quarters_of_year=None):
    """Basic EPS singles as build_fundamentals_tw_finmind.company_periods (the share basis of the later report)."""
    eps_q, eps_y = views(eps_raw, mode, quarters_of_year=quarters_of_year)
    _, ni_y = views(ni_raw, mode, quarters_of_year=quarters_of_year)
    result = {}
    for q in (1, 2, 3, 4):
        eps = eps_q.get(q)
        derived = mode == "ytd" or (mode == "q4annual" and q == 4)
        if derived and q > 1:
            now_eps, now_ni, before_ni = eps_y.get(q), ni_y.get(q), ni_y.get(q - 1)
            if now_eps is not None and now_ni and tw.implied_shares([None, now_eps, now_ni]) is not None \
                    and before_ni is not None:
                eps = (now_ni - before_ni) * now_eps / now_ni
        if eps is not None:
            result[q] = round(eps, 4)
    return result


def by_year(seasons):
    """{season: values} → {year: {quarter: values}}."""
    years = {}
    for key, values in seasons.items():
        parsed = tw.parse_season(key)
        if parsed:
            years.setdefault(parsed[0], {})[parsed[1]] = values
    return years


def interest_periods(cash_flows):
    """Convert the reported cash-flow adjustment in TWD without changing its sign."""
    result = {"annual": {}, "quarterly": {}}
    for year, rows in by_year(cash_flows).items():
        singles, cumulative = views({q: row.get(INTEREST_FIELD) for q, row in rows.items()}, CF_MODE)
        if 4 in cumulative:
            result["annual"][year] = cumulative[4]
        result["quarterly"].update({(year, q): value for q, value in singles.items()})
    return result


def derive(stock, modes, official_annual=None):
    """One stock's published values → (annual {year: {field: value}}, quarterly {(year, q): {field: value}}, flags)."""
    official_annual = official_annual or {}
    pl_years, bs_years, cf_years = by_year(stock["pl"]), by_year(stock["bs"]), by_year(stock["cf"])
    annual, quarterly, flags = {}, {}, set()
    for year in sorted(set(pl_years) | set(bs_years) | set(cf_years)):
        pl, bs, cf = pl_years.get(year, {}), bs_years.get(year, {}), cf_years.get(year, {})
        singles = {}
        if modes["pl"] and pl:
            kinds = {q: row.get("kind") for q, row in pl.items()}
            singles["revenue"], _ = views({q: row.get("rev") for q, row in pl.items()}, modes["pl"], kinds, pl)
            singles["netIncome"], _ = views({q: row.get("ni") for q, row in pl.items()}, modes["pl"],
                                             quarters_of_year=pl)
            eps = eps_singles({q: row.get("eps") for q, row in pl.items()}, {q: row.get("ni") for q, row in pl.items()},
                              modes["pl"], pl)
            singles["epsBasic"] = eps
            for line in PL_LINES:
                singles[line], _ = views({q: row.get(line) for q, row in pl.items()}, modes["pl"],
                                         quarters_of_year=pl)
        full_year = {}
        if modes["cf"] and cf:
            for line in CF_LINES:
                singles[line], cumulative = views({q: row.get(line) for q, row in cf.items()}, modes["cf"],
                                                  quarters_of_year=cf)
                full_year[line] = cumulative.get(4)
        for field, per_quarter in singles.items():
            for q, value in per_quarter.items():
                quarterly.setdefault((year, q), {})[field] = value
        if singles.get("revenue", {}).get(4) is not None or singles.get("netIncome", {}).get(4) is not None:
            flags.add("q4-derived")
        for q, row in bs.items():
            values = {field: row[field] for field in BS_LINES if row.get(field) is not None}
            debt = [row[name] for name in DEBT_LINES if row.get(name) is not None]
            if debt:
                values["totalDebt"] = sum(debt)
                flags.add("debt-approx")
            elif any(field in values for field in BS_LINES):
                flags.add("debt-missing")
            if values:
                quarterly.setdefault((year, q), {}).update(values)
        # Published full year first: half-year reporters have no four singles to add up.
        totals = {field: value for field, value in full_year.items() if value is not None}
        for field, per_quarter in singles.items():
            if field == "epsBasic":
                continue
            if all(per_quarter.get(q) is not None for q in (1, 2, 3, 4)):
                totals[field] = sum(per_quarter[q] for q in (1, 2, 3, 4))
            elif all(q in per_quarter for q in (1, 2, 3, 4)):
                totals[field] = None  # explicitly rejected source component
        official_eps = official_annual.get(year)
        if pl and official_eps is not None:
            totals["epsBasic"] = round(official_eps, 4)
        elif (all(singles.get("epsBasic", {}).get(q) is not None for q in (1, 2, 3, 4))
              and fmo.stable_share_count(singles.get("epsBasic", {}), singles.get("netIncome", {}))):
            totals["epsBasic"] = round(sum(singles["epsBasic"][q] for q in (1, 2, 3, 4)), 4)
            flags.add("eps-annual-summed")
        q4 = quarterly.get((year, 4), {})
        for field in BS_LINES + ("totalDebt",):
            if q4.get(field) is not None:
                totals[field] = q4[field]
        if totals:
            annual[year] = totals
    return annual, quarterly, flags


def periods_of(annual, quarterly):
    """Derived values → (annual, quarterly) period dicts of build_financials (src finmind), ascending."""
    def values_of(values):
        return {field: fin.clean_value(value) for field, value in values.items()}
    annual_periods = [fin.period(date(year, 12, 31).isoformat(), values_of(values), SRC)
                      for year, values in sorted(annual.items()) if values_of(values)]
    quarterly_periods = [fin.period(tw.quarter_end(year, q).isoformat(), values_of(values), SRC)
                         for (year, q), values in sorted(quarterly.items()) if values_of(values)]
    return annual_periods, quarterly_periods


def answer_periods(stock, modes, official_annual, rows, document=None):
    """One FinMind answer → (annual, quarterly, flags), with cumulative quarters repaired first (drop_cumulative), and
    the quarters of the stored `document` that MOPS proved wrong (gaps.replace_disagreements) kept out of the sums."""
    repaired = drop_cumulative(stock["pl"], modes["pl"], rows)
    for season, values in gaps.replaced_quarters(document).items() if modes["pl"] in ("quarter", "q4annual") else ():
        if season in stock["pl"] and not (modes["pl"] == "q4annual" and season.endswith("Q4")):
            for field, value in values.items():
                stock["pl"][season][{"revenue": "rev", "netIncome": "ni", "epsBasic": "eps"}[field]] = value
            repaired[season] = tuple({*repaired.get(season, ()), *values})
    annual, quarterly, flags = derive(stock, modes, official_annual)
    # An official EPS cannot settle a disagreement in the underlying annual amounts.
    for year, values in annual.items():
        if (official_annual or {}).get(year) is not None and reconciliation.conflict(values, rows.get(f"{year}Q4")):
            values.pop("epsBasic", None)  # write_stock preserves the previous EPS when present
    annual, quarterly = periods_of(annual, quarterly)
    for item in quarterly:
        # MOPS figures, not FinMind's: the stored cell stays, or mops_quarter_updates fills it with its own provenance.
        for field in repaired.get(fmo.season_of(item["end"]), ()):
            item["values"].pop(field, None)
    return annual, quarterly, flags


class OfficialEpsMismatch(ValueError):
    """The stored records and official EPS disagree too often to apply the batch."""


def is_quarter_sum(quarters, year, eps):
    """Check whether the stored value can be reproduced by the current FinMind sum rule."""
    eps_q, ni_q = {}, {}
    for quarter in (1, 2, 3, 4):
        item = quarters.get(tw.quarter_end(year, quarter).isoformat())
        if item is None:
            return False
        field_sources = item["extra"].get("fieldSrc") or {}
        if isinstance(field_sources, dict) and field_sources.get("epsBasic", item["src"]) != SRC:
            return False
        eps_q[quarter] = item["values"].get("epsBasic")
        ni_q[quarter] = item["values"].get("netIncome")
    return (all(value is not None for value in eps_q.values())
            and abs(eps - round(sum(eps_q.values()), 4)) < 0.00001
            and fmo.stable_share_count(eps_q, ni_q))


def official_eps_updates(out_dir, official_annual, now, log=print, official_rows=None):
    """Plan edits to existing Taiwan annual EPS, without writing files or contacting FinMind."""
    updates, years = {}, {}
    comparable, disagreements = set(), set()
    paths = sorted(Path(out_dir).glob("*.json")) if official_annual else ()
    for path in paths:
        code, _, suffix = path.stem.rpartition(".")
        if suffix not in ("TW", "TWO") or code not in official_annual:
            continue
        status, document = fin.load_document(path, path.stem)
        if status != "ok" or document.get("market") != "TW":
            continue
        section = document.get("annual") or {}
        ends = section.get("end", [])
        values = section.setdefault("values", {})
        eps_column = list(values.get("epsBasic", [None] * len(ends)))
        sources = section.get("src") or ["yahoo"] * len(ends)
        field_sources = section.get("fieldSrc")
        if not isinstance(field_sources, list) or len(field_sources) != len(ends):
            field_sources = [None] * len(ends)
        audit = list(document.get("sourceCorrections") or [])
        latest = {entry["end"]: entry for entry in audit
                  if isinstance(entry, dict) and entry.get("period") == "annual"
                  and entry.get("field") == "epsBasic" and "end" in entry}
        quarters = None
        for i, end in enumerate(ends):
            year = fin.fiscal_year(end)
            official = official_annual[code].get(year)
            if official is None:
                continue
            # Never introduce an EPS from a conflicting official income statement on its own.
            row = (official_rows or {}).get(code, {}).get(f"{year}Q4")
            if row and reconciliation.conflict({f: col[i] for f, col in values.items() if f in MOPS_FIELDS}, row):
                continue
            old, official = eps_column[i], round(official, 4)
            prior = latest.get(end, {})
            official_already = prior.get("source") == "MOPS" and prior.get("new") == old
            different = old is not None and abs(old - official) > 0.01 + 1e-9
            field_source = field_sources[i].get("epsBasic", sources[i]) if isinstance(field_sources[i], dict) else sources[i]
            if old is not None and field_source == SRC and not official_already:
                if quarters is None:
                    quarters = {item["end"]: item for item in fin.read_section(document.get("quarterly"))[0]}
                if not is_quarter_sum(quarters, year, old):
                    key = (code, year)
                    comparable.add(key)
                    if different:
                        disagreements.add(key)
            if old is not None and (not different or official_already):
                continue
            eps_column[i] = official
            years.setdefault(year, Counter())["filled" if old is None else "replaced"] += 1
            audit.append(dict(period="annual", end=end, field="epsBasic", old=old, new=official,
                              seenAt=now.isoformat(), source="MOPS"))
            updates[path] = document
        if path in updates:
            values["epsBasic"] = eps_column
            document["sourceCorrections"] = audit
    totals = sum(years.values(), Counter())
    log(f"Official annual EPS: {totals['filled']} filled, {totals['replaced']} replaced, {len(updates)} files")
    for year, counts in sorted(years.items()):
        log(f"Official annual EPS {year}: {counts['filled']} filled, {counts['replaced']} replaced")
    log(f"Official annual EPS non-sum FinMind disagreements: {len(disagreements)}/{len(comparable)} company-years")
    if len(disagreements) * 20 > len(comparable):
        raise OfficialEpsMismatch("more than 5% of comparable non-sum FinMind company-years disagree; no EPS written")
    return updates


def missing_cells(document, season):
    """EXPECTED_CELLS of `season` FinMind has not supplied, of those it supplied in one of the two quarters before."""
    periods = {item["end"]: item for item in fin.read_section((document or {}).get("quarterly"))[0]}

    def origin(item, field):
        return (item["extra"].get("fieldSrc") or {}).get(field, item["src"]) if item["values"].get(field) is not None else None

    end = tw.quarter_end(*tw.parse_season(season)).isoformat()
    current = periods.get(end)
    if current is None:
        return ()
    before = [periods[key] for key in sorted(periods) if key < end and periods[key]["src"] == SRC][-2:]
    expected = [field for field in EXPECTED_CELLS
                if not before or any(origin(item, field) == SRC for item in before)]
    # A MOPS fill settles its own cell; the FinMind-only pretax line shows whether the statement itself is still missing.
    return tuple(field for field in expected if origin(current, field) not in (SRC, "mops"))


def mops_rows(official):
    """tw.json → {code: {season: [rev, eps, ni, flags]}}; {} when missing or malformed."""
    try:
        return tw.load_store(official)["data"]
    except tw.StoreError:
        return {}


def ytd_amounts(rows, year, quarter, field):
    """MOPS YTD(Q), YTD(Q-1) of revenue / net income in NT$, or None without two MOPS figures of one revenue kind."""
    pair = rows.get(tw.season_key(year, quarter)), rows.get(tw.season_key(year, quarter - 1))
    at = MOPS_FIELDS[field]
    if quarter < 2 or any(entry is None or entry[at] is None or entry[3] & tw.FLAG_OPENAPI for entry in pair):
        return None
    if field == "revenue" and tw.kind_of(pair[0][3]) != tw.kind_of(pair[1][3]):
        return None
    return pair[0][at] * 1000, pair[1][at] * 1000


def cumulative_income(rows, year, quarter, stored):
    """
    The real single-quarter net income when the stored one is the MOPS year-to-date amount but MOPS has no net income for
    the quarter before (its older rows carry none), else None: 5439 2024Q4 326,769 is the full year, next to 232,287 of
    Q1..Q3. The year-to-date EPS less the stored EPS of the earlier quarters must fit the difference and not the amount. A revenue that is
    cumulative too means the whole column is: that needs the full proof of cumulative_fields.
    """
    entry, before = (rows.get(tw.season_key(year, q)) for q in (quarter, quarter - 1))
    if (quarter < 2 or entry is None or entry[1] is None or not entry[2] or entry[3] & tw.FLAG_OPENAPI
            or (before is not None and before[2] is not None)):
        return None
    now, earlier = entry[2] * 1000, [stored.get(q, {}) for q in range(1, quarter)]
    income, eps = ([values.get(field) for values in earlier] for field in ("netIncome", "epsBasic"))
    single, revenue = (stored.get(quarter, {}).get(field) for field in ("netIncome", "revenue"))
    if revenue is not None and entry[0] is not None and abs(revenue - entry[0] * 1000) <= 1000:
        return None
    if single is None or None in income or None in eps or abs(single - now) > 1000 or fin.annual_basis_matches(now, now - sum(income)):
        return None
    published, value = entry[1] - sum(eps), now - sum(income)

    def off(amount):
        return abs(amount * entry[1] / now - published)

    return fin.clean_value(value) if off(now) > 4 * off(value) + fmo.Q4_EPS_ROUNDING else None


def cumulative_in_year(rows, year, quarter, stored):
    """
    The same for a Q2 or Q3 whose own year-to-date income MOPS lacks, or None: the four stored quarters exceed the MOPS
    full year by exactly what came before this quarter (1240 2019: 210,998 - 136,277 = Q1 + Q2, so Q3 holds nine months),
    by that of no other quarter, and the quarter's EPS fits the difference and not the stored amount.
    """
    entry, values = rows.get(tw.season_key(year, 4)), [stored.get(q, {}) for q in (1, 2, 3, 4)]
    income, eps = [item.get("netIncome") for item in values], values[quarter - 1].get("epsBasic")
    if quarter not in (2, 3) or None in income or eps is None or entry is None or not entry[1] or not entry[2] or entry[3] & tw.FLAG_OPENAPI:
        return None
    own, revenue = rows.get(tw.season_key(year, quarter)), values[quarter - 1].get("revenue")
    if own and own[0] is not None and revenue is not None and abs(revenue - own[0] * 1000) <= 1000:
        return None             # the revenue is cumulative too: cumulative_fields' full proof
    excess, total = sum(income) - entry[2] * 1000, entry[2] * 1000
    if abs(excess) <= max(1_000_000, 0.02 * abs(total)) or [k for k in (2, 3, 4) if abs(sum(income[:k - 1]) - excess) <= 4000] != [quarter]:
        return None
    value = income[quarter - 1] - excess
    before, after = (abs(amount * entry[1] / total - eps) for amount in (income[quarter - 1], value))
    return fin.clean_value(value) if before > 2 * after else None


def cumulative_fields(rows, year, quarter, stored):
    """
    {field: the real single quarter} for the revenue / net income of `stored` ({quarter: values}) that is provably
    cumulative: it equals MOPS YTD(Q), the earlier quarters add up to YTD(Q-1) (both up to the rounding of NT$
    thousand), and YTD(Q-1) is not negligible, so the two readings cannot be confused.
    """
    result = {}
    for field in ("revenue", "netIncome"):
        amounts = ytd_amounts(rows, year, quarter, field)
        singles = [stored.get(q, {}).get(field) for q in range(1, quarter + 1)]
        if amounts is None or None in singles:
            continue
        now, before = amounts
        if (abs(singles[-1] - now) <= 1000 and abs(sum(singles[:-1]) - before) <= 1000 * quarter
                and not fin.annual_basis_matches(now, now - before) and (field != "revenue" or now >= before)):
            result[field] = fin.clean_value(now - before)
    for proof in (cumulative_income, cumulative_in_year) if "netIncome" not in result else ():
        if (value := proof(rows, year, quarter, stored)) is not None:
            result["netIncome"] = value
            break
    return result


def cumulative_lines(values, singles):
    """
    Income lines that add up only on the cumulative basis, once revenue and net income (`values`) are both proven
    cumulative (`singles` holds their real quarters): cost + gross profit = revenue, pretax - tax = net income
    (2%: non-controlling interests), operating + non-operating = pretax.
    """
    if len(singles) < 2:
        return ()

    def got(*fields):
        return all(values.get(field) is not None for field in fields)

    lines = []
    if got("costOfRevenue", "grossProfit") and abs(
            values["costOfRevenue"] + values["grossProfit"] - values["revenue"]) <= 2000:
        lines += ["costOfRevenue", "grossProfit"]
    if got("pretaxIncome", "taxProvision"):
        after_tax = values["pretaxIncome"] - values["taxProvision"]
        if (fin.annual_basis_matches(values["netIncome"], after_tax)
                and not fin.annual_basis_matches(singles["netIncome"], after_tax)):
            lines += ["pretaxIncome", "taxProvision"]
            if got("operatingIncome", "nonOperating") and abs(
                    values["operatingIncome"] + values["nonOperating"] - values["pretaxIncome"]) <= 2000:
                lines += ["operatingIncome", "nonOperating"]
    return tuple(lines)


def drop_cumulative(pl, mode, rows):
    """
    Repairs one FinMind income statement answer ({season: values}, single-quarter modes) in place, so that quarters and
    annual sums are right → {season: repaired revenue / net income fields} (MOPS figures, not FinMind's).
    """
    repaired = {}
    for year, quarters in by_year(pl).items() if mode in ("quarter", "q4annual") else ():
        stored = {q: {"revenue": row.get("rev"), "netIncome": row.get("ni"), "epsBasic": row.get("eps"), **{line: row.get(line) for line in PL_LINES}}
                  for q, row in quarters.items()}
        for q in sorted(quarters):
            if q == 4 and mode == "q4annual":
                continue
            singles = cumulative_fields(rows, year, q, stored)
            if not singles:
                continue
            for line in cumulative_lines(stored[q], singles):
                quarters[q].pop(line)
            for field, value in singles.items():
                quarters[q]["rev" if field == "revenue" else "ni"] = stored[q][field] = value
            repaired[tw.season_key(year, q)] = tuple(singles)
    return repaired


def mops_disagreements(document, season, rows):
    """Revenue / net income of `season` more than 2% off the MOPS quarter although the earlier quarters agree."""
    year, quarter = tw.parse_season(season)
    periods = {item["end"]: item["values"] for item in fin.read_section((document or {}).get("quarterly"))[0]}
    result = []
    for field in ("revenue", "netIncome"):
        amounts = ytd_amounts(rows, year, quarter, field)
        singles = [periods.get(tw.quarter_end(year, q).isoformat(), {}).get(field) for q in range(1, quarter + 1)]
        if amounts is None or None in singles:
            continue
        now, before = amounts
        if (fin.annual_basis_matches(before, sum(singles[:-1])) and abs(now - before - singles[-1]) > 1000 * quarter
                and not fin.annual_basis_matches(now - before, singles[-1])):
            result.append(field + " differs from MOPS")
    return tuple(result)


def incomplete_stocks(state, listing, out_dir, official_rows=None):
    """{code: missing or doubtful fields} of the fetched stocks whose newest stored quarter needs another fetch."""
    result = {}
    for code, symbol in listing.items():
        _, last, status = state["fetch"].get(code) or (None, None, None)
        if status != "ok" or last is None:
            continue
        loaded, document = fin.load_document(os.path.join(out_dir, symbol + ".json"), symbol)
        missing = (missing_cells(document, last) + mops_disagreements(document, last, (official_rows or {}).get(code, {}))
                   if loaded == "ok" else ())
        if missing:
            result[code] = missing
    return result


def share_bounds(eps, ni):
    """Share counts a cent-rounded EPS allows → (low, high), or None when EPS and net income cannot be paired."""
    if eps is None or not ni or (eps and (eps > 0) != (ni > 0)):
        return None
    size = abs(eps) - 0.005
    return abs(ni) / (abs(eps) + 0.005), abs(ni) / size if size > 1e-9 else float("inf")


def mops_quarter_eps(ytd_eps, ytd_ni, quarter):
    """YTD EPS difference → (EPS, None), or (None, reason) unless one share count explains every report of the year."""
    if quarter == 1:
        return round(ytd_eps[1], 4), None
    bounds = [share_bounds(ytd_eps[q], ytd_ni[q]) for q in range(1, quarter + 1)]
    if None in bounds:
        return None, "share count not verifiable"
    if max(low for low, _ in bounds) / min(high for _, high in bounds) - 1 >= fmo.SHARE_STABLE_MAX:
        return None, "share count changed in the year"
    eps = round(ytd_eps[quarter] - ytd_eps[quarter - 1], 4)
    best = max(range(1, quarter + 1), key=lambda q: abs(ytd_eps[q]))
    if not ytd_eps[best]:
        return None, "share count not verifiable"
    if abs((ytd_ni[quarter] - ytd_ni[quarter - 1]) * ytd_eps[best] / ytd_ni[best] - eps) > MOPS_EPS_TOLERANCE:
        return None, "EPS disagrees with net income"
    return eps, None


def mops_quarter_values(year, quarter, rows, stored, financial=False, splits=()):
    """
    One quarter from official YTD figures → ({field: value}, {field: reason held}) for its null MOPS_FIELDS.
    rows: {season: tw.json entry}; stored: {quarter: values of the same year}. The YTD pair must come from MOPS itself
    and the stored earlier quarters must add up to the earlier one; financial formats never get a revenue.
    """
    values, held = {}, {}
    now, before = rows.get(tw.season_key(year, quarter)), rows.get(tw.season_key(year, quarter - 1)) if quarter > 1 else None

    def singles(field, last):
        found = [stored.get(q, {}).get(field) for q in range(1, last + 1)]
        return None if None in found else sum(found)

    for field, at in MOPS_FIELDS.items():
        if stored[quarter].get(field) is not None:
            continue
        pair = (now,) if quarter == 1 else (now, before)
        if any(entry is None or entry[at] is None for entry in pair):
            held[field] = "no official year-to-date pair"
            continue
        if any(entry[3] & tw.FLAG_OPENAPI for entry in pair):
            held[field] = "provisional OpenAPI figure"
            continue
        if field == "revenue" and (financial or any(tw.kind_of(entry[3]) for entry in pair)):
            held[field] = "financial-format revenue"
            continue
        if quarter > 1:
            total = singles(field, quarter - 1)
            if total is None:
                held[field] = "earlier quarter missing"
                continue
            agrees = (abs(total - before[at]) <= MOPS_EPS_TOLERANCE if field == "epsBasic"
                      else fin.annual_basis_matches(before[at] * 1000, total))
            if not agrees:
                held[field] = "stored quarters disagree with MOPS"
                continue
        if field == "epsBasic":
            if any(date(year, 1, 1) <= day <= tw.quarter_end(year, quarter) for day, _ in splits):
                held[field] = "split in the year"
                continue
            # Net income is only evidence of the share count here: FinMind's singles stand in where MOPS has none.
            ytd_eps, ytd_ni = {}, {}
            for q in range(1, quarter + 1):
                _, ytd_eps[q], income, _ = rows.get(tw.season_key(year, q)) or (None,) * 4
                ytd_ni[q] = income * 1000 if income is not None else singles("netIncome", q)
            value, reason = mops_quarter_eps(ytd_eps, ytd_ni, quarter)
        else:
            value, reason = (now[at] - (before[at] if before else 0)) * 1000, None
            if field == "revenue" and value < 0:
                value, reason = None, "negative revenue"
        if reason:
            held[field] = reason
        else:
            values[field] = fin.clean_value(value)
    return values, held


def cumulative_updates(out_dir, listing, official_rows, financial, now, log=print):
    """Plan the repair of stored cumulative "quarters", and of the years that added them up → {path: document}."""
    updates, cells = {}, Counter()
    for code, symbol in sorted(listing.items()):
        rows = official_rows.get(code)
        path = os.path.join(out_dir, symbol + ".json")
        if not rows or symbol in financial or not os.path.isfile(path):
            continue
        status, document = fin.load_document(path, symbol)
        if status != "ok" or document.get("market") != "TW" or document.get("currency") != "TWD":
            continue
        section = document.get("quarterly") or {}
        ends, columns = section.get("end", []), section.get("values") or {}
        stored = {end: {field: column[i] for field, column in columns.items()} for i, end in enumerate(ends)}
        annual = document.get("annual") or {}
        for i in range(len(ends)):
            season = tw.parse_season(fmo.season_of(ends[i]) or "")
            if (section.get("src") or ["yahoo"] * len(ends))[i] != SRC or not season:
                continue
            year, quarter = season
            of_year = {q: stored.get(tw.quarter_end(year, q).isoformat(), {}) for q in (1, 2, 3, 4)}
            singles = cumulative_fields(rows, year, quarter, of_year)
            if not singles:
                continue
            changes = {**dict.fromkeys(cumulative_lines(stored[ends[i]], singles)), **singles}
            if not isinstance(section.get("fieldSrc"), list) or len(section["fieldSrc"]) != len(ends):
                section["fieldSrc"] = [None] * len(ends)
            origins = {field: origin for field, origin in (section["fieldSrc"][i] or {}).items() if field not in changes}
            section["fieldSrc"][i] = {**origins, **dict.fromkeys(singles, "mops")}
            for field, value in changes.items():
                document.setdefault("sourceCorrections", []).append(
                    {"period": "quarterly", "end": ends[i], "field": field, "old": stored[ends[i]][field], "new": value,
                     "seenAt": now.isoformat(), "source": "MOPS", "reason": gaps.CUMULATIVE_QUARTER})
                columns[field][i] = stored[ends[i]][field] = value
                cells[field] += 1
            for field, value in singles.items():
                before, year_end = document["sourceCorrections"][-1 - list(changes)[::-1].index(field)]["old"], f"{year}-12-31"
                column, quarters = (annual.get("values") or {}).get(field), [
                    stored.get(tw.quarter_end(year, q).isoformat(), {}).get(field) for q in (1, 2, 3, 4)]
                at = annual["end"].index(year_end) if year_end in annual.get("end", []) else None
                if (at is None or not column or None in quarters or column[at] is None
                        or abs(column[at] - (sum(quarters) - value + before)) > 4000):
                    continue
                document["sourceCorrections"].append(
                    {"period": "annual", "end": year_end, "field": field, "old": column[at], "new": sum(quarters),
                     "seenAt": now.isoformat(), "source": "MOPS", "reason": gaps.CUMULATIVE_QUARTER})
                column[at] = sum(quarters)
                cells["annual " + field] += 1
            updates[path] = document
    log(f"Cumulative quarters repaired from MOPS: {json.dumps(dict(cells))} in {len(updates)} files")
    return updates


def mops_quarter_updates(out_dir, listing, official_rows, financial, now, log=print):
    """Plan the MOPS fills of the newest gaps.QUARTERS FinMind quarters → ({path: document}, held rows)."""
    updates, held_rows, reasons, filled = {}, [], Counter(), Counter()
    for code, symbol in sorted(listing.items()):
        rows = official_rows.get(code)
        path = os.path.join(out_dir, symbol + ".json")
        if not rows or not os.path.isfile(path):
            continue
        status, document = fin.load_document(path, symbol)
        if status != "ok" or document.get("market") != "TW" or document.get("currency") != "TWD":
            continue
        section = document.get("quarterly") or {}
        ends = section.get("end", [])
        columns = section.get("values") or {}
        sources = section.get("src") or ["yahoo"] * len(ends)
        stored = {end: {field: columns[field][i] for field in MOPS_FIELDS if field in columns} for i, end in enumerate(ends)}
        corrected = {(row.get("period"), row.get("end"), row.get("field"))
                     for row in document.get("sourceCorrections") or () if isinstance(row, dict)}
        for i in range(max(0, len(ends) - gaps.QUARTERS), len(ends)):
            season = tw.parse_season(fmo.season_of(ends[i]) or "")
            if sources[i] != SRC or not season or tw.quarter_end(*season).isoformat() != ends[i]:
                continue
            year, quarter = season
            of_year = {q: stored.get(tw.quarter_end(year, q).isoformat(), {}) for q in range(1, quarter + 1)}
            values, held = mops_quarter_values(year, quarter, rows, of_year, symbol in financial, growth.split_events(document))
            for field in [field for field in values if ("quarterly", ends[i], field) in corrected]:
                del values[field]
                held[field] = "cell already corrected"
            for field, reason in held.items():
                held_rows.append((symbol, tw.season_key(year, quarter), field, reason))
                reasons[reason] += 1
            if not values:
                continue
            if not isinstance(section.get("fieldSrc"), list) or len(section["fieldSrc"]) != len(ends):
                section["fieldSrc"] = [None] * len(ends)
            section["fieldSrc"][i] = {**(section["fieldSrc"][i] or {}), **dict.fromkeys(values, "mops")}
            audit = document.setdefault("sourceCorrections", [])
            for field, value in values.items():
                columns.setdefault(field, [None] * len(ends))[i] = value
                stored[ends[i]][field] = value
                audit.append({"period": "quarterly", "end": ends[i], "field": field, "old": None, "new": value,
                              "seenAt": now.isoformat(), "source": "MOPS"})
                filled[field] += 1
            issues = (document.get("quality") or {}).get("issues")
            if quarter == 4 and isinstance(issues, list) and "q4-derived" not in issues:
                issues.append("q4-derived")
            updates[path] = document
    log(f"MOPS quarter fills: {json.dumps(dict(filled))} in {len(updates)} files; "
        f"held {json.dumps(dict(reasons), ensure_ascii=False)}")
    return updates, held_rows


def guard_interest(document, previous=None):
    import interest_expense
    interest_expense.protect(document, previous)
    interest_expense.review(document, None, datetime.now(timezone.utc).date().isoformat())


def merge_interest(document, amounts, differences, *, previous=None):
    """Update only the interest column and its field provenance on existing periods."""
    if (document.get("market") != "TW" or document.get("currency") != "TWD"
            or any("financial-sector-format" in record.get("quality", {}).get("issues", [])
                   for record in (document, previous or {}))):
        return False
    before = copy.deepcopy(document) if previous is None else None
    changed = False
    for kind, incoming in amounts.items():
        section = document.get(kind) or {}
        ends = section.get("end", [])
        if not incoming or not ends:
            continue
        prior = (previous or document).get(kind) or {}
        prior_ends = prior.get("end", [])
        prior_rows = prior.get("src") or ["yahoo"] * len(prior_ends)
        prior_fields = prior.get("fieldSrc") or [None] * len(prior_ends)
        protected = set()
        # Retain matching provenance on the shared prefix of old columns.
        for end, row_source, fields in zip(prior_ends, prior_rows, prior_fields, strict=False):
            source = (fields or {}).get(INTEREST_FIELD)
            if row_source in ("mops", "sec") or source in ("mops", "sec"):
                protected.add(end)
        corrections = (previous or document).get("sourceCorrections") or []
        protected.update(entry.get("end") for entry in corrections
                         if isinstance(entry, dict) and entry.get("field") == INTEREST_FIELD and entry.get("period") == kind
                         and str(entry.get("source")).lower() in ("mops", "sec"))
        values = list(section["values"].get(INTEREST_FIELD, [None] * len(ends)))
        sources = list(section.get("fieldSrc") or [None] * len(ends))
        row_sources = section.get("src") or ["yahoo"] * len(ends)
        yahoo_backfill = section.get("yahooAnnualBackfill")
        section_changed = False
        # Only periods that already have fiscal-year labels can add FinMind interest.
        for index, (end, year) in enumerate(zip(ends, section["fy"], strict=False)):
            if end in protected:
                continue
            key = year if kind == "annual" else (year, section["fq"][index])
            value = incoming.get(key)
            if value is None:
                continue
            fields = sources[index] or {}
            origin = fields.get(INTEREST_FIELD)
            if row_sources[index] in ("mops", "sec") or origin in ("mops", "sec"):
                continue
            old = values[index]
            if old is not None and origin in (None, "yahoo"):
                # Before this rule, unlabelled TW interest values were Yahoo supplements.
                differences["compared"] += 1
                differences["over_10pct"] += abs(old - value) > abs(old) * .10
            if old == value and origin == SRC:
                continue
            values[index] = value
            sources[index] = {**fields, INTEREST_FIELD: SRC}
            if yahoo_backfill and yahoo_backfill[index] and INTEREST_FIELD in yahoo_backfill[index]:
                remaining = dict(yahoo_backfill[index])
                del remaining[INTEREST_FIELD]
                yahoo_backfill[index] = remaining or None
            section_changed = True
        if section_changed:
            section["values"][INTEREST_FIELD] = values
            section["fieldSrc"] = sources
            changed = True
    if changed:
        guard_interest(document, previous)
        if document == before:
            return False
    return changed


def write_interest(out_dir, symbol, amounts, differences):
    path = os.path.join(out_dir, symbol + ".json")
    status, document = fin.load_document(path, symbol)
    if status != "ok":
        return status
    if not merge_interest(document, amounts, differences):
        return "unchanged"
    write_atomic(path, document)
    return "written"


def merge_historical_section(section, incoming, kind, protected):
    """Fill historical cells while retaining stored dates, labels and explicit null columns."""
    periods, extras = fin.read_section(section)
    by_end = {item["end"]: item for item in periods}
    changed = False
    for candidate in incoming:
        end = candidate["end"]
        if not START_DATE <= end <= fmo.HISTORY_END_DATE:
            continue
        item = by_end.get(end)
        if item is None:
            if any(abs(fin.days_between(end, other)) <= fin.SAME_PERIOD_DAYS for other in by_end):
                continue
            item = fin.period(end, {}, SRC)
        origins = candidate["extra"].get("fieldSrc") or {}
        for field, value in candidate["values"].items():
            if value is None or field in item["values"] or (kind, end, field) in protected:
                continue
            item["values"][field] = value
            source = origins.get(field, SRC)
            if item["src"] != source or field == INTEREST_FIELD:
                item["extra"]["fieldSrc"] = {**(item["extra"].get("fieldSrc") or {}), field: source}
            changed = True
        if item["values"]:
            by_end[end] = item
    if not changed:
        return section
    section = section or {}
    ends = section.get("end", [])
    # Keep the computed fallback for periods without a full historical label.
    labels = dict(zip(ends, zip(section.get("fy", []), section.get("fq", [None] * len(ends)), strict=False), strict=False))
    for end, item in by_end.items():
        item["fy"], item["fq"] = labels.get(end, fin.fiscal_quarter(end, 12))
    result = fin.write_section([by_end[end] for end in sorted(by_end)], extras, kind == "quarterly")
    for field in section.get("values", {}):
        result["values"].setdefault(field, [None] * len(by_end))
    return result


def write_history(out_dir, symbol, parsed, modes, official, now, include_interest):
    """Install only 2013–2014 periods. An existing value or correction takes precedence."""
    history = {name: {key: value for key, value in parsed[name].items() if fmo.historical_season(key)}
               for name in DATASETS}
    annual, quarterly, flags = derive(history, modes, official)
    annual, quarterly = periods_of(annual, quarterly)
    if not annual and not quarterly:
        return "unchanged"
    path = os.path.join(out_dir, symbol + ".json")
    status, previous = fin.load_document(path, symbol)
    if status == "corrupt":
        return status
    interest = interest_periods(history["cf"]) if include_interest else None
    if status == "missing":
        return write_stock(out_dir, symbol, annual, quarterly, flags, now, now.date(), interest=interest)
    if previous.get("currency") != "TWD" or previous.get("market") != "TW":
        return "unchanged"
    protected = {(item.get("period"), item.get("end"), item.get("field"))
                 for item in previous.get("sourceCorrections") or () if isinstance(item, dict)}
    document = copy.deepcopy(previous)
    for kind, items in (("annual", annual), ("quarterly", quarterly)):
        for item in items:
            year, quarter = fin.fiscal_quarter(item["end"], 12)
            key = year if kind == "annual" else (year, quarter)
            if interest and key in interest[kind]:
                item["values"][INTEREST_FIELD] = interest[kind][key]
            if kind == "annual" and key in official and item["values"].get("epsBasic") is not None:
                item["extra"]["fieldSrc"] = {"epsBasic": "mops"}
        section = merge_historical_section(previous.get(kind), items, kind, protected)
        if section is not None:
            document[kind] = section
    guard_interest(document, previous)
    if document == previous:
        return "unchanged"
    write_atomic(path, document)
    return "written"


def write_stock(out_dir, symbol, annual, quarterly, flags, now, today, *, interest=None, differences=None):
    """Merges the FinMind periods into the stock's file (Yahoo periods fill nulls and newer quarters) and writes it
    when the content changed → 'written' | 'unchanged' | 'corrupt' (a file that cannot be read is never touched)."""
    today_iso = today.isoformat()
    annual, quarterly = copy.deepcopy(annual), copy.deepcopy(quarterly)
    path = os.path.join(out_dir, symbol + ".json")
    status, stored = fin.load_document(path, symbol)
    if status == "corrupt":
        return "corrupt"
    previous = stored if status == "ok" else None
    sections = fin.read_sections(previous) if previous is not None else None
    others_a = [p for p in sections["annual"] if p["src"] == "yahoo"] if sections else []
    others_q = [p for p in sections["quarterly"] if p["src"] == "yahoo"] if sections else []
    # Stored FinMind periods the new answer does not contain stay (a period is never dropped for lack of an answer)
    new_a_ends, new_q_ends = {p["end"] for p in annual}, {p["end"] for p in quarterly}
    kept_a = [p for p in sections["annual"] if p["src"] == SRC and p["end"] not in new_a_ends] if sections else []
    kept_q = [p for p in sections["quarterly"] if p["src"] == SRC and p["end"] not in new_q_ends] if sections else []
    explicit_nulls = {
        frequency: {(p["end"], field) for p in items for field, value in p["values"].items() if value is None}
        for frequency, items in (("annual", annual), ("quarterly", quarterly))
    }
    # Only genuinely absent fields may retain a previous fill. A deliberately
    # produced source value (including null or negative net revenue) is authoritative.
    for items, stored_periods in ((annual, sections["annual"] if sections else []),
                                  (quarterly, sections["quarterly"] if sections else [])):
        stored_by_end = {p["end"]: p for p in stored_periods if p["src"] == SRC}
        for item in items:
            stored = stored_by_end.get(item["end"])
            if stored is not None:
                if stored["extra"].get("fieldSrc"):
                    sources = dict(stored["extra"]["fieldSrc"])
                    for field in sources:
                        if field in item["values"]:
                            sources[field] = SRC
                    item["extra"]["fieldSrc"] = sources
                if stored["extra"].get("yahooAnnualBackfill"):
                    sources = dict(stored["extra"].get("fieldSrc") or {})
                    item["extra"]["yahooAnnualBackfill"] = dict(stored["extra"]["yahooAnnualBackfill"])
                    for field in sources:
                        if field in item["values"]:
                            sources[field] = SRC
                            item["extra"]["yahooAnnualBackfill"].pop(field, None)
                    item["extra"]["fieldSrc"] = sources
                for field, value in stored["values"].items():
                    if field not in item["values"] and value is not None:
                        item["values"][field] = value
    base_a = sorted(annual + kept_a, key=lambda item: item["end"])
    base_q = sorted(quarterly + kept_q, key=lambda item: item["end"])
    renamed = {"annual": {}, "quarterly": {}}
    filled = []
    annual_m, revised_a = fin.merge_section(base_a, others_a, "annual", today_iso, renamed["annual"], filled)
    quarterly_m, revised_q = fin.merge_section(base_q, others_q, "quarterly", today_iso, renamed["quarterly"], filled)
    # Financial statements are permanent records. Generic rolling-window merge
    # limits must not remove an older stored reporting period.
    if sections:
        for frequency, items in (("annual", annual_m), ("quarterly", quarterly_m)):
            ends = {item['end'] for item in items}
            items.extend(item for item in sections[frequency] if item['end'] not in ends)
            items.sort(key=lambda item: item['end'])
    for frequency, items in (("annual", annual_m), ("quarterly", quarterly_m)):
        prior = {item["end"]: item for item in sections[frequency]} if sections else {}
        for item in items:
            for end, field in explicit_nulls[frequency]:
                if item["end"] == end:
                    item["values"][field] = None
            stored_period = prior.get(item["end"])
            if stored_period is None:
                continue
            stored_sources = stored_period["extra"].get("fieldSrc") or {}
            if stored_period["src"] == "mops" and item["src"] == SRC:
                for field, value in stored_period["values"].items():
                    if field not in item["values"]:
                        item["values"][field] = value
                        if stored_sources.get(field) in fin.SOURCE_VALUES:
                            item["extra"]["fieldSrc"] = {**(item["extra"].get("fieldSrc") or {}),
                                                         field: stored_sources[field]}
            mops_values = {field: value for field, value in stored_period["values"].items()
                           if stored_sources.get(field, stored_period["src"]) == "mops"}
            original_revenue = stored_period["extra"].get("insuranceRevenueProof")
            if (frequency == "quarterly" and isinstance(original_revenue, dict)
                    and original_revenue.get("end") == item["end"]
                    and original_revenue.get("value") is not None
                    and original_revenue["value"] == mops_values.get("revenue")):
                # A later FinMind read must retain not just the 41101 amount but
                # the original filing/column that documents its IFRS 17 basis.
                item["extra"]["insuranceRevenueProof"] = copy.deepcopy(original_revenue)
                if stored_period["extra"].get("yearBasis"):
                    item["extra"]["yearBasis"] = dict(stored_period["extra"]["yearBasis"])
            if mops_values:
                item["values"].update(mops_values)
                if item["src"] != "mops":
                    item["extra"]["fieldSrc"] = {**(item["extra"].get("fieldSrc") or {}),
                                                 **dict.fromkeys(mops_values, "mops")}
            if interest is not None and INTEREST_FIELD in stored_period["values"]:
                source = stored_sources.get(INTEREST_FIELD)
                if stored_period["src"] in ("sec", "mops") or source in ("sec", "mops", SRC):
                    item["values"][INTEREST_FIELD] = stored_period["values"][INTEREST_FIELD]
                    item["extra"]["fieldSrc"] = {**(item["extra"].get("fieldSrc") or {}),
                                                 INTEREST_FIELD: source or stored_period["src"]}
    for item in annual_m:
        item["fy"] = fin.fiscal_year(item["end"])
    for item in quarterly_m:
        item["fy"], item["fq"] = fin.fiscal_quarter(item["end"], 12)
    revisions = fin.merge_revisions(sections["revisions"] if sections else [], revised_a + revised_q,
                                    annual_m, quarterly_m, renamed)
    flags = set(flags)
    flags.update(revision["kind"] for revision in revisions)
    # FinMind EPS are as published, never split-adjusted: the flag is not carried over from the Yahoo-era file
    adjusted = fin.split_adjusted(False, bool(sections and sections["adjusted"]), annual_m + quarterly_m)
    if adjusted:
        flags.add("split-adjusted")
    label = fin.source_label(annual_m + quarterly_m, filled)
    if previous is not None and previous.get("source") == fin.SOURCE_FINMIND_MIXED and label == fin.SOURCE_FINMIND:
        label = fin.SOURCE_FINMIND_MIXED                 # Yahoo values filled in an earlier run are still in the file
    grade = fin.quality(annual_m, quarterly_m, flags, foreign=False)
    grade["issues"] += [code for code in fin.FINMIND_ISSUES if code in flags and code not in grade["issues"]]
    if revisions:
        grade["revisions"] = revisions
    fin.preserve_backfill_quality(previous, grade, annual_m)
    document = {
        "version": fin.VERSION, "symbol": symbol, "market": "TW", "currency": "TWD", "foreignReporter": False,
        "generatedAt": now.isoformat().replace("+00:00", "Z"), "checkedAt": today_iso,
        "source": label, "fyEndMonth": 12,
        "annual": fin.write_section(annual_m, sections["extras"]["annual"] if sections else {}, False),
        "quarterly": fin.write_section(quarterly_m, sections["extras"]["quarterly"] if sections else {}, True),
        "split": {"adjusted": adjusted, "events": sections["events"] if sections else []},
        "quality": grade,
    }
    if sections:
        for name, value in sections["other"].items():
            document.setdefault(name, value)
    if interest is None or not merge_interest(document, interest, differences if differences is not None else Counter(),
                                              previous=previous):
        guard_interest(document, previous)
    audited_eps.preserve(previous, document, symbol)
    if previous is not None:
        audit = list(previous.get('sourceCorrections', []))
        for frequency in ('annual', 'quarterly'):
            old = previous.get(frequency, {})
            new = document.get(frequency, {})
            positions = {end:i for i,end in enumerate(old.get('end', []))}
            for i,end in enumerate(new.get('end', [])):
                if end not in positions:
                    continue
                for field in set(old.get('values', {})) | set(new.get('values', {})):
                    before = old.get('values', {}).get(field, [None]*len(positions))[positions[end]]
                    after = new.get('values', {}).get(field, [None]*len(new.get('end', [])))[i]
                    if before != after:
                        audit.append(dict(period=frequency,end=end,field=field,old=before,new=after,
                                          seenAt=now.isoformat(),source='FinMind'))
        if audit:
            document['sourceCorrections'] = audit
    if previous is not None and fin.same_content(previous, document):
        return "unchanged"                       # checkedAt keeps the last day the content changed
    write_atomic(path, document)
    return "written"


# ---------------------------------------------------------------------------------------------
# State and plan
# ---------------------------------------------------------------------------------------------
def empty_state():
    return {"modes": {"pl": None, "cf": None, "evidence": {}}, "fetch": {}, "types": {},
            "interestRules": {}, "historyStart": {},
            "gaps": {}, "gapsSince": None, "gapsCheckedOn": None, "mopsPages": {}}


def load_state(document):
    if document is None:
        return empty_state()
    if not isinstance(document, dict) or document.get("version") != VERSION:
        raise StoreError("not a version-1 tw-financials-finmind.json")
    modes = document.get("modes") if isinstance(document.get("modes"), dict) else {}
    fetch = document.get("fetch") if isinstance(document.get("fetch"), dict) else {}
    types = document.get("types") if isinstance(document.get("types"), dict) else {}
    interest_rules = document.get("interestRules")
    checked = {}
    for code, info in fetch.items():
        if isinstance(info, list) and len(info) == 3 and growth.parse_day(info[0]) and info[2] in ("ok", "empty"):
            checked[code] = [info[0], info[1] if tw.parse_season(info[1]) else None, info[2]]
    return {
        "modes": {"pl": modes.get("pl") if modes.get("pl") in fmo.MODES else None,
                  "cf": modes.get("cf") if modes.get("cf") in fmo.MODES else None,
                  "evidence": modes.get("evidence") if isinstance(modes.get("evidence"), dict) else {}},
        "fetch": checked,
        "types": {str(dataset): dict(pairs) for dataset, pairs in types.items() if isinstance(pairs, dict)},
        "interestRules": {code: version for code, version in interest_rules.items()
                          if code in checked and type(version) is int and version > 0}
                         if isinstance(interest_rules, dict) else {},
        "historyStart": fmo.history_starts(document, checked),
        "gaps": document.get("gaps") if isinstance(document.get("gaps"), dict) else {},
        "gapsSince": document.get("gapsSince") if growth.parse_day(document.get("gapsSince")) else None,
        "gapsCheckedOn": document.get("gapsCheckedOn") if growth.parse_day(document.get("gapsCheckedOn")) else None,
        "mopsPages": document.get("mopsPages") if isinstance(document.get("mopsPages"), dict) else {},
    }


def dump_state(state, now):
    return {
        "version": VERSION, "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "source": "FinMind TaiwanStockFinancialStatements / TaiwanStockBalanceSheet / TaiwanStockCashFlowsStatement "
                  "（資料源自公開資訊觀測站）",
        "start": START_DATE, "modes": state["modes"],
        "fetch": {code: state["fetch"][code] for code in sorted(state["fetch"])},
        "types": {dataset: state["types"][dataset] for dataset in sorted(state["types"])},
        "interestRules": dict(sorted(state.get("interestRules", {}).items())),
        "historyStart": dict(sorted(state.get("historyStart", {}).items())),
        **{name: state[name] for name in ("gapsSince", "gapsCheckedOn", "gaps", "mopsPages") if state.get(name)},
    }


def plan(state, codes, today, forced=(), incomplete=(), settled=()):
    """[(code, reason)] for this run, most needed first: never fetched, behind the due quarter, filing window,
    a quarter incomplete (incomplete_stocks, gaps.open_codes), empty, settled gaps."""
    if forced:
        # --tickers: exactly those stocks (full history again), nothing else
        return [(code, "forced" if code in state["fetch"] else "new") for code in codes if code in forced]
    target, window = fmo.due_season(today), fmo.open_season(today)
    missing, behind, waiting, partial, older, empty, slow = [], [], [], [], [], [], []
    for code in codes:
        info = state["fetch"].get(code)
        if code in forced or info is None:
            missing.append((code, "forced" if info is not None else "new"))
            continue
        checked_day, last, status = info
        checked = growth.parse_day(checked_day) or date(1970, 1, 1)
        age = (today - checked).days
        if status != "ok" or last is None:
            if age >= fmo.SLOW_RECHECK_DAYS:
                empty.append((checked_day, code, "empty"))
            continue
        gap = fmo.season_number(target) - fmo.season_number(last)
        if gap > 0:
            if checked < fmo.due_date(target) or age >= (fmo.RECHECK_DAYS if gap == 1 else fmo.SLOW_RECHECK_DAYS):
                behind.append((checked_day, code, f"behind {target}"))
        elif fmo.season_number(window) > fmo.season_number(last) and age >= fmo.RECHECK_DAYS:
            waiting.append((checked_day, code, f"filing window {window}"))
        elif code in incomplete:
            recent = today < fmo.due_date(last) + timedelta(days=fmo.SLOW_RECHECK_DAYS)
            if age >= (fmo.RECHECK_DAYS if recent else fmo.SLOW_RECHECK_DAYS):
                if incomplete[code] == OLDER_GAP:
                    older.append((checked_day, code, "incomplete history"))
                else:
                    partial.append((checked_day, code, f"incomplete {last}"))
        elif code in settled and age >= gaps.SETTLED_DAYS:
            slow.append((checked_day, code, "settled gap"))
    ordered = [(code, reason) for group in (behind, waiting, partial, older, empty, slow) for _, code, reason in sorted(group)]
    return missing + ordered


# --only-after-backfill: the daily run starts once this share of the listed stocks has been fetched
BACKFILL_SHARE = 0.95


def tw_listing(universe):
    """{code: symbol} of the Taiwan rows of universe.json (.TW / .TWO)."""
    result = {}
    for symbol, _ in fin.universe_rows(universe, "TW"):
        if isinstance(symbol, str) and symbol.upper().endswith(fin.TW_SUFFIXES):
            symbol = symbol.upper()
            if not fin.is_tw_etf(symbol):
                result.setdefault(symbol.rsplit(".", 1)[0], symbol)
    return result


def financial_industry_symbols(universe):
    """Taiwan industry membership used by the existing financial-sector rebuild."""
    fields = universe.get("fields", [])
    if "industry" not in fields:
        return set()
    index = fields.index("industry")
    return {row[0] for row in universe["markets"]["TW"]["rows"] if len(row) > index
            and any(term in str(row[index] or "") for term in ("金融", "保險", "證券"))}


def financial_sector_exclusions(universe, report_dir, out_dir, listing):
    symbols = financial_industry_symbols(universe)
    receipt_path = Path(report_dir) / FINANCIAL_CORRECTIONS
    if receipt_path.exists():
        receipt = read_json(receipt_path)
        if not isinstance(receipt, dict) or not isinstance(receipt.get("entries"), list):
            raise StoreError(f"unreadable {FINANCIAL_CORRECTIONS}")
        for run in (receipt, *receipt.get("previousRuns", [])):
            for group in ("entries", "changes"):
                symbols.update(row["symbol"] for row in run.get(group, []))
    for symbol in listing.values():
        document = read_json(os.path.join(out_dir, symbol + ".json")) or {}
        if "financial-sector-format" in document.get("quality", {}).get("issues", []):
            symbols.add(symbol)
    return symbols


def interest_plan(state, listing, out_dir, exclusions, daily):
    """Only previously fetched, eligible stocks with stale cash-flow rules."""
    selected = {code for code, _ in daily}
    pending = [
        code for code, symbol in listing.items()
        if code in state["fetch"] and code not in selected and symbol not in exclusions
        and state["interestRules"].get(code, 0) < RULES_VERSION
        and os.path.isfile(os.path.join(out_dir, symbol + ".json"))
    ]
    return sorted(pending, key=lambda code: (state["fetch"][code][0], code))


def interest_backfill_pending(report_dir, universe):
    """The growth history step waits for the same #411 backlog as the statement step."""
    saved = read_json(os.path.join(report_dir, "fundamentals", STATE_FILE))
    if saved is None:
        return True
    out_dir = os.path.join(report_dir, "financials")
    listing = tw_listing(universe)
    try:
        state = load_state(saved)
        exclusions = financial_sector_exclusions(universe, report_dir, out_dir, listing)
    except (StoreError, KeyError, TypeError, AttributeError):
        return True
    return bool(interest_plan(state, listing, out_dir, exclusions, ()))


def status_line(state, listing):
    fetched = sum(1 for code in listing if code in state["fetch"])
    remaining = len(listing) - fetched
    return (f"FinMind statements {'DONE' if not remaining else 'NOT DONE'}: {fetched}/{len(listing)} stocks fetched"
            + (f", {remaining} left: run the same command again" if remaining else ""))


# ---------------------------------------------------------------------------------------------
# Probe / dry run
# ---------------------------------------------------------------------------------------------
def probe(codes, http, token, sleep, clock, log):
    """Every type / origin_name of the three datasets for these stocks, with the field each maps to. Writes nothing."""
    counter = {"requests": 0, "limit": None}
    interval = request_interval(token)
    rows_of = {name: {} for name in DATASETS}
    for code in codes:
        for name, dataset in DATASETS.items():
            if counter["requests"]:
                sleep(interval)
            rows_of[name][code] = fetch_rows(http, dataset, code, START_DATE, token, sleep, log, counter)
    for name, dataset in DATASETS.items():
        pairs, rows_total = Counter(), 0
        for rows in rows_of[name].values():
            rows_total += len(rows)
            for row in rows:
                if isinstance(row, dict):
                    pairs[(str(row.get("type") or ""), str(row.get("origin_name") or ""))] += 1
        log(f"[{name}] {dataset}: {rows_total} rows for {', '.join(codes)}, {len(pairs)} type / origin_name pairs")
        log("  type | origin_name | rows | maps to (field: rule rank)")
        for (type_name, origin), count in sorted(pairs.items(), key=lambda item: (-item[1], item[0])):
            mapped = [f"{field}({rank})" for field, rank in hits_of(name, type_name, origin)]
            mapped += [f"{field}(core)" for field in core_of(name, type_name, origin)]
            log(f"  {type_name} | {origin} | {count} | {', '.join(mapped) or '— (not used)'}")
    first = codes[0]
    stock = parse_stock(first, {name: rows_of[name][first] for name in DATASETS})
    for key in sorted(stock["pl"], key=tw.parse_season)[-2:]:
        log(f"sample {first} {key} income statement: " + json.dumps(stock["pl"][key], ensure_ascii=False))
    for key in sorted(stock["bs"], key=tw.parse_season)[-1:]:
        log(f"sample {first} {key} balance sheet: " + json.dumps(stock["bs"][key], ensure_ascii=False))
    for key in sorted(stock["cf"], key=tw.parse_season)[-1:]:
        log(f"sample {first} {key} cash flow (cumulative as published): " + json.dumps(stock["cf"][key], ensure_ascii=False))
    log(f"probe requests: {counter['requests']} (3 per stock); nothing written")
    return 0


def dry_run(state, listing, codes, today, token, log, forced=(), incomplete=(), settled=()):
    chosen = plan(state, codes, today, forced, incomplete, settled)
    requests = 3 * len(chosen)
    rate = HOURLY_LIMIT[bool(token)]
    log(f"dry run (offline): {len(listing)} listed stocks, {len(chosen)} to fetch now "
        f"({Counter(reason.split(' ')[0] for _, reason in chosen)}), {requests} requests; "
        f"about {requests / rate:.1f} h at {rate} requests per hour ({'with' if token else 'without'} token)")
    full = 3 * len(listing)
    log(f"full backfill: {len(listing)} stocks x 3 = {full} requests, about {full / HOURLY_LIMIT[True]:.1f} h at "
        f"{HOURLY_LIMIT[True]} per hour with a token, {full / HOURLY_LIMIT[False]:.1f} h at {HOURLY_LIMIT[False]} per hour without")
    log(f"verdicts: income statement {state['modes']['pl']}, cash flow {state['modes']['cf']} "
        f"({'known' if state['modes']['pl'] and state['modes']['cf'] else 'undecided: the first run decides them'})")
    log("first stocks: " + ", ".join(code for code, _ in chosen[:12]))
    log(status_line(state, listing))
    return 0


# ---------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------
def repair_gaps(args, state, listing, out_dir, report_dir, financial, now, log, *, write=True, mops_http=None, deadline=None,
                sleep=time.sleep, clock=time.monotonic):
    """The offline MOPS fills, the MOPS balance sheet / cash flow reports (--mops-statements) and the gap record."""
    today = now.date()
    official = read_json(os.path.join(report_dir, "fundamentals", growth.TW_FILE))
    rows = mops_rows(official)
    updates, held_rows = mops_quarter_updates(out_dir, listing, rows, financial, now, log)
    documents = gaps.load_documents(listing, out_dir)
    documents.update({code: (symbol, updates[path]) for code, symbol in listing.items()
                      if (path := os.path.join(out_dir, symbol + ".json")) in updates})
    changed = {code for code, symbol in listing.items() if os.path.join(out_dir, symbol + ".json") in updates}
    state["gapsSince"] = state["gapsSince"] or today.isoformat()
    evidence = gaps.Evidence(official, read_json(os.path.join(report_dir, "fundamentals", "tw-mops-backfill.json")),
                             state, today)
    def disagreements():
        return {(code, season, text.split(" ")[0]) for code, (_, document) in documents.items()
                for season in sorted(gaps.quarters_of(document)[0])[-gaps.QUARTERS:]
                for text in mops_disagreements(document, season, rows.get(code, {}))}

    monthly = read_json(os.path.join(report_dir, "tw-monthly-revenue.json"))
    changed |= gaps.restore_revenue(documents, monthly, now, log)
    replaced, waiting = gaps.replace_disagreements(documents, evidence, financial, disagreements(), now, log, monthly)
    eps_changed, eps_held = gaps.correct_eps(documents, evidence, mops_quarter_eps, MOPS_EPS_TOLERANCE, now, log)
    changed |= replaced | eps_changed | gaps.annual_updates(documents, evidence, financial, now, log)
    changed |= gaps.fourth_quarter_updates(documents, now, log)
    online = write and getattr(args, "mops_statements", False)
    read = reconciliation.reports((mops_http or tw.Http()) if online else None,
                                  getattr(args, "comparative_dir", None) if not write else None, deadline, sleep, clock)
    # Reserve at most one of the existing four original-report reads for an
    # insurer, rather than starving all insurers behind open reconciliations.
    insurance_budget = 1

    def read_insurance(*values, **kwargs):
        nonlocal insurance_budget
        if online:
            if not insurance_budget:
                raise ValueError("insurance source budget exhausted")
            insurance_budget -= 1
        return read(*values, **kwargs)

    insurance_changed, insurance_held = insurance.fill(
        documents, read_insurance if online or getattr(args, "comparative_dir", None) else None, today,
        insurance.load_receipts()["taiwan"])
    changed |= insurance_changed
    # Share the remaining MOPS budget and allow fully offline reconciliation.
    changed |= reconciliation.reconcile(documents, evidence, financial, read, now, log)
    revenue_changed, revenue_counts, _ = revenue_review.review(
        documents, monthly, revenue_review.load_receipts(), today.isoformat(),
        read=read if online or getattr(args, "comparative_dir", None) else None)
    changed |= revenue_changed
    log(f"Taiwan monthly-vs-quarterly revenue: {dict(revenue_counts)}")
    scan = gaps.Scan(documents, evidence, state["mopsPages"])
    if write and getattr(args, "mops_statements", False) and scan():
        try:
            store = tw.load_store(official)
        except tw.StoreError:
            store = None
        gaps.read_pages(state["mopsPages"], scan, mops_http or tw.Http(), hits_of, store, today, deadline, sleep, clock, log)
    filled, refused = gaps.official_updates(documents, scan, state["mopsPages"], now, log)
    for code in sorted(changed | filled) if write else ():
        write_atomic(os.path.join(out_dir, listing[code] + ".json"), documents[code][1])
    codes = {symbol: code for code, symbol in listing.items()}
    held = {(codes[symbol], season, field): gaps.HELD[reason] for symbol, season, field, reason in held_rows
            if reason in gaps.HELD}
    state["mopsPages"] = gaps.prune_pages(state["mopsPages"], scan)
    found = gaps.classify(documents, evidence, {**held, **refused, **waiting, **eps_held, **insurance_held},
                          disagreements() | set(eps_held), scan=scan)
    # --tickers runs look at some stocks only; the others keep their record while they are in the listing.
    state["gaps"] = {**{code: row for code, row in state["gaps"].items() if code in state["fetch"] and code not in listing},
                     **found}
    if not args.tickers:
        state["gapsCheckedOn"] = today.isoformat()      # a quiet day changes nothing else in the file
    log(f"Statement gaps: {json.dumps(gaps.summary(found))} in {len(found)} stocks; MOPS report pages needed: "
        f"{json.dumps(sorted({key for keys in scan().values() for key in keys}))}")


def run(args, http=None, now=None, sleep=time.sleep, clock=time.monotonic, log=print, token=None, mops_http=None):
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    today = now.date()
    report_dir = args.report_dir
    out_dir = args.out_dir or os.path.join(report_dir, "financials")
    official_dry_run = getattr(args, "official_eps_dry_run", False)
    official, official_annual, official_rows = None, {}, {}
    if official_dry_run or not (args.dry_run or args.probe):
        official = read_json(os.path.join(report_dir, "fundamentals", growth.TW_FILE))
        official_annual = fmo.official_annual_eps(official)
        official_rows = mops_rows(official)
        if official_dry_run and not official_annual:
            log("::error::no official annual EPS in fundamentals/tw.json")
            return 1
        try:
            updates = official_eps_updates(out_dir, official_annual, now, log, official_rows)
        except OfficialEpsMismatch as error:
            log(f"::error::{error}")
            return 1
        if official_dry_run:
            return 0
        for path, document in updates.items():
            write_atomic(os.fspath(path), document)
    state_path = os.path.join(report_dir, "fundamentals", STATE_FILE)
    universe = read_json(os.path.join(report_dir, "universe.json"))
    listing = tw_listing(universe)
    if not listing:
        log("::error::no Taiwan stocks: universe.json missing or empty")
        return 1
    previous = read_json(state_path)
    if previous is None and os.path.exists(state_path):
        log(f"::error::{state_path} exists but cannot be read; not touched (fix or delete it)")
        return 1
    try:
        state = load_state(previous)
    except StoreError as error:
        log(f"::error::{state_path}: {error}; not touched (fix or delete it)")
        return 1
    token = token if token is not None else (os.environ.get("FINMIND_TOKEN") or "").strip() or None
    if official is None:
        official_rows = mops_rows(read_json(os.path.join(report_dir, "fundamentals", growth.TW_FILE)))
    if args.dry_run:
        forced = set(args.tickers or ())
        unknown = sorted(forced - set(listing))
        if unknown:
            log(f"::warning::not in universe.json, skipped: {unknown}")
        exclusions = financial_sector_exclusions(universe, report_dir, out_dir, listing)
        repair_gaps(args, state, listing, out_dir, report_dir, exclusions, now, log, write=False)
        return dry_run(state, listing, sorted(listing), today, token, log, forced & set(listing),
                       {**dict.fromkeys(gaps.open_codes(state["gaps"]), OLDER_GAP),
                        **incomplete_stocks(state, listing, out_dir, official_rows)}, state["gaps"])
    if args.probe:
        codes = [code for code in args.probe if code]
        try:
            return probe(codes, http or Http(), token, sleep, clock, log)
        except (AuthError, RateLimited, LimitReached, FinMindError) as error:
            log(f"::error::probe stopped: {error}")
            return 1

    # Fixed issuer receipts require no FinMind request or quota, and work even
    # when the existing daily fetch waits for completion of its initial backlog.
    requested = set(args.tickers or ())
    available = set(listing)
    selected = {listing[code] for code in (requested & available if requested else available)}
    outcomes_by_period = {}
    for symbol, document, _ in audited_eps.replay(Path(out_dir), now, selected, outcomes_by_period):
        if document is not None:
            write_atomic(os.path.join(out_dir, symbol + ".json"), document)
    for suffix, frequency in ((False, "quarterly"), (True, "annual")):
        receipts = Counter(result for key, result in outcomes_by_period.items() if key.endswith("FY") == suffix)
        if receipts:
            log(f"Reviewed Taiwan issuer {frequency} EPS: " + json.dumps(receipts, ensure_ascii=False)
                + f" ({2 * receipts['filled']} cells)")

    if getattr(args, "only_after_backfill", False):
        fetched = sum(1 for code in listing if code in state["fetch"])
        if fetched < BACKFILL_SHARE * len(listing):
            log(f"::notice::FinMind statements: backfill not finished ({fetched}/{len(listing)} stocks fetched); "
                "the daily run waits for it (run the script by hand without --only-after-backfill)")
            return 0
    try:
        exclusions = financial_sector_exclusions(universe, report_dir, out_dir, listing)
    except (StoreError, KeyError, TypeError, AttributeError) as error:
        log(f"::error::financial-sector exclusions could not be read: {error}")
        return 1
    codes = sorted(listing)
    forced = set(args.tickers or ())
    unknown = [code for code in sorted(forced) if code not in listing]
    if unknown:
        log(f"::warning::not in universe.json, skipped: {unknown}")
    chosen_listing = {code: symbol for code, symbol in listing.items() if not forced or code in forced}
    for path, document in cumulative_updates(out_dir, chosen_listing, official_rows, exclusions, now, log).items():
        write_atomic(path, document)
    incomplete = {} if args.tickers else {**dict.fromkeys(gaps.open_codes(state["gaps"]), OLDER_GAP),
                                          **incomplete_stocks(state, listing, out_dir, official_rows)}
    daily = plan(state, codes, today, forced & set(listing), incomplete, state["gaps"])
    backlog = interest_plan(state, listing, out_dir, exclusions, daily) if not args.tickers else []
    history = []
    if (not args.tickers and state["modes"]["pl"] and state["modes"]["cf"]
            and not interest_plan(state, listing, out_dir, exclusions, ())):
        history = fmo.history_due(state["fetch"], state["historyStart"], set(listing) - {code for code, _ in daily})
    chosen = daily + [(code, "interest CF rules") for code in backlog] + [(code, "history") for code in history]
    interval = request_interval(token)
    log(f"FinMind statements plan: {len(daily)} daily stocks (3 requests each), {len(backlog)} interest CF stocks "
        f"(1 request each), {len(history)} historical stocks (3 requests each), "
        f"{'with' if token else 'without'} token, one request every {interval:.1f}s, "
        f"budget {args.budget:.0f}s; verdicts: income statement {state['modes']['pl']}, cash flow {state['modes']['cf']}")
    counter = {"requests": 0, "limit": args.limit}
    official_deadline = clock() + args.budget
    # The gaps of the last run show whether the MOPS reports are needed: FinMind leaves them their time.
    official_due = getattr(args, "mops_statements", False) and gaps.open_codes(state["gaps"], ("mops-unread",))
    # Leave time for a pair of company reports even if no balance/cash-flow gaps were open.
    reserve = gaps.MOPS_BUDGET if official_due else (60 if getattr(args, "mops_statements", False) else 0)
    deadline = official_deadline - min(reserve, args.budget / 4)
    http = http or BudgetHttp(deadline, clock)
    next_at = clock()
    outcomes, held, unmatched = Counter(), [], Counter()
    differences = Counter()
    types_seen = {name: Counter() for name in DATASETS}
    done = errors = consecutive = 0
    stopped, paused, refused = None, False, False
    saved_body = json.dumps({key: value for key, value in dump_state(state, now).items() if key != "generatedAt"},
                            ensure_ascii=False, sort_keys=True)

    def save():
        nonlocal saved_body
        document = dump_state(state, now)
        body = json.dumps({key: value for key, value in document.items() if key != "generatedAt"},
                          ensure_ascii=False, sort_keys=True)
        if body != saved_body:
            write_atomic(state_path, document)
            saved_body = body

    def turn():
        wait = max(0.0, next_at - clock())
        if clock() + wait >= deadline:
            raise BudgetUsedUp()
        if wait:
            sleep(wait)

    def retry_wait(wait):
        if clock() + wait >= deadline:
            raise BudgetUsedUp()
        sleep(wait)

    def record_interest_version(code):
        state["interestRules"][code] = max(RULES_VERSION, state["interestRules"].get(code, 0))

    def finish(code, symbol, parsed):
        """Writes one stock (verdicts known) and records it in the state."""
        is_new = code not in state["fetch"]
        annual_p, quarterly_p, flags = answer_periods(
            parsed, state["modes"], official_annual.get(code), {} if symbol in exclusions else official_rows.get(code, {}),
            fin.load_document(os.path.join(out_dir, symbol + ".json"), symbol)[1])
        if not annual_p and not quarterly_p:
            state["fetch"][code] = [today.isoformat(), None, "empty"]
            if is_new:
                state["historyStart"][code] = START_DATE
            outcomes["empty"] += 1
            return
        interest = interest_periods(parsed["cf"]) if symbol not in exclusions else None
        outcome = write_stock(out_dir, symbol, annual_p, quarterly_p, flags, now, today,
                              interest=interest, differences=differences)
        if outcome == "corrupt":
            log(f"::warning::{symbol}.json cannot be merged into (unreadable); left untouched")
            outcomes["corrupt"] += 1
            return
        newest = fmo.season_of(quarterly_p[-1]["end"]) if quarterly_p else None
        state["fetch"][code] = [today.isoformat(), newest, "ok"]
        if is_new:
            state["historyStart"][code] = START_DATE
        if interest is not None:
            record_interest_version(code)
        outcomes[outcome] += 1

    try:
        for position, (code, reason) in enumerate(chosen):
            symbol = listing[code]
            interest_only = reason == "interest CF rules"
            historical = reason == "history"
            datasets = {"cf": DATASETS["cf"]} if interest_only else DATASETS
            start = START_DATE if historical or reason == "new" else fmo.LEGACY_START_DATE
            end = fmo.HISTORY_END_DATE if historical else None
            rows = {}
            try:
                for name, dataset in datasets.items():
                    before = counter["requests"]
                    turn()
                    try:
                        answer = fetch_rows(http, dataset, code, start, token, retry_wait, log, counter, end_date=end)
                        rows[name] = fmo.history_rows(answer) if historical else answer
                    finally:
                        if counter["requests"] > before:
                            next_at = clock() + interval * (counter["requests"] - before)
            except BudgetUsedUp:
                stopped = f"time budget ({len(chosen) - position} stocks left for the next run)"
                paused = True
                break
            except LimitReached:
                stopped = f"--limit {args.limit} requests"
                paused = True
                break
            except RateLimited as error:
                stopped, paused = f"{error}", True
                break
            except AuthError as error:
                stopped, refused = f"{error}", True
                errors += 1
                break
            except FinMindError as error:
                errors += 1
                consecutive += 1
                log(f"::warning::FinMind statements {code}: {error}")
                if consecutive >= MAX_CONSECUTIVE_ERRORS:
                    stopped = f"{consecutive} failures in a row"
                    break
                continue
            consecutive = 0
            if interest_only:
                amounts = interest_periods(parse_dataset("cf", rows["cf"], code)["fields"])
                outcome = write_interest(out_dir, symbol, amounts, differences)
                outcomes[f"interest {outcome}"] += 1
                done += 1
                if outcome in ("written", "unchanged"):
                    record_interest_version(code)
                    save()
                else:
                    log(f"::warning::{symbol}.json cannot receive interest backfill ({outcome})")
                continue
            parsed = parse_stock(code, rows)
            if historical:
                outcome = write_history(out_dir, symbol, parsed, state["modes"], official_annual.get(code, {}),
                                        now, symbol not in exclusions)
                outcomes[f"history {outcome}"] += 1
                done += 1
                if outcome in ("written", "unchanged"):
                    state["historyStart"][code] = START_DATE
                    save()
                else:
                    log(f"::warning::{symbol}.json cannot receive historical backfill ({outcome})")
                continue
            for name in DATASETS:
                types_seen[name].update(parsed["parsed"][name]["types"])
                unmatched.update({f"{name} {type_name} | {origin}": n for (type_name, origin), n in
                                  parsed["parsed"][name]["unmatched"].items()})
                for type_name, origin in parsed["parsed"][name]["names"].items():
                    state["types"].setdefault(name, {})
                    if len(state["types"][name]) < MAX_TYPES_KEPT:
                        state["types"][name].setdefault(type_name, origin)
            done += 1
            if not (state["modes"]["pl"] and state["modes"]["cf"]):
                held.append((code, symbol, parsed))
                count = len(held)
                if count >= WARMUP_STOCKS and (count == WARMUP_STOCKS or count % 10 == 0 or count >= WARMUP_LIMIT):
                    modes, evidence = decide(held, dict(state["modes"]), official, log)
                    state["modes"] = {"pl": modes["pl"], "cf": modes["cf"], "evidence": evidence}
                    if state["modes"]["pl"] and state["modes"]["cf"]:
                        for item in held:
                            finish(*item)
                        held = []
                    elif len(held) >= WARMUP_LIMIT:
                        log("::error::FinMind verdicts (single quarter or cumulative) not decided from "
                            f"{len(held)} stocks: run build_financials_tw_finmind.py --probe and look at the rows")
                        stopped, refused = "verdicts undecided", True
                        break
                continue
            finish(code, symbol, parsed)
            if done % SAVE_EVERY == 0:
                save()
                log(f"FinMind statements progress: {done} stocks this run, {counter['requests']} requests, "
                    f"last {code} ({reason})")
    except KeyboardInterrupt:
        stopped, paused = "interrupted", True
    finally:
        if held:
            log(f"{len(held)} stocks held without decided verdicts: they are fetched again next run")
        save()

    # After fetching, so that a cell FinMind has published by now keeps FinMind's own figure.
    repair_gaps(args, state, chosen_listing, out_dir, report_dir, exclusions, now, log, mops_http=mops_http,
                deadline=official_deadline, sleep=sleep, clock=clock)
    save()

    for name in DATASETS:
        if types_seen[name]:
            log(f"FinMind {name} types (rows this run): {json.dumps(dict(types_seen[name].most_common(60)), ensure_ascii=False)}")
    if unmatched:
        log("FinMind lines not used (counted): " + json.dumps(dict(unmatched.most_common(40)), ensure_ascii=False))
    log(f"FinMind interest expense vs Yahoo: {differences['over_10pct']}/{differences['compared']} "
        f"comparable cells differ by > 10%")
    log(f"FinMind statements run: {done} stocks, {counter['requests']} requests, {errors} errors, "
        f"outcomes {json.dumps(dict(outcomes), ensure_ascii=False)}")
    log(status_line(state, listing))
    if refused:
        log(f"STOPPED: {stopped}; progress saved")
    elif stopped and paused:
        log(f"PAUSED: {stopped}; progress saved, run the same command again later")
    elif stopped:
        log(f"STOPPED: {stopped}; progress saved, run the same command again later")
    return 1 if refused else 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="FinMind statements → docs/report/financials/<code>.TW(O).json")
    parser.add_argument("--report-dir", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs", "report"))
    parser.add_argument("--out-dir", default=None, help="default <report-dir>/financials")
    parser.add_argument("--budget", type=float, default=float(os.environ.get("FINMIND_BUDGET_SECONDS") or DEFAULT_BUDGET_SECONDS),
                        help="seconds of fetching this run (default 600)")
    parser.add_argument("--limit", type=int, default=None, help="at most this many requests")
    parser.add_argument("--tickers", type=lambda text: [part.strip().upper() for part in text.split(",") if part.strip()],
                        default=None, help="only these stocks, full history again (e.g. 2330,2881)")
    parser.add_argument("--probe", type=lambda text: [part.strip().upper() for part in text.split(",") if part.strip()],
                        default=None, help="print every type / origin_name of the three datasets for these stocks")
    parser.add_argument("--dry-run", action="store_true", help="offline: stocks and requests the next run would make")
    parser.add_argument("--comparative-dir", type=Path,
                        help="--dry-run only: replay MOPS t164sb04 CODE-ROC_YEAR-QQ.html files")
    parser.add_argument("--official-eps-dry-run", action="store_true",
                        help="offline: report annual EPS edits from saved MOPS Q4 data without writing files")
    parser.add_argument("--mops-statements", action="store_true",
                        help="request MOPS comparisons for annual conflicts and balance sheet / cash flow gap reports")
    parser.add_argument("--only-after-backfill", action="store_true",
                        help="do not fetch until BACKFILL_SHARE of the listed stocks are fetched (the daily workflow: "
                             "the first full backfill is a manual run and must not race it for the quota or files)")
    return parser.parse_args(argv)


def main(argv=None):
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

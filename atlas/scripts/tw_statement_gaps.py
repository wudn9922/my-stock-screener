"""
Gaps of the Taiwan statement files: which cells are missing, why, and the official second source for balance sheet and
operating cash flow cells. Used by build_financials_tw_finmind.py (which owns the state file); no command line.

Second source: MOPS 資產負債表彙總報表 (t163sb05) and 現金流量表彙總報表 (t163sb20), same family, request form, pacing and
refusal rules as t163sb04 (build_fundamentals_tw.py). Amounts in NT$ thousand; cash flow is year to date. A report is
requested only when a file has a gap it could fill. Columns are matched by name; a table or row that does not match is
not used, and a whole page is used only when it agrees with the stored figures of the other companies.
A null cell is filled only when the same company's stored figures of the neighbouring quarter agree with that
quarter's report (balance_values, cash_flow_value).

Record (state file): "gaps": {code: [[periods, fields, class, reason], ...]}
  periods "2024Q1" (of the last QUARTERS quarters) and "2017" (of the last YEARS years) with this gap, joined by ","
  fields  "*" when the whole period is absent, else the null (or doubtful) fields joined by ","
  class   "none"    no source has it: settled, asked again only every SETTLED_DAYS (fmo.SLOW_RECHECK_DAYS x 3)
          "pending" a source that may have it has still to be asked (again): the job does that by itself
          "person"  the sources contradict each other or a rule refuses the figure: needs a decision
  reason  see REASONS
A wrong FinMind value is also replaced by the MOPS quarter without a person when the evidence settles it
(replace_disagreements); until FinMind has repeated it after the final MOPS page the row is "pending".
Revenue also needs the company's monthly revenue on the side of MOPS: a report that restates the earlier quarters of
the year makes the year-to-date difference wrong for the quarter (6776 2026Q2).
"gapsSince": first day the record was kept (older FinMind answers were read without the annual cash flow rule).
"gapsCheckedOn": last day the record covered the whole listing.
"mopsPages": {"bs:2026Q3:sii": {"at", "final", "status": "ok" | reason, "values": {code: [amounts] | null}}}, only the
codes that needed the page; null = the company is not in it, [] = its row could not be read.
The same request budget also covers final t163sb04 filing rosters ("filing" keys): [1] = this issuer appeared.
These receipts establish filing presence only; they are never used to calculate or publish a financial figure.
"""
from collections import Counter
from datetime import date
import os
import random

import build_financials as fin
import build_fundamentals_tw as tw
import build_fundamentals_tw_finmind as fmo

QUARTERS = 20
YEARS = 10
SETTLED_DAYS = 3 * fmo.SLOW_RECHECK_DAYS
NONE, PENDING, PERSON = "none", "pending", "person"
REASONS = {
    "insurance-filing-unverified": PENDING,  # The IFRS 17 service result is not the missing insurance revenue.
    "not-filed": NONE,              # MOPS lists every company's report of the season; this company has none
    "half-year": NONE,              # no report for the quarter before, so the year-to-date figure is no single quarter
    "no-source": NONE,              # older than tw.json, or a line only FinMind has: FinMind answered without it
    "no-line": NONE,                # the official report was read and has no such line for this company
    "monthly-confirms": NONE,       # the monthly revenue proves the stored quarter; the year to date was restated
    "filing-open": PENDING,         # the season is not final yet
    "refetch": PENDING,             # FinMind has not been asked since it could have the figure
    "mops-unread": PENDING,         # an actual page in this run's Scan (including a missing filing roster)
    "income-refresh": PENDING,      # the income-summary producer, not this statement reader, has a refresh due
    "income-unverified": PERSON,    # no scheduled page can confirm the final, comparable income figures
    "filed-not-in-finmind": PERSON,  # MOPS has the report, FinMind does not
    "differs-from-mops": PERSON,    # a stored figure is more than 2% off the MOPS quarter
    "neighbour-disagrees": PERSON,  # the report contradicts the company's stored neighbouring figures
    "no-neighbour": PERSON,         # no stored neighbouring figure to check the report against
    "mops-layout": PERSON,          # the report could not be read, or not for this company
    "mops-page-disagrees": PERSON,  # the page does not match the stored figures of the other companies
    # mops_quarter_values' refusals
    "provisional": PENDING, "earlier-quarter-missing": PERSON, "stored-disagrees": PERSON, "format-revenue": PERSON,
    "split-in-year": PERSON, "share-count": PERSON, "eps-disagrees": PERSON, "negative-revenue": PERSON,
    "corrected-cell": PERSON,
}
HELD = {
    "provisional OpenAPI figure": "provisional", "earlier quarter missing": "earlier-quarter-missing",
    "stored quarters disagree with MOPS": "stored-disagrees", "financial-format revenue": "format-revenue",
    "split in the year": "split-in-year", "share count not verifiable": "share-count",
    "share count changed in the year": "share-count", "EPS disagrees with net income": "eps-disagrees",
    "negative revenue": "negative-revenue", "cell already corrected": "corrected-cell",
}
CUMULATIVE_QUARTER = "cumulative value stored as a quarter"     # cumulative_updates' reason
LEFT_IN = "FinMind fourth quarter contains earlier quarters"
WRONG_QUARTER = "FinMind quarter contradicts MOPS"      # sourceCorrections reason; the cell is not given back to FinMind
INCOME = ("revenue", "pretaxIncome", "netIncome", "epsBasic")
BALANCE = ("totalAssets", "equity", "cash")
CASH_FLOW = ("operatingCashFlow",)
FIELDS = INCOME + BALANCE + CASH_FLOW
REPORTS = {"bs": ("t163sb05", BALANCE), "cf": ("t163sb20", CASH_FLOW)}
MARKETS = (*tw.LISTED_TYPEKS, tw.HISTORY_TYPEK)
MAX_PAGES = 8                       # requests of one run
MOPS_BUDGET = 300.0                 # seconds of the step's budget kept for them while pages are needed
PAGE_COMPARED_MIN = tw.CROSS_CHECK_MIN
PAGE_ERROR_PERCENT = 5              # of the comparable stored figures may be over 2% off (backfill_financials_tw_mops)
LIABILITIES = ("負債總額", "負債總計", "負債合計")
TOTAL_EQUITY = ("權益總額", "權益總計", "權益合計")
MINORITY = ("非控制權益",)


def shift(season, by):
    return tw.season_key(*tw.from_number(tw.season_number(*tw.parse_season(season)) + by))


# ---------------------------------------------------------------------------------------------
# MOPS balance sheet / cash flow summary pages
# ---------------------------------------------------------------------------------------------
def report_columns(header, kind, hits_of):
    """Header → {field: index}, or None when the table does not have the expected columns exactly once."""
    names = [tw.normalise(cell) for cell in header]
    if names.count("公司代號") != 1:
        return None
    columns = {"code": names.index("公司代號")}
    for field in REPORTS[kind][1]:
        # Rank 0 only: the parent's equity, never total equity (used below only for a company without subsidiaries).
        found = [i for i, name in enumerate(names) if (field, 0) in hits_of(kind, "", name)]
        if len(found) > 1:
            return None
        if found:
            columns[field] = found[0]
    if any(field not in columns for field in REPORTS[kind][1] if field != "cash"):
        return None
    for role, labels in (("liabilities", LIABILITIES), ("total", TOTAL_EQUITY), ("minority", MINORITY)):
        found = [i for i, name in enumerate(names) if name in labels]
        if len(found) > 1:
            return None
        if found and kind == "bs":
            columns[role] = found[0]
    if kind == "bs" and not {"liabilities", "total"} <= columns.keys():
        return None
    return columns


def report_row(row, columns, kind):
    """One company → [amount per REPORTS field]; [] when its figures are missing or do not add up."""
    cells = {role: tw.number(row[index]) for role, index in columns.items() if role != "code"}
    if kind == "bs":
        assets, liabilities, total = cells["totalAssets"], cells["liabilities"], cells["total"]
        if assets is None or assets <= 0 or total is None or liabilities is None or abs(assets - liabilities - total) > 2:
            return []
        if cells["equity"] is None and "minority" in columns and not cells["minority"]:
            cells["equity"] = total
    elif cells["operatingCashFlow"] is None:
        return []
    return [tw.compact(cells.get(field)) for field in REPORTS[kind][1]]


def report_parser(kind, hits_of):
    def parse(text, minimum=0):
        """A t163sb05 / t163sb20 answer → {code: amounts | []}; MopsFormatError when no table has the columns."""
        tables, _ = tw.mops_company_tables(text, minimum)
        entries, readable = {}, 0
        for header, rows in tables:
            columns = report_columns(header, kind, hits_of)
            readable += columns is not None
            at = [tw.normalise(cell) for cell in header].index("公司代號")
            for row in rows:
                code = tw.normalise(row[at]).upper() if at < len(row) else ""
                if not tw.COMPANY_CODE.fullmatch(code):
                    continue
                values = report_row(row, columns, kind) if columns and len(row) == len(header) else []
                entries[code] = [] if code in entries else values       # listed twice: neither is trusted
        if tables and not readable:
            raise tw.MopsFormatError(f"{REPORTS[kind][0]}: no table with the expected columns; first header "
                                     f"{[tw.normalise(cell) for cell in tables[0][0]][:30]}")
        return entries
    return parse


# ---------------------------------------------------------------------------------------------
# Stored figures and evidence
# ---------------------------------------------------------------------------------------------
class Evidence:
    """What the sources are known to have: tw.json rows and coverage, the income backfill, FinMind's last answers."""

    def __init__(self, official, backfill, state, today):
        self.today, self.state = today, state
        try:
            store = tw.load_store(official)
        except tw.StoreError:
            store = {"fetch": {}, "data": {}}
        self.rows = store["data"]
        self.income_due = {season for season, _ in tw.mops_plan(store, today)}
        self.covered = {key for key, markets in store["fetch"].items()
                        if all((markets.get(market) or {}).get("final") for market in MARKETS)}
        self.reread = {key for key, markets in store["fetch"].items()
                       if any(str((markets.get(market) or {}).get("at") or "9") < tw.NET_INCOME_RULE_DAY
                              for market in MARKETS)}
        # Day the final listed-market pages of a season were read: a FinMind answer after it is a second opinion.
        self.page_day = {key: max(str(markets[market].get("at")) for market in tw.LISTED_TYPEKS)
                         for key, markets in store["fetch"].items()
                         if all((markets.get(market) or {}).get("final") for market in tw.LISTED_TYPEKS)}
        self.backfill = (backfill.get("pages") or {}) if isinstance(backfill, dict) else {}
        self.read = {key for key in {label.split(":")[0] for label in self.backfill}
                     if all(f"{key}:{market}" in self.backfill for market in filing_markets(key))}

    def filed(self, code, season):
        """True / False when MOPS shows it, None when it is not known."""
        if season in self.rows.get(code, {}):
            return True
        return False if season in self.covered else None

    def single(self, code, season, field):
        """The MOPS single quarter of revenue / net income in NT$, or None without real MOPS figures of one kind."""
        at = {"revenue": 0, "netIncome": 2}[field]
        first = season.endswith("Q1")
        pair = [self.rows.get(code, {}).get(item) for item in ((season,) if first else (season, shift(season, -1)))]
        if any(entry is None or entry[at] is None or entry[3] & tw.FLAG_OPENAPI for entry in pair):
            return None
        if field == "revenue" and any(tw.kind_of(entry[3]) for entry in pair):
            return None
        return (pair[0][at] - (0 if first else pair[1][at])) * 1000

    def final(self, season):
        return self.today >= tw.final_date(*tw.parse_season(season))

    def answered(self, code, season):
        """FinMind (which always returns the whole history) has been asked after the season was final."""
        checked = (self.state["fetch"].get(code) or ("",))[0]
        return checked >= tw.final_date(*tw.parse_season(season)).isoformat()


def quarters_of(document):
    """{season: {field: value}} plus {season: row source} of one file."""
    values, sources = {}, {}
    for item in fin.read_section((document or {}).get("quarterly"))[0]:
        season = fmo.season_of(item["end"])
        if season:
            values[season], sources[season] = item["values"], item["src"]
    return values, sources


def year_to_date(stored, season):
    """Sum of the stored operating cash flow singles of the year up to `season`, or None."""
    year, quarter = tw.parse_season(season)
    singles = [stored.get(tw.season_key(year, q), {}).get("operatingCashFlow") for q in range(1, quarter + 1)]
    return None if None in singles else sum(singles)


def comparable(kind, stored, season):
    """The stored figures of `season` in the layout of the report (NT$)."""
    if kind == "cf":
        return [year_to_date(stored, season)]
    return [stored.get(season, {}).get(field) for field in BALANCE]


def filing_markets(season):
    return MARKETS if tw.parse_season(season)[0] >= tw.FIRST_ROTC_YEAR else tw.LISTED_TYPEKS


def filing_roster(text, minimum):
    """Presence only. Require a complete income statement (not another table with a company-code column).
    Include issuers even when their numeric row is unusable; an unreadable value is not proof of non-filing."""
    tables, codes = tw.mops_company_tables(text, minimum)
    for header, _ in tables:
        tw.column_map(header)
    if tables and not codes:
        raise tw.MopsFormatError("income filing table has no readable company codes")
    return dict.fromkeys(codes, [1])


# ---------------------------------------------------------------------------------------------
# Pages: what is needed, reading one, looking a company up
# ---------------------------------------------------------------------------------------------
def lookup(pages, kind, season, symbol, today):
    """One company in the stored pages → ("ok", amounts) | ("need", page key) | ("absent" | reason, None). The company's
    own market first; it may have been on another market when the report was filed."""
    code, _, suffix = symbol.rpartition(".")
    own = "otc" if suffix == "TWO" else "sii"
    problem = None
    markets = filing_markets(season) if kind == "filing" else MARKETS
    for market in sorted(markets, key=lambda item: (item != own, MARKETS.index(item))):
        if market == tw.HISTORY_TYPEK and today < tw.final_date(*tw.parse_season(season)):
            continue                                        # 興櫃 only for final seasons, as tw.json
        key = f"{kind}:{season}:{market}"
        page = pages.get(key)
        age = (today - tw.growth.parse_day(page["at"])).days if page else None
        if page is None or (page["status"] == "ok" and code not in page["values"]):
            return "need", key
        amounts = page["values"].get(code)
        if page["status"] == "ok" and amounts:
            return "ok", amounts
        again = SETTLED_DAYS if page["status"] == "ok" else fmo.SLOW_RECHECK_DAYS
        if age >= (again if page["final"] else fmo.RECHECK_DAYS):
            return "need", key
        if page["status"] != "ok":
            return page["status"], None                     # the other markets' pages have the same layout
        if amounts is not None:
            problem = "mops-layout"
    return problem or "absent", None


def neighbours(kind, season, stored):
    """Quarters whose stored figures can check the report. A cash flow quarter needs the one before in any case."""
    around = (shift(season, -1),) if kind == "cf" else (shift(season, -1), shift(season, 1))
    key = "operatingCashFlow" if kind == "cf" else "totalAssets"
    return [item for item in around if stored.get(item, {}).get(key) is not None
            and (kind == "bs" or year_to_date(stored, item) is not None)]


def official_values(pages, kind, season, symbol, stored, today):
    """
    The null cells of one company and quarter the report can fill → ({field: NT$}, {field: reason}, [page keys needed]).
    A field is filled only when the neighbouring quarter's report shows the stored figure of the same field (2%), and
    no other stored cell of the quarter contradicts the report.
    """
    fields = REPORTS[kind][1]
    missing = [field for field in fields if stored.get(season, {}).get(field) is None]
    around = neighbours(kind, season, stored)
    if not around:
        return {}, dict.fromkeys(missing, "no-neighbour"), []
    status, amounts = lookup(pages, kind, season, symbol, today)
    if status == "need":
        return {}, dict.fromkeys(missing, "mops-unread"), [amounts]
    if status != "ok":
        reason = ("no-line" if today >= tw.final_date(*tw.parse_season(season)) else "filing-open") \
            if status == "absent" else status
        return {}, dict.fromkeys(missing, reason), []
    status, before = lookup(pages, kind, around[0], symbol, today)
    if status == "need":
        return {}, dict.fromkeys(missing, "mops-unread"), [before]
    if status != "ok":
        return {}, dict.fromkeys(missing, "no-neighbour" if status == "absent" else status), []
    known = comparable(kind, stored, around[0])
    agrees = [None if old is None or new is None else fin.annual_basis_matches(old, new * 1000)
              for old, new in zip(known, before, strict=True)]
    same = [fin.annual_basis_matches(old, new * 1000)
            for old, new in zip(comparable(kind, stored, season), amounts, strict=True)
            if old is not None and new is not None]
    if False in agrees or False in same:
        return {}, dict.fromkeys(missing, "neighbour-disagrees"), []
    values, held = {}, {}
    for field, amount, checked in zip(fields, amounts, agrees, strict=True):
        if field not in missing:
            continue
        if amount is None:
            held[field] = "no-line"
        elif not checked:
            held[field] = "no-neighbour"
        else:
            first = kind == "cf" and season.endswith("Q1")
            values[field] = fin.clean_value((amount - (before[0] if kind == "cf" and not first else 0)) * 1000)
    return values, held, []


def page_status(kind, season, entries, stored_of):
    """"ok" when the page matches what the files hold for the season, else the reason it is not used."""
    compared = wrong = 0
    for code, stored in stored_of.items():
        for old, new in zip(comparable(kind, stored, season), entries.get(code) or (), strict=False):
            if old is not None and new is not None:
                compared += 1
                wrong += not fin.annual_basis_matches(old, new * 1000)
    if compared < PAGE_COMPARED_MIN or wrong * 100 > PAGE_ERROR_PERCENT * compared:
        return "mops-page-disagrees", compared, wrong
    return "ok", compared, wrong


def read_pages(pages, scan, http, hits_of, store, today, deadline, sleep, clock, log):
    """Requests the pages the open cells need, most wanted first, until none is left or a limit is reached."""
    requested, stopped = [], None
    while stopped is None:
        wanted = Counter(key for keys in scan().values() for key in keys)
        wanted = {key: count for key, count in wanted.items() if key not in requested}
        if not wanted:
            break
        if len(requested) >= MAX_PAGES:
            stopped = f"{MAX_PAGES} pages"
            break
        key = min(wanted, key=lambda item: (-wanted[item], item))
        kind, season, market = key.split(":")
        delay = tw.MOPS_DELAY + random.random() * tw.MOPS_JITTER if requested else 0
        if clock() + delay >= deadline:
            stopped = "time budget"
            break
        sleep(delay)
        requested.append(key)
        final = today >= tw.final_date(*tw.parse_season(season))
        codes = scan.interested(kind, season)
        page = {"at": today.isoformat(), "final": final, "values": {}}

        def fetch(kind=kind, season=season, market=market):
            return tw.fetch_mops(http, season, market, store, today=today, deadline=deadline, clock=clock,
                                 report=tw.MOPS_REPORT if kind == "filing" else REPORTS[kind][0],
                                 parse=filing_roster if kind == "filing" else report_parser(kind, hits_of))

        try:
            try:
                entries = fetch()
            except tw.MopsBudgetExceeded:
                raise
            except tw.MopsTransportError as error:
                if clock() + tw.BLOCK_WAIT >= deadline:
                    raise
                log(f"MOPS {key}: {error}; waiting {tw.BLOCK_WAIT:.0f}s")
                sleep(tw.BLOCK_WAIT)
                entries = fetch()
        except tw.MopsFormatError as error:
            log(f"::warning::MOPS {key}: {error}")
            pages[key] = {**page, "status": "mops-layout"}
            continue
        except tw.MopsTransportError as error:
            stopped = f"{key}: {error}"
            break
        # A filing roster has no financial amounts to accept or compare.
        status, compared, wrong = ("ok", 0, 0) if kind == "filing" else page_status(kind, season, entries, scan.stored)
        previous = pages.get(key) or {}
        kept = previous.get("values", {}) if previous.get("status") == "ok" else {}
        if status == "ok":
            page["values"] = {code: entries.get(code) for code in sorted({*kept, *codes})}
        pages[key] = {**page, "status": status}
        check = "filing roster" if kind == "filing" else f"{wrong}/{compared} stored figures over 2% off, {status}"
        log(f"MOPS {key}: {len(entries)} companies, {check}; read for {len(codes)} companies")
    if stopped:
        log(f"::warning::MOPS balance sheet / cash flow part stopped: {stopped}")
    return requested


class Scan:
    """Actionable statement pages and filing-evidence pages for the same periods and fields the ledger classifies."""

    def __init__(self, documents, evidence, pages):
        self.evidence, self.pages = evidence, pages
        self.stored, self.sources, self.symbols, self.currencies, self.questions = {}, {}, {}, {}, {}
        for code, (symbol, document) in documents.items():
            self.symbols[code] = symbol
            self.currencies[code] = document.get("currency")
            self.stored[code], self.sources[code] = quarters_of(document)
            self.questions[code] = self.filing_questions(code)

    def periods(self, code):
        last = (self.evidence.state["fetch"].get(code) or (None, None))[1]
        seasons = [season for season in self.stored[code] if last is None or season <= last]
        if not seasons:
            return
        newest = max([*seasons, *(s for s in self.evidence.rows.get(code, {}) if s <= (last or ""))])
        season = max(min(seasons), shift(newest, 1 - QUARTERS))
        while season <= newest:
            yield season
            season = shift(season, 1)

    def filing_questions(self, code):
        """Ledger period → the income filing that decides it. No annual-minus-half-year inference."""
        questions, stored, evidence = {}, self.stored[code], self.evidence
        if code not in evidence.state["fetch"]:
            return questions
        for season in self.periods(code):
            if season not in stored:
                if (evidence.filed(code, season) is None and evidence.final(season) and evidence.answered(code, season)
                        and season not in evidence.read):
                    questions[season] = season
            elif season.endswith("Q4") and any(stored[season].get(f) is None for f in (*INCOME, *CASH_FLOW)):
                before = shift(season, -1)
                if (before not in stored and evidence.filed(code, before) is None
                        and evidence.filed(code, season) is True):
                    questions[season] = before
        return questions

    def filing_check(self, code, target):
        """A compacted historical backfill page is a receipt, not a roster. Never infer absence from it."""
        if tw.parse_season(target)[0] < tw.FIRST_IFRS_YEAR:
            return "income-unverified", None
        if not self.evidence.final(target):
            return "filing-open", None
        for market in filing_markets(target):
            if code in (self.evidence.backfill.get(f"{target}:{market}") or {}):
                return "ok", None
        return lookup(self.pages, "filing", target, self.symbols[code], self.evidence.today)

    def filing_reason(self, code, season):
        target = self.questions[code].get(season)
        if target is None:
            return None
        status, _ = self.filing_check(code, target)
        return {"need": "mops-unread",
                "ok": "filed-not-in-finmind" if target == season else "earlier-quarter-missing",
                "absent": "not-filed" if target == season else "half-year"}.get(status, status)

    def cells(self, code):
        """[(kind, season)] of the null cells a report may fill: filed, final enough and not settled by the filings."""
        last = (self.evidence.state["fetch"].get(code) or (None, None, None))[1]
        stored = self.stored[code]
        if self.currencies[code] != "TWD":
            return
        for season in self.periods(code):
            if season not in stored:
                continue
            if self.sources[code][season] != "finmind" or last is None or season > last:
                continue
            if self.evidence.today < fmo.due_date(season):
                continue
            for kind, (_, fields) in REPORTS.items():
                missing = [field for field in fields if stored[season].get(field) is None]
                if missing and unfiled(self, code, season, kind) is None:
                    yield kind, season

    def interested(self, kind, season):
        """Every company with an open cell this page decides or checks, so that no page is requested twice."""
        if kind == "filing":
            return sorted(code for code, questions in self.questions.items() if season in questions.values())
        return sorted(code for code in self.stored for open_kind, item in self.cells(code)
                      if open_kind == kind and season in (item, *neighbours(kind, item, self.stored[code])[:1]))

    def __call__(self):
        needed = {}
        for code in self.stored:
            keys = {key for kind, season in self.cells(code)
                    for key in official_values(self.pages, kind, season, self.symbols[code], self.stored[code],
                                               self.evidence.today)[2]}
            for target in set(self.questions[code].values()):
                status, key = self.filing_check(code, target)
                if status == "need":
                    keys.add(key)
            if keys:
                needed[code] = sorted(keys)
        return needed


def prune_pages(pages, scan):
    """Only the pages of open or recently filled cells: older than the window → dropped."""
    newest = max((max(stored) for stored in scan.stored.values() if stored), default=None)
    if newest is None:
        return pages
    oldest = shift(newest, -QUARTERS)
    # A stock's own 20-quarter window may end earlier than the market's. Retain its still-relevant filing
    # receipts (including negative answers), or the same historical roster would be queued on every run.
    asked = {target for questions in scan.questions.values() for target in questions.values()}
    return {key: page for key, page in sorted(pages.items())
            if key.split(":")[1] >= oldest or (key.startswith("filing:") and key.split(":")[1] in asked)}


def official_updates(documents, scan, pages, now, log):
    """Plan the balance sheet / cash flow fills in the given documents → ({code}, {(code, season, field): reason})."""
    changed, held, filled = set(), {}, Counter()
    for code, (symbol, document) in documents.items():
        if document.get("currency") != "TWD":
            continue
        corrected = {(row.get("period"), row.get("end"), row.get("field"))
                     for row in document.get("sourceCorrections") or () if isinstance(row, dict)}
        for kind, season in list(scan.cells(code)):
            values, reasons, _ = official_values(pages, kind, season, symbol, scan.stored[code], scan.evidence.today)
            held.update({(code, season, field): reason for field, reason in reasons.items()})
            end = tw.quarter_end(*tw.parse_season(season)).isoformat()
            for field, value in values.items():
                if ("quarterly", end, field) in corrected:
                    held[code, season, field] = "corrected-cell"
                    continue
                fill(document, "quarterly", end, field, value, REPORTS[kind][0], now)
                scan.stored[code][season][field] = value
                filled[field] += 1
                changed.add(code)
                year = year_to_date(scan.stored[code], season) if kind == "cf" else value
                if season.endswith("Q4") and year is not None and ("annual", end, field) not in corrected:
                    fill(document, "annual", end, field, year, REPORTS[kind][0], now)
    log(f"MOPS balance sheet / cash flow fills: {dict(filled)} in {len(changed)} files; "
        f"held {dict(Counter(held.values()))}")
    return changed, held


def fill(document, period, end, field, value, report, now):
    """One null cell of an existing FinMind period, with provenance → whether it was filled."""
    section = document.get(period) or {}
    ends = section.get("end", [])
    if end not in ends:
        return False
    i, column = ends.index(end), section["values"].setdefault(field, [None] * len(ends))
    if column[i] is not None or (section.get("src") or ["yahoo"] * len(ends))[i] != "finmind":
        return False
    column[i] = value
    if not isinstance(section.get("fieldSrc"), list) or len(section["fieldSrc"]) != len(ends):
        section["fieldSrc"] = [None] * len(ends)
    section["fieldSrc"][i] = {**(section["fieldSrc"][i] or {}), field: "mops"}
    document.setdefault("sourceCorrections", []).append(
        {"period": period, "end": end, "field": field, "old": None, "new": value, "seenAt": now.isoformat(),
         "source": "MOPS", "report": report})
    return True


def annual_updates(documents, evidence, financial, now, log):
    """Null annual revenue / net income from the final full-year figures of tw.json → {code}. The stored EPS must be
    that report's; financial formats never get a revenue (as mops_quarter_values)."""
    changed, filled = set(), Counter()
    for code, (symbol, document) in documents.items():
        section = document.get("annual") or {}
        ends, columns = section.get("end", []), section.get("values") or {}
        corrected = {(row.get("end"), row.get("field")) for row in document.get("sourceCorrections") or ()
                     if isinstance(row, dict) and row.get("period") == "annual"}
        for i in range(max(0, len(ends) - YEARS), len(ends)):
            season = fmo.season_of(ends[i]) or ""
            entry = evidence.rows.get(code, {}).get(season)
            if entry is None or not season.endswith("Q4") or entry[3] & tw.FLAG_OPENAPI or not evidence.final(season):
                continue
            eps = (columns.get("epsBasic") or [None] * len(ends))[i]
            if eps is None or entry[1] is None or abs(eps - entry[1]) > 0.01 + 1e-9:
                continue
            for field, amount in (("revenue", entry[0]), ("netIncome", entry[2])):
                if (amount is None or (ends[i], field) in corrected
                        or (field == "revenue" and (symbol in financial or tw.kind_of(entry[3]) or amount < 0))):
                    continue
                if fill(document, "annual", ends[i], field, fin.clean_value(amount * 1000), "t163sb04", now):
                    filled[field] += 1
                    changed.add(code)
    log(f"MOPS annual fills: {dict(filled)} in {len(changed)} files")
    return changed


def monthly_quarter(monthly, symbol, season):
    """The quarter's three monthly revenues (tw-monthly-revenue.json) added up, or None unless all were reported."""
    year, quarter = tw.parse_season(season)
    rows = (((monthly or {}).get("items") or {}).get(symbol) or {}).get("rows") or ()
    reported = {row.get("month"): row.get("revenue") for row in rows if row.get("reported")}
    amounts = [reported.get(f"{year}-{month:02d}") for month in range(quarter * 3 - 2, quarter * 3 + 1)]
    return None if None in amounts else sum(amounts)


def restore_revenue(documents, monthly, now, log):
    """Undoes the revenue replacements the monthly revenue disproves → {code}. The year that followed one goes with it."""
    changed = set()
    for code, (symbol, document) in documents.items():
        rows = document.get("sourceCorrections") or []
        for row in [row for row in rows if isinstance(row, dict) and row.get("reason") == WRONG_QUARTER
                    and row.get("field") == "revenue" and row.get("period") == "quarterly"]:
            season = fmo.season_of(row["end"])
            total = monthly_quarter(monthly, symbol, season)
            if (replaced_quarters(document).get(season, {}).get("revenue") != row["new"] or total is None
                    or not fin.annual_basis_matches(total, row["old"]) or fin.annual_basis_matches(total, row["new"])):
                continue
            undone = [row] + [other for other in rows if isinstance(other, dict) and other.get("reason") == WRONG_QUARTER
                              and other.get("field") == "revenue" and other.get("period") == "annual"
                              and other["end"][:4] == row["end"][:4] and other["seenAt"] == row["seenAt"]]
            for item in undone:
                section = document[item["period"]]
                i = section["end"].index(item["end"])
                if section["values"]["revenue"][i] == item["new"]:
                    section["values"]["revenue"][i] = item["old"]
                    section["fieldSrc"][i] = {k: v for k, v in section["fieldSrc"][i].items() if k != "revenue"} or None
                rows.remove(item)
            if not rows:
                document.pop("sourceCorrections")
            changed.add(code)
            log(f"{symbol} {season} revenue: {row['new']} → {row['old']} (monthly revenue confirms the FinMind quarter)")
    return changed


def replace_disagreements(documents, evidence, financial, doubtful, now, log, monthly=None):
    """
    Replaces the doubtful FinMind revenue / net income cells ({(code, season, field)}) that are proven wrong by the MOPS
    quarter → ({code}, {(code, season, field): reason} of the ones waiting for evidence). Proof: every earlier quarter
    of the year equals its MOPS quarter, and either the following quarter of the year does too, or FinMind has been
    asked again after the final MOPS page was read and still differs. A year that was the sum of its quarters follows.
    Revenue is replaced only when `monthly` also matches MOPS and not the stored quarter.
    """
    changed, waiting, filled = set(), {}, Counter()
    for code, season, field in sorted(doubtful):
        symbol, document = documents[code]
        year, quarter = tw.parse_season(season)
        section, end = document["quarterly"], tw.quarter_end(year, quarter).isoformat()
        column, i = section["values"][field], section["end"].index(end)
        origin = ((section.get("fieldSrc") or {i: None})[i] or {}).get(field, (section.get("src") or {i: "yahoo"})[i])
        corrected = any(isinstance(row, dict) and row.get("end") == end and row.get("field") == field
                        and row.get("period") == "quarterly" and row.get("source") != "FinMind"
                        for row in document.get("sourceCorrections") or ())
        value = evidence.single(code, season, field)
        if (origin != "finmind" or corrected or value is None or document.get("currency") != "TWD"
                or (field == "revenue" and (symbol in financial or value < 0))):
            continue
        stored = quarters_of(document)[0]
        if field == "revenue":
            total = monthly_quarter(monthly, symbol, season)
            if total is None or fin.annual_basis_matches(total, column[i]) or not fin.annual_basis_matches(total, value):
                if total is not None and fin.annual_basis_matches(total, column[i]):
                    waiting[code, season, field] = "monthly-confirms"
                continue

        def exact(number, code=code, year=year, field=field, stored=stored):
            item = tw.season_key(year, number)
            mops, kept = evidence.single(code, item, field), stored.get(item, {}).get(field)
            return mops is not None and kept is not None and abs(mops - kept) <= 1000      # NT$ thousand rounding

        if not all(exact(number) for number in range(1, quarter)):
            continue
        if not (quarter < 4 and exact(quarter + 1)):
            checked, read = evidence.state["fetch"].get(code, ("",))[0], evidence.page_day.get(season)
            if not evidence.final(season) or read is None:
                waiting[code, season, field] = ("filing-open" if not evidence.final(season) else
                                                "income-refresh" if season in evidence.income_due else "income-unverified")
                continue
            if checked <= read:
                waiting[code, season, field] = "refetch"
                continue
        old, value = column[i], fin.clean_value(value)
        singles = [stored.get(tw.season_key(year, number), {}).get(field) for number in range(1, 5)]
        replace(document, "quarterly", end, field, value, now)
        annual = document.get("annual") or {}
        year_end = tw.quarter_end(year, 4).isoformat()
        if None not in singles and year_end in annual.get("end", []):
            at = annual["end"].index(year_end)
            total = (annual["values"].get(field) or [None] * len(annual["end"]))[at]
            source = ((annual.get("fieldSrc") or {at: None})[at] or {}).get(field, (annual.get("src") or {at: "yahoo"})[at])
            if total is not None and source == "finmind" and abs(total - sum(singles)) <= 1000:
                replace(document, "annual", year_end, field, fin.clean_value(total - old + value), now)
        changed.add(code)
        filled[field] += 1
        log(f"{symbol} {season} {field}: {old} → {value} ({WRONG_QUARTER})")
    log(f"FinMind quarters replaced by MOPS: {dict(filled)} in {len(changed)} files; "
        f"waiting {dict(Counter(waiting.values()))}")
    return changed, waiting


def correct_eps(documents, evidence, quarter_eps, tolerance, now, log):
    """
    The basic EPS of every quarter whose net income replace_disagreements corrected → ({code}, {(code, season,
    "epsBasic"): reason}). quarter_eps: build_financials_tw_finmind.mops_quarter_eps, whose refusals (a share count that
    moved in the year, ...) leave the stored EPS and are reported while it is off the MOPS year-to-date difference.
    """
    changed, held = set(), {}
    for code, (symbol, document) in documents.items():
        for season in [season for season, values in replaced_quarters(document).items() if "netIncome" in values]:
            year, quarter = tw.parse_season(season)
            end = tw.quarter_end(year, quarter).isoformat()
            section = document["quarterly"]
            i = section["end"].index(end)
            old = (section["values"].get("epsBasic") or [None] * len(section["end"]))[i]
            origin = (section["fieldSrc"][i] or {}).get("epsBasic", (section.get("src") or {i: "yahoo"})[i])
            entries = {q: evidence.rows.get(code, {}).get(tw.season_key(year, q)) for q in range(1, quarter + 1)}
            if old is None or origin != "finmind" or any(
                    entry is None or None in entry[1:3] or entry[3] & tw.FLAG_OPENAPI for entry in entries.values()):
                continue
            eps = {q: entry[1] for q, entry in entries.items()}
            if abs(eps[quarter] - eps.get(quarter - 1, 0) - old) <= tolerance:
                continue
            if any(date(year, 1, 1) <= day <= date.fromisoformat(end) for day, _ in tw.growth.split_events(document)):
                value, reason = None, "split in the year"
            else:
                value, reason = quarter_eps(eps, {q: entry[2] * 1000 for q, entry in entries.items()}, quarter)
            if reason:
                held[code, season, "epsBasic"] = HELD[reason]
                continue
            replace(document, "quarterly", end, "epsBasic", value, now)
            changed.add(code)
            log(f"{symbol} {season} epsBasic: {old} → {value} ({WRONG_QUARTER})")
    return changed, held


def fourth_quarter_updates(documents, now, log):
    """FinMind Q4 EPS that still contain earlier quarters of the year (fmo.fourth_quarter_eps) → {code}. The cell stays
    FinMind's: the value is the stored annual EPS less Q1..Q3."""
    changed, count = set(), 0
    for code, (_, document) in documents.items():
        annual, section = document.get("annual") or {}, document.get("quarterly") or {}
        ends, columns = section.get("end") or [], section.get("values") or {}
        eps, income = columns.get("epsBasic") or [], columns.get("netIncome") or []
        full_year = dict(zip(annual.get("end") or [], (annual.get("values") or {}).get("epsBasic") or [], strict=False))
        for i, end in enumerate(ends):
            year = int(end[:4])
            if (i < 3 or full_year.get(end) is None or min(len(eps), len(income)) <= i
                    or ends[i - 3:i + 1] != [tw.quarter_end(year, q).isoformat() for q in (1, 2, 3, 4)]
                    or ((section.get("fieldSrc") or {i: None})[i] or {}).get(
                        "epsBasic", (section.get("src") or {i: "yahoo"})[i]) != "finmind"):
                continue
            value = fmo.fourth_quarter_eps(dict(zip((1, 2, 3, 4), eps[i - 3:i + 1], strict=True)),
                                           dict(zip((1, 2, 3, 4), income[i - 3:i + 1], strict=True)), full_year[end])
            if value is None:
                continue
            rows = document.setdefault("sourceCorrections", [])
            if not any(isinstance(row, dict) and (row.get("end"), row.get("reason"), row.get("new")) == (end, LEFT_IN, value)
                       for row in rows):
                rows.append({"period": "quarterly", "end": end, "field": "epsBasic", "old": eps[i], "new": value,
                             "seenAt": now.isoformat(), "source": "FinMind", "reason": LEFT_IN})
            eps[i] = value
            changed.add(code)
            count += 1
    log(f"Fourth-quarter EPS with earlier quarters left in: {count} corrected in {len(changed)} files")
    return changed


def replace(document, period, end, field, value, now):
    """One stored cell → the MOPS value, with provenance."""
    section = document[period]
    i, column = section["end"].index(end), section["values"][field]
    document.setdefault("sourceCorrections", []).append(
        {"period": period, "end": end, "field": field, "old": column[i], "new": value, "seenAt": now.isoformat(),
         "source": "MOPS", "reason": WRONG_QUARTER})
    column[i] = value
    if not isinstance(section.get("fieldSrc"), list) or len(section["fieldSrc"]) != len(section["end"]):
        section["fieldSrc"] = [None] * len(section["end"])
    section["fieldSrc"][i] = {**(section["fieldSrc"][i] or {}), field: "mops"}


def replaced_quarters(document, reasons=(WRONG_QUARTER,)):
    """{season: {field: value}} of the quarters replace_disagreements / correct_eps settled, still in the file."""
    result = {}
    section = (document or {}).get("quarterly") or {}
    for row in (document or {}).get("sourceCorrections") or ():
        if (isinstance(row, dict) and row.get("reason") in reasons and row.get("period") == "quarterly"
                and row.get("end") in section.get("end", [])):
            i = section["end"].index(row["end"])
            if ((section.get("fieldSrc") or {i: None})[i] or {}).get(row["field"]) == "mops":
                result.setdefault(fmo.season_of(row["end"]), {})[row["field"]] = section["values"][row["field"]][i]
    return result


# ---------------------------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------------------------
def unfiled(scan, code, season, kind="pl"):
    """The reason no report can give the cell, or None. Balance sheets need no earlier quarter."""
    evidence, stored = scan.evidence, scan.stored[code]
    if evidence.filed(code, season) is False:
        return "not-filed"
    if kind == "bs" or season.endswith("Q1"):
        return None
    before = shift(season, -1)
    filed = evidence.filed(code, before)
    if season in scan.questions[code]:
        return scan.filing_reason(code, season)
    if season.endswith("Q4") and filed is True and before not in stored:
        return "earlier-quarter-missing"
    return "half-year" if filed is False or (filed is None and before not in stored) else None


def quarter_rows(code, scan, held, disagreements):
    """[(season, field or "*", reason)] of one company's last QUARTERS quarters."""
    evidence, stored, sources = scan.evidence, scan.stored[code], scan.sources[code]
    # The fallback (also used by offline classification without a preceding fill) must be the actual reader's verdict.
    statement_reasons = {}
    for kind, season in scan.cells(code):
        _, reasons, _ = official_values(scan.pages, kind, season, scan.symbols[code], stored, evidence.today)
        statement_reasons.update({(season, field): reason for field, reason in reasons.items()})
    for season in scan.periods(code):
        filed = evidence.filed(code, season)
        asked = evidence.answered(code, season)
        if season not in stored:
            # A previous-quarter lookup for Q4 can also settle the missing Q3 itself, even when older
            # backfill receipts had no issuer lists. Never open a new request here without a Scan target.
            if filed is None and season in scan.questions[code].values():
                status, _ = scan.filing_check(code, season)
                if status in ("ok", "absent"):
                    filed = status == "ok"
            if filed is False:
                reason = "not-filed"
            elif not evidence.final(season):
                reason = "filing-open"
            elif not asked:
                reason = "refetch"
            else:
                reason = "filed-not-in-finmind" if filed else scan.filing_reason(code, season) or "no-source"
            yield season, "*", reason
        for field in FIELDS if season in stored else ():
            if stored[season].get(field) is not None:
                if (code, season, field) in disagreements:
                    yield season, field, held.get((code, season, field)) or (
                        "differs-from-mops" if evidence.final(season) else "filing-open")
                continue
            kind = "bs" if field in BALANCE else "cf" if field in CASH_FLOW else "pl"
            reason = unfiled(scan, code, season, kind)
            if reason is None:
                reason = held.get((code, season, field))
                if sources[season] != "finmind":
                    reason = reason or ("no-source" if asked else "refetch")
                elif reason is None and not evidence.final(season):
                    reason = "filing-open"
                elif reason is None and not asked:
                    reason = "refetch"
                elif reason is None and kind != "pl":
                    reason = statement_reasons.get((season, field), "no-source")
                elif reason is None:
                    # A MOPS pair without this line, or a season before tw.json / a line MOPS is not read for.
                    pair = filed and (season.endswith("Q1") or evidence.filed(code, shift(season, -1)))
                    reason = "no-line" if pair and field != "pretaxIncome" else "no-source"
            yield season, field, reason


def year_rows(code, evidence, document, held):
    """[(year, field or "*", reason)] of the last YEARS years, after the first stored one."""
    checked = (evidence.state["fetch"].get(code) or ("",))[0]
    periods = {item["end"][:4]: item for item in fin.read_section(document.get("annual"))[0]}
    if not periods:
        return
    for year in range(max(int(min(periods)), int(max(periods)) + 1 - YEARS), int(max(periods)) + 1):
        item, season = periods.get(str(year)), tw.season_key(year, 4)
        filed = evidence.filed(code, season)
        # Older answers were read before the annual cash flow could come from the full-year report.
        asked = evidence.answered(code, season) and checked > evidence.state["gapsSince"]
        for field in ("*",) if item is None else FIELDS:
            if item is not None and item["values"].get(field) is not None:
                continue
            if filed is False:
                reason = "not-filed"
            elif not evidence.final(season):
                reason = "filing-open"
            elif item is None:
                reason = ("filed-not-in-finmind" if filed else "no-source") if evidence.answered(code, season) else "refetch"
            elif field == "netIncome" and season in evidence.reread:
                reason = "income-refresh" if season in evidence.income_due else "income-unverified"
            elif field == "operatingCashFlow" and not asked:
                reason = "refetch"
            else:
                reason = held.get((code, season, field)) if field in BALANCE else None
                if reason is None:
                    reason = "no-line" if filed and field in ("revenue", "netIncome", "epsBasic") else "no-source"
            yield str(year), field, reason


def classify(documents, evidence, held, disagreements, *, scan=None):
    """The "gaps" record of every fetched stock (module notes), without the stocks that have none."""
    result = {}
    scan = scan or Scan(documents, evidence, evidence.state["mopsPages"])
    for code, (_, document) in sorted(documents.items()):
        if code not in evidence.state["fetch"]:
            continue
        rows = {}
        for found in (quarter_rows(code, scan, held, disagreements),
                      year_rows(code, evidence, document, held)):
            for period, field, reason in found:
                rows.setdefault((period, reason), []).append(field)
        if rows:
            groups = {}
            for (period, reason), fields in sorted(rows.items()):
                groups.setdefault((reason, ",".join(fields)), []).append(period)
            result[code] = [[",".join(periods), fields, REASONS[reason], reason]
                            for (reason, fields), periods in groups.items()]
    return result


def open_codes(gaps, reasons=("refetch",)):
    """Codes with a gap only another FinMind answer can close."""
    return {code for code, rows in gaps.items() if any(row[3] in reasons for row in rows)}


def summary(gaps):
    """{"class reason": periods} for the log and the dry run."""
    counts = Counter()
    for row in (row for rows in gaps.values() for row in rows):
        counts[f"{row[2]} {row[3]}"] += row[0].count(",") + 1
    return dict(sorted(counts.items()))


def load_documents(listing, out_dir):
    """{code: (symbol, document)} of the readable Taiwan files."""
    result = {}
    for code, symbol in listing.items():
        status, document = fin.load_document(os.path.join(out_dir, symbol + ".json"), symbol)
        if status == "ok" and document.get("market") == "TW":
            result[code] = (symbol, document)
    return result

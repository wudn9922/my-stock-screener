"""
Daily completeness check of every stored financial statement (data-status.json "financialsAudit"). Reads only: the gap
ledgers of the three repair jobs, and the files themselves, so a gap that no ledger mentions is still counted.

Three lanes: "us" (domestic), "foreign" (20-F / 40-F / 6-K issuers) and "tw". Every stock of the full universe list is
in exactly one group of one lane, the first that applies of
  stuck     a rule refused the figure or sources contradict each other: nothing fills it by itself
  queued    the system still asks for it, or waits for a report that is not due yet
  none      the sources were asked and have no such figure (asked again slowly)
  short     quarterly foreign filer without three years (12 usable quarters and 3 usable annuals)
  complete  no gap
A lane whose ledger does not exist yet is "unchecked" and has no numbers, never zero gaps.

Only a verdict with work=True is work the jobs can do now; "history" (one row a day, HISTORY_DAYS) keeps that count, so
that waiting for a company's next report never looks like a stalled queue.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))
import build_financials as fin  # noqa: E402
import build_financials_tw_finmind as statements  # noqa: E402
import build_fundamentals_tw_finmind as fmo  # noqa: E402
from build_valuation_us import finite_number, read_json  # noqa: E402
import foreign_statements as foreign  # noqa: E402
from refresh_financials_us_rotation import frame_quarters, gap_items, NEW_QUARTER_DAYS  # noqa: E402
from refresh_sec_eps_gaps import eligible  # noqa: E402
from sec_client import PENDING  # noqa: E402
import sec_history_heal as history_heal  # noqa: E402
import tw_statement_gaps as tw_gaps  # noqa: E402
from us_history_freshness import domestic_quarter_stale, quarter_observation  # noqa: E402

TAIPEI = timezone(timedelta(hours=8))
LANES = ("us", "foreign", "tw")
GROUPS = ("stuck", "queued", "none", "complete")
STUCK, QUEUED, NONE, COMPLETE = GROUPS
MAX_STUCK = 50
HISTORY_DAYS = 30
LATE_SESSIONS = 3               # a ledger older than this many trading days: the job stopped
TREND_RUNS = 5                  # runs of the job a queue may stay level
MIN_QUEUE, MIN_QUEUE_SHARE = 10, 0.01
MIN_DROP, MIN_DROP_SHARE = 3, 0.01
UNCHECKED_DAYS = 5


@dataclass(frozen=True)
class Verdict:
    group: str
    text: str
    work: bool = False
    depth: tuple[int, int] | None = None
    detail: str | None = None


# ---------------------------------------------------------------------------------------------
# What every ledger code means for the reader (tests/test_financials_audit.py: no code without a phrase)
# ---------------------------------------------------------------------------------------------
UNKNOWN = "原因尚未分類"
NOT_CHECKED = "有缺口，還沒輪到檢查"
UNREADABLE = "檔案損壞，讀不出來"
US_GAPS = {
    "no-concept": "公司沒有申報這個項目",
    "components-only": "銀行只申報細項，沒有總營收",
    "not-reported": "那一期的報表沒有列這個數字",
    "q4-eps-underivable": "年報沒有單獨的第四季每股盈餘",
    "not-derivable": "只有累計數字，算不出單季",
    "no-filed-period": "SEC 資料裡沒有那一期的數字",
    "filing-list-pending": "排隊核對 SEC 申報清單與原件",
    "calendar-change": "公司改過會計年度，期間對不齊",
    "pre-listing": "該期間尚未上市，不補入上市公司歷史",
    "predecessor": "該期間屬合併前的殼公司或前身",
    "year-recast": "公司重編過全年數字，拆不出單季",
    "no-company-facts": "SEC 沒有這家公司的財報數據",
    "not-filed-yet": "等公司交出新的報表",
    "short-history": "剛上市，SEC 上的報表還太少",
    "conflict": "已存的數字和 SEC 不一致",
    "unproven": "SEC 有數字，但無法證明是同一種算法",
    "scope-changed": "公司換過申報項目，前後數字接不起來",
    "share-basis": "股數基準不同，每股數字不能直接用",
    "reviewed-row": "那一期是人工核對過的，系統不自動改",
    "duplicate-quarter": "有兩筆日期太近的季報，要決定留哪一筆",
    "no-sec-ticker": "SEC 名冊找不到這個代號",
    "identity-mismatch": "SEC 回傳的是另一家公司",
    "unsupported-basis": "報表格式特殊，自動補件不支援",
    "invalid-facts": "SEC 資料格式異常，讀不出來",
}
US_GAP_GROUPS = {**dict.fromkeys(fin.SEC_GAPS_NONE, NONE), **dict.fromkeys(fin.SEC_GAPS_PENDING, QUEUED),
                 **dict.fromkeys(fin.SEC_GAPS_HELD, STUCK)}
# Why a file is not at SEC's newest quarter
US_QUARTERS = {
    **{code: US_GAPS[code] for code in ("no-sec-ticker", "no-company-facts", "unsupported-basis", "short-history",
                                        "identity-mismatch", "share-basis", "invalid-facts")},
    "quarter-not-filed": "SEC 尚無可對應的同季財報",
    "no-direct-quarter": "第四季沒有獨立季報，需另核對年報",
    "filing-conflict": "申報數字有衝突或不是同一份季報",
    "parent-unverified": "無法確認歸屬母公司的淨利",
    "diluted-eps-unverified": "同一份季報未能證明稀釋每股盈餘",
    "reviewed-row": "股別或股數基準待確認，保留原季報",
    "no-newer-quarter": "SEC 上也沒有更新的季報",
    "anchor-not-sec": "已存的季報不是來自 SEC，新季報接不上",
    "anchor-unverified": "無法確認已存的季報和 SEC 是同一份",
    "anchor-conflict": "已存的季報和 SEC 數字不一致",
    "quarter-gap": "新季報和已存的季報之間少了一季",
    "period-label": "季別對不上",
    "filing-unverified": "找不到能證明這一季數字的申報文件",
    "concept-changed": US_GAPS["scope-changed"],
    "restated": "公司重編過舊數字，新舊接不起來",
    "q4-unreconciled": "第四季和全年數字加不起來",
}
US_QUARTER_GROUPS = {"quarter-not-filed": QUEUED, "no-company-facts": NONE, "no-newer-quarter": NONE, "short-history": QUEUED}   # the others: stuck
SAME_COMPANY = "無法確認 SEC 上是不是同一家公司"
NO_USABLE = "SEC 的資料格式無法使用"
# A listed stock without a file (fill_us_sec_coverage.py's outcomes; other texts are errors of one payload)
US_FILES = {
    "investment-company": (NONE, "投資基金，沒有一般公司財報"),
    "registered-closed-end": (NONE, "封閉型基金，沒有一般公司的營收財報"),
    "royalty-trust": (NONE, "權利金信託，沒有一般公司的營收財報"),
    "bank-reports": (NONE, "銀行曾向美國存款保險機構申報財報"),
    "bank-occ-reports": (NONE, "銀行曾向美國貨幣監理署申報財報"),
    "filed-history-preserved": (STUCK, "新舊申報無法核對，保留已核實的財報"),
    "blank-check": (NONE, "空殼上市公司，沒有營運財報"),
    "asset-backed": (NONE, "資產證券化信託，沒有公司財報"),
    "no-periodic-filing": (NONE, "申報清單尚無可用定期財報"),
    "bdc-no-pair": (STUCK, "投資總收入與營運淨資產變動尚未核對"),
    "bdc-preserved": (STUCK, "新舊投資公司財報口徑不同，保留舊值"),
    "registration-unverified": (STUCK, "註冊申報的公司或財報尚未核實"),
    "successor-unverified": (STUCK, "合併前後財報無法分開，不採用舊數字"),
    "interim-unverified": (STUCK, "外國公司臨時申報尚未核實"),
    "no-facts": (NONE, US_GAPS["no-company-facts"]),
    "no-us-gaap": (NONE, US_GAPS["no-company-facts"]),
    "no-ifrs": (NONE, US_GAPS["no-company-facts"]),
    "ifrs-no-usable-facts": (NONE, "SEC 上沒有這家公司的可用數字"),
    "us-gaap-no-usable-facts": (NONE, "SEC 上沒有這家公司的可用數字"),
    "no-recent-report": (NONE, "SEC 上只有很舊的報表"),
    "short-history": (QUEUED, US_GAPS["short-history"]),
    "no-cik": (STUCK, US_GAPS["no-sec-ticker"]),
    "issuer-unverified": (STUCK, SAME_COMPANY),
    "name-differs": (STUCK, SAME_COMPANY),
    "foreign-filer": (STUCK, US_GAPS["unsupported-basis"]),
    "non-usd": (STUCK, US_GAPS["unsupported-basis"]),
    "currency-absent": (STUCK, US_GAPS["unsupported-basis"]),
    "revenue-scope-mismatch": (STUCK, "營收項目對不起來，不能自動建檔"),
    "not-us-key": (STUCK, NO_USABLE),
    PENDING: (QUEUED, "等確認有沒有拆股或併股"),
    "fetch-error": (QUEUED, "上次連線失敗，等下次再試"),
}
FOREIGN_NONE = "SEC 沒有更多資料"
FOREIGN = {
    "issuer-differs": US_GAPS["identity-mismatch"],
    "anchor-conflict": "已存的年報和 SEC 數字不一致",
    "anchor-unverified": "無法確認已存的年報和 SEC 是同一份",
    "fiscal-year-changed": US_GAPS["calendar-change"],
    "currency-unconfirmed": "財報疑似換了幣別，還沒有足夠證據",
    "currency-ready": "財報已換幣別，等你同意後重建",
    "currency-short-history": "財報換了幣別，新幣別的歷史太短",
    "currency-absent": "SEC 沒有這個幣別的數字",
    "quarters-exceed-year": "各季加總超過全年",
    "quarter-annual-mismatch": "各季加總和全年對不起來",
    "annual-off-cycle": "年報日期不在正常的年度結束日",
    "basis-unknown": "無法判斷公司用哪種會計準則",
    "no-facts": US_GAPS["no-company-facts"],
    "no-cik": US_GAPS["no-sec-ticker"],
    "invalid-facts": US_GAPS["invalid-facts"],
}
TW = {
    "not-filed": "公司那一期沒有申報",
    "half-year": "沒有前一期累計數可供核對，無法拆出這一季",
    "insurance-filing-unverified": "尚未核實該季申報的保險收入；保險服務結果不是營收",
    "no-source": "公開來源都沒有這個數字",
    "no-line": "官方報表沒有這一項",
    "monthly-confirms": "月營收證明這一季的數字正確，官方累計數改用了新算法",
    "filing-open": "申報期還沒結束",
    "refetch": "等下一輪重新抓取",
    "mops-unread": "等讀取公開資訊觀測站的報表",
    "income-refresh": "等官方損益表重新核對",
    "income-unverified": "缺少能核實損益數字的正式報表",
    "provisional": "官方數字還是初版，等定案",
    "filed-not-in-finmind": "官方已有報表，但資料商沒有收錄",
    "differs-from-mops": "已存的數字和官方差超過 2%",
    "neighbour-disagrees": "官方報表和前後季的數字對不上",
    "no-neighbour": "缺少前後季，無法核對官方數字",
    "mops-layout": "官方報表的格式讀不出來",
    "mops-page-disagrees": "官方報表整頁數字對不上，先不採用",
    "earlier-quarter-missing": "缺少前面的季度，算不出單季",
    "stored-disagrees": "前幾季的數字和官方不一致",
    "format-revenue": "金融業營收算法不同，不能直接用",
    "split-in-year": "年中有拆股或併股，每股盈餘不能直接算",
    "share-count": "年中股數有變動，每股盈餘算不準",
    "eps-disagrees": "每股盈餘和淨利對不起來",
    "negative-revenue": "官方營收是負數，需要確認",
    "corrected-cell": "這個數字以前更正過，系統不自動改",
}
TW_GROUPS = {tw_gaps.NONE: NONE, tw_gaps.PENDING: QUEUED, tw_gaps.PERSON: STUCK}
TW_WORK = ("refetch", "mops-unread", "income-refresh")


# ---------------------------------------------------------------------------------------------
# One stock → verdicts, the most telling of a group first
# ---------------------------------------------------------------------------------------------
def by_frequency(counts, verdict):
    return [verdict(code) for code, _ in sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))]


US_GAP_FIELDS = {
    "revenue": "營收", "netIncome": "淨利", "epsBasic": "基本每股盈餘", "epsDiluted": "稀釋每股盈餘",
    "totalAssets": "總資產", "equity": "股東權益", "operatingCashFlow": "營業現金流",
}


def gap_cell_text(target):
    """An exact blank cell, not a whole column, duplicate pair or unassigned period."""
    kind, _, rest = target.partition(":")
    end, _, field = rest.partition(":")
    if kind in ("q", "a") and field in US_GAP_FIELDS and fin.parse_day(end):
        return end, f"差 {end} {'單季' if kind == 'q' else '全年'}{US_GAP_FIELDS[field]}"
    return "", None


def us_gap(code, detail=None):
    if code is None:
        return Verdict(QUEUED, NOT_CHECKED, True)
    return Verdict(US_GAP_GROUPS.get(code, STUCK), US_GAPS.get(code, UNKNOWN), detail=detail)


def us_quarter(code):
    return Verdict(US_QUARTER_GROUPS.get(code, STUCK), US_QUARTERS.get(code, UNKNOWN))


def missing_us_file(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get("outcome"), str):
        return Verdict(QUEUED, "還沒有檔案，等系統查 SEC", True)
    if isinstance(entry.get("receipt"), dict):
        return Verdict(QUEUED, "SEC 已確認公司，等歷史資料")
    group, text = US_FILES.get(entry["outcome"], (STUCK, NO_USABLE))
    return Verdict(group, text, entry["outcome"] == "fetch-error")


def us_stock(key, document, item, entry, filed, today):
    """filed: newest quarter end in SEC's market-wide frames, or None."""
    found = []
    end, _ = quarter_observation(document)
    late = domestic_quarter_stale(document, today)
    newer = bool(end and filed and fin.days_between(end, filed) > NEW_QUARTER_DAYS)
    held = item.get(fin.SEC_MARKET_HELD_KEY)
    if not end:
        found.append(Verdict(STUCK, "檔案裡沒有任何季報"))
    elif not eligible(document, key):
        if late or newer:
            found.append(us_quarter("unsupported-basis"))
    elif late or newer:
        if held and not (newer and held == "no-newer-quarter"):
            found.append(us_quarter(held))
        elif late:
            found.append(Verdict(QUEUED, "季報過期，等系統補", True))
        else:       # every reporting season brings many of these at once: not a stalled queue
            found.append(Verdict(QUEUED, "SEC 有新季報，等系統補"))
    known = history_heal.codes_of(entry, document)
    current = history_heal.gaps(document, recent=True)
    details = {}
    for target in current:
        code = known.get(target)
        if US_GAP_GROUPS.get(code) != STUCK:
            continue
        end, text = gap_cell_text(target)
        if text and end > details.get(code, ("", None))[0]:
            details[code] = end, text
    return found + by_frequency(Counter(known.get(target) for target in current),
                                lambda code: us_gap(code, details.get(code, ("", None))[1]))


def foreign_stock(document, entry, today):
    unchecked = Verdict(QUEUED, NOT_CHECKED, True)
    if not document.get("currency"):
        return [Verdict(STUCK, "檔案沒有標示幣別，無法自動補")]
    if not isinstance(entry, dict):
        return [unchecked]
    state, reason = entry.get("state"), entry.get("reason")
    if state == "person":
        return [Verdict(STUCK, FOREIGN.get(reason, UNKNOWN))]
    sections = fin.read_sections(document)
    freq = entry.get("freq") or foreign.frequency(sections, today)
    if freq == "quarterly":
        # A balance-only placeholder or a trailing EPS point is not an income statement.
        def usable(rows):
            return len({r["end"] for r in rows if all(r["values"].get(k) is not None for k in ("revenue", "netIncome"))})
        quarters, years = usable(sections["quarterly"]), usable(sections["annual"])
        if quarters < 12 or years < 3:
            return [Verdict("short", "歷史太短", depth=(quarters, years))]
    gaps, _ = foreign.find_gaps(sections, freq, today)
    if not gaps:
        return []
    if state == "none":
        return [Verdict(NONE, FOREIGN.get(reason, UNKNOWN) if reason else FOREIGN_NONE)]
    if state == "pending" and entry.get("secAt"):
        return [Verdict(QUEUED, US_GAPS["not-filed-yet"])]
    return [unchecked]


def tw_gap(code):
    if code is None:
        return Verdict(QUEUED, NOT_CHECKED, True)
    return Verdict(TW_GROUPS.get(tw_gaps.REASONS.get(code), STUCK), TW.get(code, UNKNOWN), code in TW_WORK)


def tw_stock(symbol, document, rows, evidence):
    code = symbol.rsplit(".", 1)[0]
    fetched = evidence.state["fetch"].get(code)
    if document is None:
        return [tw_gap("no-source" if fetched and fetched[2] == "empty" else "refetch")]
    if not fetched:
        return [tw_gap(None)]
    found = []
    scan = tw_gaps.Scan({code: (symbol, document)}, evidence, evidence.state["mopsPages"])
    stored = scan.stored[code]
    due = fmo.due_season(evidence.today)
    if max(stored, default="") < due:
        if evidence.filed(code, due) is False:
            found.append(tw_gap("not-filed"))
        elif fetched[2] == "empty":
            found.append(tw_gap("no-source"))
        elif evidence.filed(code, due) and evidence.answered(code, due):
            found.append(tw_gap("filed-not-in-finmind"))
        else:
            found.append(tw_gap("refetch"))
    counts, known = Counter(), set()
    for periods, fields, _, reason in rows or ():
        cells = {(period, field) for period in periods.split(",") for field in fields.split(",")}
        known |= cells
        counts[reason] += len(cells)
    counts[None] = sum((period, field) not in known for found_rows in (
        tw_gaps.quarter_rows(code, scan, {}, ()), tw_gaps.year_rows(code, evidence, document, {}))
        for period, field, _ in found_rows)
    return found + by_frequency(+counts, tw_gap)


def chosen(verdicts):
    """The one verdict that places the stock."""
    for group in (*GROUPS[:-1], "short"):
        matching = [verdict for verdict in verdicts if verdict.group == group]
        if matching:
            return next((verdict for verdict in matching if verdict.work), matching[0])
    return Verdict(COMPLETE, "")


# ---------------------------------------------------------------------------------------------
# Lanes
# ---------------------------------------------------------------------------------------------
def checked_day(value, today):
    day = fin.parse_day(value[:10]) if isinstance(value, str) else None
    return day if day and day <= today else None


def listing(universe, market):
    """({key: market cap} of the full list, stocks of the list without a quote and therefore not in it)."""
    part = (universe.get("markets") or {}).get(market) if isinstance(universe, dict) else None
    if not isinstance(part, dict) or part.get("scope") != "full":
        return {}, 0
    fields = universe.get("fields") or []
    at = fields.index("marketCap") if "marketCap" in fields else None
    symbol_at = fields.index("symbol") if "symbol" in fields else 0
    rows = [row for row in part.get("rows") or [] if isinstance(row, list) and len(row) > max(symbol_at, at or 0)]
    keys = {fin.financials_key(row[symbol_at]): finite_number(row[at]) or 0 if at is not None else 0 for row in rows}
    keys.pop(None, None)
    listed = (part.get("counts") or {}).get("listed")
    return keys, max(0, listed - len(keys)) if type(listed) is int else 0


def lane(lane_id, day, stocks, warnings):
    """stocks: {key: (market cap, Verdict)}."""
    groups = Counter(verdict.group for _, verdict in stocks.values())
    reasons = {group: Counter(verdict.text for _, verdict in stocks.values() if verdict.group == group)
               for group in GROUPS[:-1]}
    stuck = sorted((-cap, key, f"{verdict.text} · {verdict.detail}" if verdict.detail else verdict.text)
                   for key, (cap, verdict) in stocks.items() if verdict.group == STUCK)
    short = sorted((-cap, key, *verdict.depth) for key, (cap, verdict) in stocks.items() if verdict.depth)
    return {
        "id": lane_id, "checkedOn": day.isoformat(), "total": len(stocks),
        "groups": {**{group: groups[group] for group in GROUPS}, **({"short": groups["short"]} if groups["short"] else {})},
        **({"shortHistory": [[key, quarters, years] for _, key, quarters, years in short[:MAX_STUCK]]}
           if groups["short"] else {}),
        "reasons": {group: [[text, count] for text, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
                    for group, counts in reasons.items()},
        "stuck": [[key, text] for _, key, text in stuck[:MAX_STUCK]],
        "warnings": warnings,
        "work": sum(verdict.work for _, verdict in stocks.values()),
    }


def unchecked(lane_id, total):
    return {"id": lane_id, "checkedOn": None, "total": total, "groups": None, "reasons": None, "stuck": [], "warnings": []}


def warning(level, text):
    return {"level": level, "text": text}


def sec_hold(status):
    texts = {"source-hold": "SEC 拒絕或中斷連線，上次檢查沒有做完，既有資料保留。",
             "no-contact": "上次檢查沒有連上 SEC，沒有補到任何資料。",
             "running": "上次檢查跑到一半就中斷了。"}
    return [warning("late", texts[status])] if status in texts else []


def us_lanes(report, universe, today):
    keys, outside = listing(universe, "US")
    index = read_json(str(report / "financials/index.json"))
    index = index if isinstance(index, dict) else {}
    items = index.get("items") if isinstance(index.get("items"), dict) else {}
    rotation = index.get(fin.SEC_MARKET_ROTATION_KEY)
    rotation = rotation if isinstance(rotation, dict) and isinstance(index.get(fin.SEC_GAPS_KEY), dict) else {}
    coverage = index.get(fin.FOREIGN_COVERAGE_KEY)
    coverage = coverage if isinstance(coverage, dict) and isinstance(coverage.get("files"), dict) else {}
    days = {"us": checked_day(rotation.get("checkedOn"), today), "foreign": checked_day(coverage.get("checkedOn"), today)}
    checks = index.get(fin.SEC_NEW_FILES_KEY)
    files = checks.get("files") if isinstance(checks, dict) and isinstance(checks.get("files"), dict) else {}
    frames, known = frame_quarters(report, today) or {}, gap_items(index)
    stocks = {"us": {}, "foreign": {}}
    for key, cap in keys.items() if any(days.values()) else ():
        state, document = fin.load_document(str(report / "financials" / f"{key}.json"), key)
        entry = files.get(key)
        receipt = entry.get("receipt") if isinstance(entry, dict) else None
        abroad = fin.foreign_filer(document) if state == "ok" else (
            key in fin.FOREIGN_MANUAL or isinstance(receipt, dict) and receipt.get("foreign") is True)
        if state == "missing":
            verdicts = [missing_us_file(entry)]
        elif state != "ok":
            verdicts = [Verdict(STUCK, UNREADABLE)]
        elif abroad:
            verdicts = foreign_stock(document, coverage.get("files", {}).get(key), today)
        else:
            item = items.get(key)
            verdicts = us_stock(key, document, item if isinstance(item, dict) else {}, known.get(key), frames.get(key), today)
        stocks["foreign" if abroad else "us"][key] = cap, chosen(verdicts)
    holds = {"us": sec_hold(rotation.get("status")), "foreign": sec_hold(coverage.get("status"))}
    return [lane(name, days[name], stocks[name], holds[name]) if days[name] and stocks[name]
            else unchecked(name, len(stocks[name]) or None) for name in ("us", "foreign")], outside


def format_holds(gaps, pages):
    """MOPS changed its layout, or a whole report contradicts the files. One company's odd row is only its own gap."""
    affected = Counter(reason for rows in gaps.values() for reason in {row[3] for row in rows})
    unread = any(isinstance(page, dict) and page.get("status") == "mops-layout" for page in pages.values())
    result = []
    if affected["mops-layout"] and unread:
        result.append(warning("late", f"公開資訊觀測站的報表格式可能改了，{affected['mops-layout']:,} 檔的缺口暫時補不了。"))
    if affected["mops-page-disagrees"]:
        result.append(warning("late", "公開資訊觀測站有報表整頁數字和已存資料對不上，"
                                      f"{affected['mops-page-disagrees']:,} 檔先不採用。"))
    return result


def tw_lane(report, universe, today):
    keys, outside = listing(universe, "TW")
    folder = report / "fundamentals"
    try:
        document = read_json(str(folder / statements.STATE_FILE))
        state = statements.load_state(document)
    except statements.StoreError:
        document, state = None, statements.empty_state()
    day = checked_day(document.get("gapsCheckedOn") or document.get("generatedAt"), today) if state["gapsSince"] else None
    if not day or not keys:
        return unchecked("tw", len(keys) or None), outside
    evidence = tw_gaps.Evidence(read_json(str(folder / "tw.json")), read_json(str(folder / "tw-mops-backfill.json")),
                                state, today)
    stocks = {}
    for key, cap in keys.items():
        status, stored = fin.load_document(str(report / "financials" / f"{key}.json"), key)
        code = key.rsplit(".", 1)[0]
        verdicts = ([Verdict(STUCK, UNREADABLE)] if status == "corrupt"
                    else tw_stock(key, stored, state["gaps"].get(code), evidence))
        stocks[key] = cap, chosen(verdicts)
    listed = {key.rsplit(".", 1)[0] for key in keys}
    gaps = {code: rows for code, rows in state["gaps"].items() if code in listed}
    return lane("tw", day, stocks, format_holds(gaps, state["mopsPages"])), outside


# ---------------------------------------------------------------------------------------------
# Is the repair still working?
# ---------------------------------------------------------------------------------------------
def past_rows(previous, today):
    """The valid stored rows before today, oldest first: {"date", lane: [ledger day, queued, work] or None}."""
    rows = previous.get("history") if isinstance(previous, dict) else None
    result = {}
    for row in rows if isinstance(rows, list) else ():
        day = fin.parse_day(row.get("date")) if isinstance(row, dict) else None
        if day and 0 < (today - day).days < HISTORY_DAYS:
            result[row["date"]] = {"date": row["date"], **{name: row[name] if (
                isinstance(row.get(name), list) and len(row[name]) == 3 and fin.parse_day(row[name][0])
                and all(type(n) is int and n >= 0 for n in row[name][1:])) else None for name in LANES}}
    return [result[day] for day in sorted(result)]


def trend(entry, rows):
    """The queue of TREND_RUNS runs ago, and a warning when the work in it has not shrunk since."""
    runs = {row[entry["id"]][0]: row[entry["id"]] for row in rows if row[entry["id"]]}      # last row of each run
    runs = [run for _, run in sorted(runs.items()) if run[0] < entry["checkedOn"]][-TREND_RUNS:]
    if not runs:
        return None, []
    before = {"date": runs[0][0], "queued": runs[0][1]}
    floor = max(MIN_QUEUE, MIN_QUEUE_SHARE * entry["total"])
    peak = max(run[2] for run in runs)
    drop = max(MIN_DROP, MIN_DROP_SHARE * peak)
    if len(runs) < TREND_RUNS or min(runs[0][2], entry["work"]) <= floor or entry["work"] <= peak - drop:
        return before, []
    start, end = runs[0][2], entry["work"]
    change = "反而變多" if end > start else "沒有變少" if end == start else "僅小幅減少"
    return before, [warning("late", f"該補的清單最近 {TREND_RUNS} 次檢查{change}（{start:,} 檔 → {end:,} 檔）。")]


def judged(entry, rows, sessions_behind):
    if entry["checkedOn"] is None:
        name = entry["id"]
        if any(row[name] for row in rows):
            entry["warnings"].append(warning("stale", "先前的檢查紀錄或股票名單不見了，目前無法確認缺口。"))
        elif len(rows) >= UNCHECKED_DAYS:
            entry["warnings"].append(warning("late", f"已經 {len(rows)} 天沒有任何檢查紀錄。"))
    else:
        behind = sessions_behind(entry["id"], entry["checkedOn"])
        if behind > LATE_SESSIONS:
            entry["warnings"].insert(0, warning("stale", f"自動補件已經 {behind} 個交易日沒有執行，下面是舊的紀錄。"))
        entry["before"], level = trend(entry, rows)
        entry["warnings"] += level
    levels = {item["level"] for item in entry["warnings"]}
    entry["status"] = ("stale" if "stale" in levels else "late" if levels
                       else "unchecked" if entry["checkedOn"] is None else "ok")
    return entry


def audit(report, now, sessions_behind, previous=None):
    """
    report: docs/report. sessions_behind(lane, ISO day): completed trading days the job has missed since.
    previous: the "financialsAudit" of the last data-status.json, which holds the history.
    """
    report, today = Path(report), now.astimezone(timezone.utc).date()
    local = now.astimezone(TAIPEI).date()
    rows = past_rows(previous, local)
    result = {"version": 1, "checkedAt": now.isoformat()}
    try:
        universe = read_json(str(report / "universe.json"))
        abroad_and_home, us_outside = us_lanes(report, universe, today)
        taiwan, tw_outside = tw_lane(report, universe, today)
        entries = [judged(entry, rows, sessions_behind) for entry in (*abroad_and_home, taiwan)]
        result["unquoted"] = {"US": us_outside, "TW": tw_outside}
    except Exception as error:  # noqa: BLE001 - a broken input must show here, never cost the rest of the page
        print(f"::warning::Financial statement audit failed ({type(error).__name__}: {error})")
        entries = [{**unchecked(name, None), "status": "late", "warnings": [
            warning("late", "這次檢查沒有做完，無法確認缺口。")]} for name in LANES]
    row = {"date": local.isoformat(), **{entry["id"]: entry["checkedOn"] and [
        entry["checkedOn"], entry["groups"][QUEUED], entry.pop("work")] for entry in entries}}
    return {**result, "lanes": entries, "history": [*rows, row]}

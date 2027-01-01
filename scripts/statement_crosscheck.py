"""
Daily comparison of published figures that must agree (data-status.json "statementCrossCheck"). Reads only.

financials_audit.py counts what is missing; this counts what contradicts: a year against the exchange's own total or the
sum of its quarters, the annual EPS of two files, the market value against the filed share count. Each check has known,
harmless leftovers (restated years, share classes), so a level means nothing: only a check that suddenly finds more than
it did in the last week is an alert, and "since" lets the watchdog tell about it once.
"""
from __future__ import annotations

from datetime import timedelta, timezone
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "atlas/scripts"))
from scripts import us_market_cap_basis as cap_basis  # noqa: E402
import build_financials as fin  # noqa: E402
import sec_q4_repair  # noqa: E402
import build_financials_tw_finmind as statements  # noqa: E402
import build_fundamentals_tw as tw  # noqa: E402
from build_valuation_us import finite_number, read_json, us_annual_pe  # noqa: E402

# US ADSs of 10-K filers: the file is per ordinary share, Yahoo and the quote per ADS (the site converts, usAds.ts)
ADS_SHARES = {symbol: entry["shares"] for symbol, entry in json.loads(
    (Path(__file__).resolve().parents[1] / "config/us-ads-ratios.json").read_text(encoding="utf-8"))["ratios"].items()}
TAIPEI = timezone(timedelta(hours=8))
YEARS = 3                       # newest years compared
MAX_LISTED = 10
HISTORY_DAYS = 30
BASE_DAYS = 7                   # an alert compares with the lowest count of these days
MIN_RISE, RISE_SHARE = 5, 0.25
ALERT_DAYS = 3                  # shown and reported this long, unless the count falls back
# id: (what is compared, as the reader sees it)
CHECKS = {
    "tw-official": "台股：全年營收、淨利和公開資訊觀測站不同",
    "us-year": "美股：四季加總和全年營收、淨利不同",
    "us-sign": "美股：淨利和每股盈餘一正一負",
    "us-annual-eps": "美股：本益比用的年度每股盈餘和財報不同",
    "us-shares": "美股：市值換算的股數和財報股數差很多",
}


def off(ours, theirs, share, floor=0.0):
    return abs(ours - theirs) > max(floor, share * max(abs(ours), abs(theirs)))


class Rows:
    """Values of one section of a financials file."""

    def __init__(self, document, kind):
        block = document.get(kind) if isinstance(document.get(kind), dict) else {}
        self.block, self.ends = block, block.get("end") or []

    def value(self, name, i):
        column = (self.block.get("values") or {}).get(name) or []
        return finite_number(column[i]) if i < len(column) else None

    def eps(self, i):
        diluted = self.value("epsDiluted", i)
        return self.value("epsBasic", i) if diluted is None else diluted

    def label(self, name, i):
        column = self.block.get(name) or []
        return column[i] if i < len(column) else None


def money(value):
    return f"{value / 1e8:,.2f} 億"


def taiwan(document, official):
    """{check: (compared, text of the newest difference or None)}"""
    annual, found, compared = Rows(document, "annual"), None, False
    for i in range(len(annual.ends))[-YEARS:]:
        row = official.get(annual.ends[i][:4] + "Q4")
        if not row or row[3] & tw.FLAG_OPENAPI:
            continue
        for name, label, amount in (("revenue", "營收", row[0]), ("netIncome", "淨利", row[2])):
            ours = annual.value(name, i)
            if ours is None or amount is None:
                continue
            compared = True
            if off(ours, amount * 1000, 0.03, 5e6):
                found = f"{annual.ends[i][:4]} 年{label} {money(ours)}，官方 {money(amount * 1000)}"
    return {"tw-official": (compared, found)}


def newest_shares(quarterly):
    for i in reversed(range(len(quarterly.ends))[-2:]):
        shares, eps, income = quarterly.value("dilutedShares", i), quarterly.eps(i), quarterly.value("netIncome", i)
        if not shares and eps and income and eps * income > 0 and abs(eps) >= 0.1:
            shares = income / eps
        if shares and shares > 0:
            return shares
    return None


def american(document, record, market_cap, price, per_ads=1, cap_review=None, price_date=None):
    annual, quarterly = Rows(document, "annual"), Rows(document, "quarterly")
    result = {name: [False, None] for name in CHECKS if name.startswith("us-")}

    def note(name, text):
        result[name][0] = True
        result[name][1] = text or result[name][1]

    for i in range(len(annual.ends))[-YEARS:]:
        year, income, eps = annual.ends[i], annual.value("netIncome", i), annual.eps(i)
        if income and eps and abs(eps) >= 0.05:
            note("us-sign", (income > 0) != (eps > 0) and f"{year}：淨利 {money(income)}，每股 {eps:g}")
        quarters = [j for j in range(len(quarterly.ends)) if annual.label("fy", i) and quarterly.label("fy", j) == annual.label("fy", i)]
        for name, label in (("revenue", "營收"), ("netIncome", "淨利")):
            total, parts = annual.value(name, i), [quarterly.value(name, j) for j in quarters]
            if total is not None and len(parts) == 4 and None not in parts:
                if (annual.label("yearBasis", i) or {}).get(name) == "A-recast-annual":
                    note("us-year", None)
                    continue
                marker = quarterly.label("secFilingBasis", quarters[-1]) or {}
                if (marker.get("q4Evidence") and [quarterly.label("fq", j) for j in quarters] == [1, 2, 3, 4]
                        and sec_q4_repair.explained(marker, name, total, parts,
                                [quarterly.label("secEnd", j) or quarterly.ends[j] for j in quarters],
                                annual.label("secEnd", i) or year)):
                    note("us-year", None)
                    continue
                floor = max(1e6, 0.01 * abs(annual.value("revenue", i) or 0))
                note("us-year", off(total, sum(parts), 0.05, floor) and f"{year} {label}：全年 {money(total)}，四季 {money(sum(parts))}")
    record = record if isinstance(record, dict) else {}
    stated, end = finite_number(record.get("epsAnnual")), record.get("annualPeriodEnd")
    if stated is not None and end in annual.ends:
        i = annual.ends.index(end)
        ours = [value * per_ads for value in (annual.value("epsDiluted", i), annual.value("epsBasic", i)) if value is not None]
        if (record.get("annualAssessment") or {}).get("reason") == "split-adjusted":
            # Compare a verified current-basis P/E to a current-basis filed EPS. The marker
            # alone never silences a discrepancy: reproduce the factor from the financials file.
            filed = us_annual_pe.AnnualRow(document, i)
            raw = filed.filed("epsDiluted")
            if raw is not None:
                verified = us_annual_pe.adjusted_eps(document, filed, raw, price_date or record.get("asOf"),
                                                     {"price": price, "marketCap": market_cap})
                if verified is not None:
                    ours = [verified * per_ads]
        if ours:
            note("us-annual-eps", all(off(value, stated, 0.05, 0.05) for value in ours) and f"{end}：{stated:g}，財報 {ours[0]:g}")
    shares = newest_shares(quarterly)
    if cap_basis.confirmed(cap_review, market_cap, price, price_date):
        note("us-shares", None)  # independently priced SEC cover classes; no weighted EPS denominator
    elif shares and market_cap and price:
        gap = market_cap / price / shares * per_ads
        note("us-shares", abs(math.log(gap)) > math.log(1.35) and f"市值 ÷ 股價是財報股數的 {gap:.3g} 倍；與申報封面的股數口徑未確認")
    return {name: tuple(pair) for name, pair in result.items()}


def compare(report):
    """{check: [compared, [(-market value, symbol, text)]]}"""
    universe = read_json(str(report / "universe.json"))
    fields = universe["fields"]
    at = {name: fields.index(name) for name in ("symbol", "close", "marketCap")}
    official = statements.mops_rows(read_json(str(report / "fundamentals/tw.json")))
    valuation = (read_json(str(report.parent / "atlas/valuation/us.json")) or {}).get("items") or {}
    if not official or not valuation:
        raise ValueError("no official or valuation figures")
    result = {name: [0, []] for name in CHECKS}
    for market in ("TW", "US"):
        part = universe["markets"][market]
        if part.get("scope") != "full" or not part.get("rows"):
            raise ValueError(f"no full {market} list")
        for row in part["rows"]:
            symbol, price, cap = (row[at[name]] for name in ("symbol", "close", "marketCap"))
            key = fin.financials_key(symbol)
            document = read_json(str(report / "financials" / f"{key}.json")) if key else None
            if not isinstance(document, dict) or document.get("market") != market:
                continue
            if market == "TW":
                found = taiwan(document, official.get(symbol.split(".")[0]) or {})
            elif document.get("currency") == "USD" and not fin.foreign_filer(document):
                found = american(document, valuation.get(symbol), finite_number(cap), finite_number(price),
                                 ADS_SHARES.get(symbol, 1), (part.get("marketCapReview") or {}).get(symbol),
                                 row[fields.index("asOf")] if "asOf" in fields else part.get("asOf"))
            else:
                continue            # filed in another currency or per ordinary share: nothing to compare one to one
            for name, (compared, text) in found.items():
                result[name][0] += compared
                if text:
                    result[name][1].append((-(finite_number(cap) or 0), symbol, text))
    return result


def past_rows(previous, today):
    rows = previous.get("history") if isinstance(previous, dict) else None
    result = {}
    for row in rows if isinstance(rows, list) else ():
        day = fin.parse_day(row.get("date")) if isinstance(row, dict) else None
        if day and 0 < (today - day).days < HISTORY_DAYS:
            result[row["date"]] = {"date": row["date"], **{
                name: row[name] for name in CHECKS if type(row.get(name)) is int and row[name] >= 0}}
    return [result[day] for day in sorted(result)]


def alert(name, count, rows, before, today):
    """{"since", "from"} while the check finds clearly more than the lowest count of the days before, else None."""
    recent = [row[name] for row in rows if name in row and (today - fin.parse_day(row["date"])).days <= BASE_DAYS]
    old = before.get("alert") if isinstance(before, dict) else None
    since = fin.parse_day(old.get("since")) if isinstance(old, dict) else None
    base = old.get("from") if since and type(old.get("from")) is int else min(recent, default=None)
    if base is None or count < base + max(MIN_RISE, math.ceil(RISE_SHARE * base)):
        return None
    if since is None:
        # A rise already reported stays in the lower days of the week: it is new only against the last day too.
        last = recent[-1]
        if count < last + max(MIN_RISE, math.ceil(RISE_SHARE * last)):
            return None
        since = today
    return {"since": since.isoformat(), "from": base} if 0 <= (today - since).days < ALERT_DAYS else None


def check(report, now, previous=None):
    report, today = Path(report), now.astimezone(TAIPEI).date()
    rows = past_rows(previous, today)
    stored = previous.get("checks") if isinstance(previous, dict) else None
    before = {item.get("id"): item for item in stored if isinstance(item, dict)} if isinstance(stored, list) else {}
    try:
        found = compare(report)
    except Exception as error:  # noqa: BLE001 - a broken input must show here, never cost the rest of the page
        print(f"::warning::Statement cross-check failed ({type(error).__name__}: {error})")
        return {"version": 1, "checkedAt": now.isoformat(), "checks": None, "history": rows}
    checks = []
    for name, label in CHECKS.items():
        compared, listed = found[name]
        checks.append({"id": name, "label": label, "compared": compared, "off": len(listed),
                       "alert": alert(name, len(listed), rows, before.get(name), today),
                       "largest": [[symbol, text] for _, symbol, text in sorted(listed)[:MAX_LISTED]]})
    # A check without data is no count of zero: the figures' return would look like a rise.
    row = {"date": today.isoformat(), **{item["id"]: item["off"] for item in checks if item["compared"]}}
    return {"version": 1, "checkedAt": now.isoformat(), "checks": checks, "history": [*rows, row]}

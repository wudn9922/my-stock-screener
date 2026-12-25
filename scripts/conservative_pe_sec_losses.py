"""What a US bank or insurer loses in its own bad years, from its SEC-filed figures.

The project's statements have no line for credit losses, claims or net interest income, so a bank or insurer had only
the size of its past bad years. `summary` keeps three yearly ratios from SEC's companyfacts (one request a quarter,
made by conservative_pe_sec_releases): credit-loss provisions and net interest income to total assets, and claims to
earned premiums. `receipts` computes what net income loses when the ratio returns to the company's own bad year.
"""

from __future__ import annotations

import datetime as dt
import math

from scripts import conservative_pe_quantitative as quantitative

# Newer names first; a period is read under the first name that reports it.
PROVISION = ("ProvisionForLoanLeaseAndOtherLosses", "ProvisionForCreditLossExpenseReversal", "CreditLossExpenseReversal",
             "FinancingReceivableCreditLossExpenseReversal",
             "FinancingReceivableExcludingAccruedInterestCreditLossExpenseReversal",
             "ProvisionForLoanAndLeaseLosses", "ProvisionForLoanLossesExpensed")
CLAIMS = ("PolicyholderBenefitsAndClaimsIncurredNet", "IncurredClaimsPropertyCasualtyAndLiability")
PREMIUMS = ("PremiumsEarnedNet", "PremiumsEarnedNetPropertyAndCasualty")
SPREAD = ("InterestIncomeExpenseNet",)
ASSETS = ("Assets",)
YEARS, MIN_YEARS = 10, 5
LOSS_SOURCE, SPREAD_SOURCE = "official-quarterly-losses", "official-quarterly-spread"
KINDS = {"credit": ("loss-year", LOSS_SOURCE), "claims": ("loss-year", LOSS_SOURCE), "spread": ("spread-year", SPREAD_SOURCE)}


def day(value):
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def periods(facts, names):
    """{(start or None, end): value} in US dollars, the latest filing's figure for each period."""
    found = {}
    for rank, name in enumerate(names):
        rows = ((facts.get(name) or {}).get("units") or {}).get("USD") if isinstance(facts.get(name), dict) else None
        for row in rows if isinstance(rows, list) else ():
            end, start, value = day(row.get("end")), day(row.get("start")), row.get("val")
            if end is None or type(value) not in (int, float) or not math.isfinite(value):
                continue
            order = (-rank, str(row.get("filed", "")))
            if (start, end) not in found or order > found[start, end][0]:
                found[start, end] = (order, value)
    return {key: value for key, (_, value) in found.items()}


def yearly(flows):
    """({fiscal year end: amount}, (newest quarter end, amount of the four quarters to it) or None)."""
    years = {end: value for (start, end), value in flows.items() if start and 350 <= (end - start).days <= 380}
    if not years:
        return {}, None
    newest = max(end for start, end in flows if start)
    if newest in years:
        return years, (newest, years[newest])
    last = max(years)
    # Year to date, plus last year, less the same part of last year.
    current = [(start, value) for (start, end), value in flows.items() if end == newest and start and abs((start - last).days) <= 7]
    before = [value for (start, end), value in flows.items() if start and current
              and abs((newest - end).days - 365) <= 8 and abs((current[0][0] - start).days - 365) <= 8]
    if len(current) != 1 or not before or not 80 <= (newest - last).days <= 285:
        return years, None
    return years, (newest, years[last] + current[0][1] - before[0])


def ratio_history(top, bottom, stock):
    """{"years": [[end, amount, base], …], "now": [end, amount, base]} for the ratio's yearly values, or None."""
    years, now = yearly(top)
    if stock:
        bases = {end: value for (start, end), value in bottom.items() if start is None}
        latest = bases.get(now[0]) if now else None
    else:
        bases, newest = yearly(bottom)
        latest = newest[1] if now and newest and newest[0] == now[0] else None
    rows = [[end.isoformat(), years[end], bases[end]] for end in sorted(years) if bases.get(end) and bases[end] > 0][-YEARS:]
    if now is None or not latest or latest <= 0 or len(rows) < MIN_YEARS:
        return None
    return dict(years=rows, now=[now[0].isoformat(), now[1], latest])


def summary(companyfacts):
    """The ratios this company reports, by name; {} when it is neither a bank nor an insurer."""
    facts = (companyfacts.get("facts") or {}).get("us-gaap") if isinstance(companyfacts, dict) else None
    if not isinstance(facts, dict):
        return {}
    assets = periods(facts, ASSETS)
    found = {"credit": ratio_history(periods(facts, PROVISION), assets, True),
             "claims": ratio_history(periods(facts, CLAIMS), periods(facts, PREMIUMS), False),
             "spread": ratio_history(periods(facts, SPREAD), assets, True)}
    return {name: row for name, row in found.items() if row}


def valid(data):
    """The cached summary is well formed."""
    def pair(row):
        return (isinstance(row, list) and len(row) == 3 and day(row[0]) is not None
                and all(type(v) in (int, float) and math.isfinite(v) for v in row[1:]) and row[2] > 0)
    return isinstance(data, dict) and all(
        name in KINDS and isinstance(row, dict) and pair(row.get("now")) and isinstance(row.get("years"), list)
        and MIN_YEARS <= len(row["years"]) <= YEARS and all(pair(year) for year in row["years"])
        for name, row in data.items())


def receipts(public, data, today, *, financials=None):
    """At most one row for losses or claims and one for the interest margin back at the company's own bad year."""
    url, found = quantitative.trend_url(public), quantitative.quarter_columns(public, ("netIncome", "pretaxIncome"), financials)
    if public.get("market") != "US" or url is None or found is None or not valid(data):
        return []
    end = found[0][-1]
    net, pretax = (column[1:] for column in found[1])
    if None in net + pretax or min(sum(net), sum(pretax)) <= 0 or not 0 <= (today - end).days <= quantitative.TREND_MAX_AGE_DAYS:
        return []
    kept = min(1.0, max(.6, sum(net) / sum(pretax)))
    rows, order = {}, sorted(data, key=lambda name: name != "claims")  # an insurer's few loan losses are not its business
    for name in order:
        kind, source = KINDS[name]
        now, years = data[name]["now"], data[name]["years"]
        if kind in rows or abs((day(now[0]) - end).days) > 7:
            continue
        if name == "claims" and now[1] < .2 * sum(pretax):
            continue  # a small insurance arm
        sign = 1 if kind == "loss-year" else -1
        ratios = [amount / base for _, amount, base in years]
        level = now[1] / now[2]
        last = sorted(range(len(ratios)), key=lambda i: -sign * ratios[i])[1]  # the second worst year: it came near this twice
        bad = ratios[last]
        raw = sign * (bad - level) * now[2] * kept / sum(net)
        if raw < quantitative.MARGIN_MIN_SHARE or raw > quantitative.HISTORY_CAP and kind == "spread-year":
            continue
        share = round(min(quantitative.HISTORY_CAP, raw), 3)
        number = f"{share * 100:.1f}%"
        label = {"credit": "呆帳提存占總資產", "claims": "理賠占保費收入", "spread": "淨利息收入占總資產"}[name]
        amount = {"credit": "呆帳提存", "claims": "理賠和給付", "spread": "淨利息收入"}[name]
        digits = 1 if name == "claims" else 2
        excerpt = (f"依公司向美國證管會申報、截至 {end} 的數字計算（程式計算）：近四季{amount} {now[1] / 1e6:,.0f} 百萬美元，{label} {level * 100:.{digits}f}%；"
                   f"過去 {len(ratios)} 個年度中第二差的是 {years[last][0][:4]} 年度的 {bad * 100:.{digits}f}%（{years[last][1] / 1e6:,.0f} 百萬美元）；"
                   f"假設回到這個壞年份的水準、其他不變，淨利約少 {number}" + ("（以五成為上限）" if raw > quantitative.HISTORY_CAP else "")
                   + "。這是假設，不代表已經發生。")
        rows[kind] = quantitative.source_row(kind, source, url, end.isoformat(), excerpt, number, share,
                                             period=f"{end.year}Q{(end.month - 1) // 3 + 1}")
    return [rows[kind] for kind in ("loss-year", "spread-year") if kind in rows]

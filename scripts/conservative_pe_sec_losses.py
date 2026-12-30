"""What a US bank or insurer loses in its own bad years, from its SEC-filed figures.

The project's statements have no line for credit losses, claims or net interest income, so a bank or insurer had only
the size of its past bad years. `summary` keeps three yearly ratios from SEC's companyfacts (one request a quarter,
made by conservative_pe_sec_releases): credit-loss provisions and net interest income to total assets, and claims to
earned premiums. `receipts` computes what net income loses when the ratio returns to the company's own bad year.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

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


UTILITY_SICS = {"4911", "4922", "4923", "4924", "4931", "4932", "4941"}
DEPRECIATION = ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                "UtilitiesOperatingExpenseDepreciationAndAmortization", "Depreciation")
INTEREST = ("InterestExpense", "InterestExpenseNonoperating", "InterestAndDebtExpense")


def two_years(facts, names):
    """Keep both trailing years under one tag, including both YTD bridges."""
    for name in names:
        flows = periods(facts, (name,))
        _, now = yearly(flows)
        if now:
            _, before = yearly({k: v for k, v in flows.items() if (now[0] - k[1]).days >= 350})
            if before and 350 <= (now[0] - before[0]).days <= 380 and min(now[1], before[1]) >= 0:
                yield now, before


def summary(companyfacts, sic=None):
    """The ratios this company reports, by name; {} when it is neither a bank nor an insurer."""
    facts = (companyfacts.get("facts") or {}).get("us-gaap") if isinstance(companyfacts, dict) else None
    if not isinstance(facts, dict):
        return {}
    if str(sic) in UTILITY_SICS:
        for dep in two_years(facts, DEPRECIATION):
            for interest in two_years(facts, INTEREST):
                if all(a[0] == b[0] for a, b in zip(dep, interest, strict=True)):
                    return {"rate-lag": {key: [a[0].isoformat(), a[1], b[1]]
                                         for key, a, b in zip(("now", "before"), dep, interest, strict=True)}}
        return {}
    assets = periods(facts, ASSETS)
    found = {"credit": ratio_history(periods(facts, PROVISION), assets, True),
             "claims": ratio_history(periods(facts, CLAIMS), periods(facts, PREMIUMS), False),
             "spread": ratio_history(periods(facts, SPREAD), assets, True)}
    return {name: row for name, row in found.items() if row}


def valid(data):
    """The cached summary is well formed."""
    def pair(row, utility=False):
        return (isinstance(row, list) and len(row) == 3 and day(row[0]) is not None
                and all(type(v) in (int, float) and math.isfinite(v) for v in row[1:]) and (min(row[1:]) >= 0 if utility else row[2] > 0))
    if isinstance(data, dict) and "rate-lag" in data:
        row = data["rate-lag"]
        return (len(data) == 1 and isinstance(row, dict) and pair(row.get("now"), True) and pair(row.get("before"), True)
                and 350 <= (day(row["now"][0]) - day(row["before"][0])).days <= 380)
    return isinstance(data, dict) and all(
        name in KINDS and isinstance(row, dict) and pair(row.get("now")) and isinstance(row.get("years"), list)
        and MIN_YEARS <= len(row["years"]) <= YEARS and all(pair(year) for year in row["years"])
        for name, row in data.items())


def spread_year_net_declined(public, stamp, financials=None):
    """The selected SEC interest-margin year actually earned less than its preceding non-loss year.

    Match an annual record by its real SEC end where present. Without that proof a display month-end
    can differ by a few days (52-week fiscal years), just as for the current quarter in receipts.
    A missing year is not permission to compare with an older year.
    """
    try:
        doc = json.loads((Path(financials or quantitative.ROOT / "financials") / f"{public['symbol']}.json")
                         .read_text(encoding="utf-8"))
        annual = doc["annual"]
        ends, nets = annual["end"], annual["values"]["netIncome"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    sec_ends = annual.get("secEnd")
    target = day(stamp)
    if (target is None or not isinstance(ends, list) or not isinstance(nets, list) or len(ends) != len(nets)
            or (sec_ends is not None and (not isinstance(sec_ends, list) or len(sec_ends) != len(ends)))):
        return False
    rows = []
    for end, exact, net in zip(ends, sec_ends if sec_ends is not None else [None] * len(ends), nets, strict=True):
        period = day(exact) if exact is not None else day(end)
        if period is not None:
            value = net if type(net) in (int, float) and math.isfinite(net) else None
            rows.append((period, exact is not None, value))
    current = [row for row in rows if row[0] == target]
    if not current:
        current = [row for row in rows if not row[1] and abs((row[0] - target).days) <= 7]
    if len(current) != 1:
        return False
    period, _, net = current[0]
    previous = [value for past, _, value in rows if 350 <= (period - past).days <= 380]
    return len(previous) == 1 and net is not None and previous[0] is not None and 0 <= previous[0] and net < previous[0]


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
    if "rate-lag" in data:
        row = data["rate-lag"]
        stamp, depreciation, interest = row["now"]
        _, old_dep, old_interest = row["before"]
        increase = depreciation + interest - old_dep - old_interest
        raw = increase * kept / sum(net)
        if abs((day(stamp) - end).days) > 7 or raw < quantitative.MARGIN_MIN_SHARE:
            return []
        share = round(min(quantitative.HISTORY_CAP, raw), 3)
        number = f"{share * 100:.1f}%"
        excerpt = (f"依公司截至 {stamp} 的申報資料計算（程式計算）：近四季折舊攤銷 {depreciation:,.0f} 美元，"
                   f"利息費用 {interest:,.0f} 美元，合計比前四季增加 {increase:,.0f} 美元。"
                   f"假設新投資已經開始提折舊、付利息，費率晚一年調整，這一年增加的費用收不回來，淨利約少 {number}"
                   + ("（以五成為上限）" if raw > quantitative.HISTORY_CAP else "")
                   + "。新費率若準時生效，這筆就收得回來。")
        return [quantitative.source_row("rate-lag", "official-quarterly-rate-lag", url, stamp, excerpt, number, share,
                                        period=f"{end.year}Q{(end.month - 1) // 3 + 1}")]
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
        if kind == "spread-year" and not spread_year_net_declined(public, years[last][0], financials):
            continue  # a low interest/assets ratio in a year with higher earnings does not demonstrate a bad year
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

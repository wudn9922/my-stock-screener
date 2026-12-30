"""Years SEC has under another tag or form than the one the statements are read from (offline, no request).

- A report that tags its bottom line only as income available to common shareholders (DG, MNST, HOMB, ROL for some
  years) has no other net income: without preferred dividends the two are one figure. Taken when the report itself shows
  it: the same period is net income in another filing, or pre-tax profit less tax gives it.
- A company that files 10-Ks today may have filed 20-F or 40-F before (CNH, NXPI, SHOP, TEVA). In US GAAP and in dollars
  these are the same statements. A report that also states another currency is left out: its dollars are a convenience
  translation, not what the company reports.
- Until 2018 many companies tagged their sales as goods, services or rent (DG: SalesRevenueGoodsNet). Such a tag is the
  revenue of the years before where it is the revenue SEC has under today's tag for every period both cover.
"""
import re

import build_financials as fin
import sec_parse
from sec_legacy_total_sales import LEGACY, TOTAL, date_value, frequency, other_sales

INCOME, PROFIT, COMMON = "NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"
# What lies between net income and the common shareholders' part
BETWEEN = re.compile(r"Preferred.*Dividend|Dividend.*Preferred|ParticipatingSecurit|RedemptionPremium"
                     r"|(Preferred|TemporaryEquity|Redeemable).*Accretion|Accretion.*(Preferred|TemporaryEquity|Redempt|Redeem)")
FORMS = {"20-F": "10-K", "20-F/A": "10-K/A", "40-F": "10-K", "40-F/A": "10-K/A", "6-K": "10-Q", "6-K/A": "10-Q/A"}
SALES = re.compile(r"^(Sales)?Revenue|Revenues?(Net)?$|Revenue(s|Net)?Of|Sales$")
NOT_SALES = re.compile(r"Cost|Deferred|Unearned|Increase|Percent|Tax(es)?$|ProForma|Segment|Recogni[sz]|Remaining|RelatedPart"
                       r"|Proceeds|Gain|Marketable|Receivable|Liabilit|Reserve|Expense(?!$)|Policy|Allowance|Commission")
FILED_FORM = "filedForm"        # what a point was filed on, where `form` is the domestic one it stands for
SAME = .002
MIN_SAME = 3


def points(gaap, tag, unit="USD"):
    return ((gaap.get(tag) or {}).get("units") or {}).get(unit) or []


def with_domestic_forms(facts):
    """The payload with the 20-F / 40-F / 6-K reports from before the first 10-K read as 10-K and 10-Q."""
    gaap = facts["facts"]["us-gaap"]
    tags = (INCOME, PROFIT, COMMON, "Assets")
    known = [p for tag in tags for p in points(gaap, tag) if p.get("filed")]
    last = max((p["filed"] for p in known if p.get("form") in FORMS and not p["form"].startswith("6-K")), default="")
    if not last or last >= max((p["filed"] for p in known if p.get("form") in sec_parse.ANNUAL_FORMS), default=""):
        return facts
    other = {p.get("accn") for tag in tags for unit in ((gaap.get(tag) or {}).get("units") or {}) if unit != "USD"
             for p in points(gaap, tag, unit)}
    result = {}
    for tag, concept in gaap.items():
        units = {unit: [{**p, "form": FORMS[p["form"]], FILED_FORM: p["form"]}
                        if p.get("form") in FORMS and p.get("accn") not in other else p for p in rows]
                 for unit, rows in (concept.get("units") or {}).items()}
        result[tag] = {**concept, "units": units}
    return {**facts, "facts": {**facts["facts"], "us-gaap": result}}


def with_common_income(facts):
    """The payload with the common shareholders' income of a report without preferred dividends as its net income."""
    gaap = facts["facts"]["us-gaap"]
    reported = sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS      # a proxy statement rounds
    usual = [p for tag in (INCOME, PROFIT) for p in points(gaap, tag) if p.get("form") in reported]
    named, lone = {(p.get("accn"), *period(p)) for p in usual}, {}
    for p in points(gaap, COMMON):
        if p.get("accn") and (p["accn"], *period(p)) not in named and p.get("form") in reported:
            lone.setdefault(p["accn"], []).append(p)
    if not lone:
        return facts
    values, apart, parts = {}, set(), {}
    for p in usual:
        values.setdefault((p.get("start"), p.get("end")), set()).add(p.get("val"))
    for tag in gaap:
        if BETWEEN.search(tag):
            apart |= {p.get("accn") for p in points(gaap, tag) if p.get("val")}
    for name in ("pretaxIncome", "taxProvision"):
        for tag, _ in sec_parse.CONCEPTS[name]:
            for p in points(gaap, tag):
                if p.get("accn") in lone:
                    parts.setdefault((p["accn"], p.get("start"), p.get("end")), {})[name] = p.get("val")

    def verdict(accession):
        """(agreeing, differing) periods next to other filings, then next to the report's own pre-tax profit less tax."""
        filed, own = [0, 0], [0, 0]
        for p in lone[accession]:
            other, part = values.get((p.get("start"), p.get("end"))), parts.get((accession, p.get("start"), p.get("end")), {})
            if other:
                filed[p["val"] not in other] += 1
            if len(part) == 2:
                # With a preferred dividend or the like in the report, only to the dollar
                room = 0 if accession in apart else SAME * abs(p["val"])
                own[abs(part["pretaxIncome"] - part["taxProvision"] - p["val"]) > room] += 1
        return filed, own

    verdicts = {accession: verdict(accession) for accession in lone}
    agree, differ = (sum(filed[at] for accession, (filed, _) in verdicts.items() if accession not in apart) for at in (0, 1))
    taken = [accession for accession, (filed, own) in verdicts.items()
             if own[0] and not own[1] or accession not in apart and not filed[1] and (filed[0] or agree >= MIN_SAME and not differ)]
    if not taken:
        return facts
    return with_points(facts, INCOME, [p for accession in taken for p in lone[accession]
                                       if p["val"] in values.get(period(p), {p["val"]})])


def period(point):
    return point.get("start"), point.get("end")


def with_points(facts, tag, added):
    """The payload with these points added to one tag."""
    gaap = facts["facts"]["us-gaap"]
    concept = gaap.get(tag) or {}
    rows = sorted([*points(gaap, tag), *added], key=lambda p: (p.get("end") or "", p.get("filed") or ""))
    gaap = {**gaap, tag: {**concept, "units": {**(concept.get("units") or {}), "USD": rows}}}
    return {**facts, "facts": {**facts["facts"], "us-gaap": gaap}}


def with_lost_years(facts):
    if not isinstance((facts.get("facts") or {}).get("us-gaap"), dict):
        return facts
    return with_common_income(with_domestic_forms(facts))


def legacy_as_filed(point):
    """The old period-appending lane may expose an annual amount to a downstream Q4 derivation.
    Never relabel an amendment, a later-year comparative, a YTD line, or a second fiscal version as its input.
    The standalone blank-cell pass can verify comparatives directly, without ever manufacturing Q4.
    """
    a, b = period(point)
    filed, end = date_value(point.get("filed")), date_value(b)
    f = frequency(a, b)
    return bool(f and filed and end and point.get("form") == ("10-K" if f == "annual" else "10-Q")
                and 0 <= (filed - end).days <= 180 and point.get("accn")
                and not any(point.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg")))


def with_retired_revenue(facts, parsed):
    """→ (the payload with the sales a company tagged by kind as its revenue, those tags), or (facts, [])."""
    gaap = facts["facts"]["us-gaap"]
    listed = {tag for tag, _ in sec_parse.CONCEPTS["revenue"]}
    ours, used = {}, {}
    for kind, days in (("annual", sec_parse.ANNUAL_DAYS), ("quarterly", sec_parse.QUARTER_DAYS)):
        for row in getattr(parsed, kind):
            tags = parsed.period_concepts.get((kind, row["end"]), {}).get("revenue", [])
            if row["values"].get("revenue") and len(tags) == 1 and tags[0] in listed:
                ours[row["end"], days] = row["values"]["revenue"]
                used[row["end"]] = tags[0]
    if not used:
        return facts, []
    sales = [tag for tag in gaap if SALES.search(tag) and not NOT_SALES.search(tag)]
    largest, named_parts = {}, {}
    for tag in set(sales) | {t for t in gaap if other_sales(t)}:
        for p in points(gaap, tag):
            at = (p.get("accn"), *period(p))
            largest[at] = max(largest.get(at, 0), p.get("val") or 0)
            if (tag in LEGACY or other_sales(tag)) and p.get("val"):
                named_parts.setdefault(at, set()).add(tag)
    covered = {period(p) for tag in listed for p in points(gaap, tag)}
    exact_totals = {}
    for tag in TOTAL:
        for p in points(gaap, tag):
            if p.get("accn") and p.get("form") in sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS:
                exact_totals.setdefault((*period(p), p.get("val")), set()).add(p["accn"])
    proven = {}
    for tag in sales:
        if tag in listed or "interest" in tag.lower():
            continue
        agree = differ = 0
        distinct, versions = set(), {}
        for p in points(gaap, tag):
            if not p.get("start") or not p.get("end") or p.get("form") not in sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS:
                continue
            versions.setdefault(period(p), set()).add(p["val"])
            length = fin.days_between(p["start"], p["end"]) + 1
            value = next((value for days in (sec_parse.ANNUAL_DAYS, sec_parse.QUARTER_DAYS) if days[0] <= length <= days[1]
                          and (value := ours.get((p["end"], days)))), None)
            if value:
                if tag in LEGACY:
                    # Comparatives repeated by three filings are not three independently proven periods.
                    differ += p["val"] != value
                    if value == p["val"] and exact_totals.get((*period(p), value), set()) - {p.get("accn")}:
                        distinct.add(period(p))
                else:
                    same = abs(p["val"] - value) <= SAME * abs(value)
                    agree, differ = agree + same, differ + (not same)
        if tag in LEGACY:
            agree = len(distinct)
        if agree >= MIN_SAME and not differ:
            proven[tag] = [p for p in points(gaap, tag) if p.get("start") and period(p) not in covered
                           and p.get("val", 0) >= largest[p.get("accn"), *period(p)]
                           and (tag not in LEGACY or (
                               not named_parts.get((p.get("accn"), *period(p)), set()) - {tag}
                               and len(versions.get(period(p), ())) == 1
                               and legacy_as_filed(p)))]
    added = [p for rows in proven.values() for p in rows]
    if not added:
        return facts, []
    return with_points(facts, used[min(used)], added), sorted(tag for tag, rows in proven.items() if rows)


def filed_form(point):
    """The form a report was really filed on."""
    return point.get(FILED_FORM) or point["form"]


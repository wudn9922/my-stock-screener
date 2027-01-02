"""Fiscal-period evidence only. No network, FX conversion, EPS computation or ADS assumptions."""

from copy import deepcopy
from datetime import timedelta

import build_financials as fin
import foreign_statements as foreign
import sec_ifrs


Q4_KIND = "filed-foreign-Q4"
CURRENCY_KIND = "filed-presentation-currency"
PERIOD_KIND = "filed-fiscal-duration"

# Compact receipts for untagged exhibits. The original includes the same-currency
# reported quarter AND annual figures; do not use adjusted income or group profit.
Q4 = {
    ("0001000275", "2025-10-31"): {
        "currency": "CAD",
        "taxonomy": "ifrs-full",
        "filed": "2025-12-03",
        "accn": "0001193125-25-305922",
        "doc": "d95169dex991.htm",
        "ends": ("2025-01-31", "2025-04-30", "2025-07-31"),
        "revenue": (66_605_000_000, 17_209_000_000, "Total revenue"),
        "netIncome": (
            20_362_000_000,
            5_432_000_000,
            "Net income attributable to shareholders",
        ),
    }
}

# Same SEC exhibit, full year and the last *three months*, in millions.
# Owner attribution is deliberately not replaced with available-to-common income.
for (
    cik,
    end,
    currency,
    taxonomy,
    filed,
    accn,
    exhibit,
    last3,
    revenue,
    profit,
    label,
) in (
    (
        "0000927971",
        "2025-10-31",
        "CAD",
        "ifrs-full",
        "2025-12-04",
        "0001193125-25-307968",
        "d25479dex991.htm",
        ("2025-01-31", "2025-04-30", "2025-07-31"),
        (36274, 9341),
        (8709, 2288),
        "Net income attributable to bank shareholders",
    ),
    (
        "0000947263",
        "2025-10-31",
        "CAD",
        "ifrs-full",
        "2025-12-04",
        "0001562762-25-000287",
        "ex992.htm",
        ("2025-01-31", "2025-04-30", "2025-07-31"),
        (67777, 15494),
        (20538, 3280),
        "Net income before preferred distributions",
    ),
    (
        "0001973239",
        "2026-03-31",
        "USD",
        "us-gaap",
        "2026-05-06",
        "0001973239-26-000062",
        "exhibit992fye26q431-marx26.htm",
        ("2025-06-30", "2025-09-30", "2025-12-31"),
        (4920, 1490),
        (904, 313),
        "Net income (loss), GAAP",
    ),
    (
        "0000016875",
        "2025-12-31",
        "CAD",
        "us-gaap",
        "2026-01-28",
        "0000016875-26-000004",
        "exhibit991-q42025earningsr.htm",
        ("2025-03-31", "2025-06-30", "2025-09-30"),
        (15078, 3923),
        (4141, 1077),
        "Net income attributable to controlling shareholders",
    ),
):
    Q4[cik, end] = {
        "currency": currency,
        "taxonomy": taxonomy,
        "filed": filed,
        "accn": accn,
        "doc": exhibit,
        "ends": last3,
        "revenue": (revenue[0] * 1_000_000, revenue[1] * 1_000_000, "Total revenue"),
        "netIncome": (profit[0] * 1_000_000, profit[1] * 1_000_000, label),
    }


# A bank CIK can also issue listed notes (e.g. BMO's FNGD/FNGO). Those
# securities are not the issuer's common shares. Both public identifiers must match.
OPERATING = {
    "0001000275": "RY",
    "0000927971": "BMO",
    "0000947263": "TD",
    "0001973239": "ARM",
    "0000016875": "CP",
}


# Thousand-dollar tables below: all four values were read from the same filed exhibit.
for cik, sym, curr, filed, accn, exhibit, unit, yr, last, income, ni, rev_label in (
    (
        "0001060955",
        "ICLR",
        "USD",
        "2026-05-27",
        "0001628280-26-038510",
        "q42025pressrelease.htm",
        1000,
        8_251_340,
        2_112_517,
        229_339,
        149_194,
        "Revenue",
    ),
    (
        "0000049938",
        "IMO",
        "CAD",
        "2026-01-30",
        "0000049938-26-000007",
        "imperialoillimited-secform.htm",
        1_000_000,
        47078,
        11280,
        3268,
        492,
        "Total revenues and other income",
    ),
    (
        "0001577437",
        "ASC",
        "USD",
        "2026-02-12",
        "0001104659-26-013903",
        "asc-20260212xex99d1.htm",
        1000,
        310197,
        82911,
        41014,
        12375,
        "Revenue, net",
    ),
):
    OPERATING[cik] = sym
    Q4[cik, "2025-12-31"] = {
        "currency": curr,
        "taxonomy": "us-gaap",
        "filed": filed,
        "accn": accn,
        "doc": exhibit,
        "ends": ("2025-03-31", "2025-06-30", "2025-09-30"),
        "revenue": (yr * unit, last * unit, rev_label),
        "netIncome": (income * unit, ni * unit, "Net income"),
    }


# Primary reported tables outside the standard companyfacts concepts. The same
# annual/quarter checks apply per field; a matching revenue cannot certify income.
for sym, cik, end, ends, tax, filed, accn, filename, rev, ni in (
    (
        "DQ",
        "0001477641",
        "2025-12-31",
        ("2025-03-31", "2025-06-30", "2025-09-30"),
        "us-gaap",
        "2026-03-02",
        "0001104659-26-021859",
        "tm267710d1_ex99-1.htm",
        (665_415_000, 221_711_000, "Revenues"),
        (-170_514_000, -7_280_000, "Net loss attributable to Daqo shareholders"),
    ),
    (
        "PLGO",
        "0001636639",
        "2025-12-31",
        ("2025-03-31", "2025-06-30", "2025-09-30"),
        "us-gaap",
        "2026-02-25",
        "0001628280-26-011674",
        "ex-991earningspressrelease.htm",
        (2_500_500_000, 600_900_000, "Total revenues"),
        (225_500_000, 117_800_000, "Net income/(loss)"),
    ),
    (
        "TRX",
        "0001173643",
        "2025-08-31",
        ("2024-11-30", "2025-02-28", "2025-05-31"),
        "ifrs-full",
        "2025-12-02",
        "0001171843-25-007699",
        "exh_991.htm",
        (57_613_000, 23_504_000, "Revenue per financial statements"),
        None,
    ),
    (
        "GP",
        "0001584547",
        "2025-03-31",
        ("2024-06-30", "2024-09-30", "2024-12-31"),
        "ifrs-full",
        "2026-07-10",
        "0001062993-26-003606",
        "exhibit99-2.htm",
        (19_847_279, 4_284_134, "Revenues"),
        (-18_663_448, -3_833_914, "Loss for the period"),
    ),
):
    OPERATING[cik] = sym
    Q4[cik, end] = {
        "currency": "USD",
        "taxonomy": tax,
        "filed": filed,
        "accn": accn,
        "doc": filename,
        "ends": ends,
        "revenue": rev,
        "netIncome": ni,
    }


def has_printed_q4(symbol, cik, end):
    key = str(cik).zfill(10)
    return OPERATING.get(key) == symbol and (key, end) in Q4


def filed_url(cik, accn, filename=None):
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{filename or accn + '-index.htm'}"
    )


def printed_q4(doc, cik, end, name, annual, first_three, ends, now):
    r = Q4.get((str(cik).zfill(10), end))
    if (
        not has_printed_q4(doc.get("symbol"), cik, end)
        or not r
        or not r.get(name)
        or r["filed"] > now.date().isoformat()
    ):
        return None
    tag = foreign.basis_of(doc)
    yr, q4, concept = r[name]
    if (
        tag is None
        or tag.taxonomy != r["taxonomy"]
        or doc.get("currency") != r["currency"]
        or r["ends"] != tuple(ends)
        or yr != annual
        or sum(first_three) + q4 != yr
    ):
        return None
    return q4, {
        "source": "sec",
        "accn": r["accn"],
        "accessions": [r["accn"]],
        "concept": concept,
        "method": "filed-single-quarter",
        "bridge": "printed-Q4-and-year",
        "currency": r["currency"],
        "taxonomy": r["taxonomy"],
        "url": filed_url(cik, r["accn"], r["doc"]),
    }


# Positive proof of a change of fiscal year, not merely two unusually close
# dates. Only annotates the LENGTH of the reporting period; does not validate or
# scale figures sourced elsewhere. Other issuers need affirmative evidence too.
TRANSITIONS = {
    ("0001809691", "2023-10-31"): (
        "2023-05-01",
        "0001213900-25-014872",
    ),  # AMTD Digital 20-F/A
    ("0001537137", "2024-12-31"): (
        "2024-07-01",
        "0000950170-25-043495",
    ),  # Standard Lithium audited six months
    ("0001420529", "2017-12-31"): (
        "2017-04-01",
        "0001104659-18-018790",
    ),  # ATA nine-month transition
    ("0001681348", "2019-06-30"): (
        "2019-04-01",
        "0001437749-19-017368",
    ),  # VivoPower three-month transition
    ("0001368519", "2013-12-31"): (
        "2013-04-01",
        "0001368519-13-000011",
    ),  # issuer's notice of year-end change
}
# Issuer specifically identifies these ends as interim and the fiscal year as March.
INTERIMS = {
    ("0001094517", "2025-06-30"): "0001193125-25-174896",
    ("0001094517", "2025-09-30"): "0001193125-25-265584",
    ("0001022837", "2025-06-30"): "0001193125-26-326659",
    ("0001022837", "2025-09-30"): "0001193125-26-001431",
}


# A CIK can also underlie multiple separately traded securities.
COVER_SYMBOLS = {
    "0001809691": "HKD",
    "0001537137": "SLI",
    "0001420529": "AACG",
    "0001681348": "VIVO",
    "0001368519": "NOA",
    "0001094517": "TM",
    "0001022837": "SMFG",
}


def short_ends(doc):
    ends = sorted(doc.get("annual", {}).get("end", ()))
    return {d for a, b in zip(ends, ends[1:], strict=False) if 0 < fin.days_between(a, b) < 300 for d in (a, b)}


def select_rows(section, keep):
    # Preserve *all* parallel arrays on retained dates (including unknown metadata).
    n = len(section["end"])
    return {
        k: {f: [v[i] for i in keep] for f, v in item.items()}
        if k == "values"
        else [item[i] for i in keep]
        if isinstance(item, list) and len(item) == n
        else deepcopy(item)
        for k, item in section.items()
    }


def detected_interims(doc, facts, basis, now):
    """An audited 12-month year surrounding a candidate with a separately filed interim.
    Neither a 6-K alone nor the absence of an annual tag proves a quarter misplaced."""
    if not facts or not basis:
        return {}
    years, interim, year_ends = [], {}, set()
    suspect = short_ends(doc)
    if not suspect:
        return {}
    for field in ("revenue", "netIncome"):
        for tag, role in basis.concepts[field]:
            if role != "primary":
                continue
            points = ((facts.get("facts", {}).get(basis.taxonomy, {}).get(tag) or {}).get("units") or {}).get(
                doc["currency"], ()
            )
            for p in points:
                if not isinstance(p, dict) or any(p.get(k) is not None for k in ("segment", "scenario", "dimensions")):
                    continue
                f = sec_ifrs._fact(p)
                if (
                    not f
                    or not f.start
                    or not f.accn
                    or not fin.parse_day(f.filed)
                    or not f.end.isoformat() <= f.filed <= now.date().isoformat()
                ):
                    continue
                days = (f.end - f.start).days + 1
                if f.form in basis.annual_forms and 350 <= days <= 380 and f.end.isoformat() in doc["annual"]["end"]:
                    years.append(f)
                    year_ends.add(f.end.isoformat())
                if (
                    f.form in {"10-KT", "20-FT", "40-FT"}
                    or f.form in basis.annual_forms
                    and 0 <= (fin.parse_day(f.filed) - f.end).days <= 183
                    and days < 350
                ):
                    year_ends.add(f.end.isoformat())  # possible transition, not evidence of a misfiled quarter
                if f.form in basis.interim_forms and (75 <= days <= 110 or 166 <= days <= 200 or 250 <= days <= 285):
                    interim[f.end.isoformat()] = f
    result = {}
    for end in suspect - year_ends:
        mid = interim.get(end)
        # Year and interim start must agree (or interim is a single within the year).
        year = next(
            (
                f
                for f in years
                if mid
                and f.start <= mid.start <= mid.end < f.end
                and (mid.start == f.start or 75 <= (mid.end - mid.start).days + 1 <= 110)
                and (f.start - timedelta(days=1)).isoformat() in doc["annual"]["end"]
            ),
            None,
        )
        if year:
            result[end] = (mid.accn, year.accn)
    return result


def review_annual(doc, cik, facts, now):
    """Only foreign files. Preserve real transition periods; ledger prevents a vendor refilling a proved non-year."""
    if (
        not fin.foreign_filer(doc)
        or not cik
        or (facts is not None and not foreign.same_payload(facts, str(cik).zfill(10)))
    ):
        return None, {}
    cik = str(cik).zfill(10)
    section = doc["annual"]
    found = detected_interims(doc, facts, foreign.basis_of(doc), now)
    short = short_ends(doc)
    result, removed, decisions = deepcopy(doc), set(), {}
    revs = result.setdefault("quality", {}).setdefault("revisions", [])
    for i, end in enumerate(section["end"]):
        cover_key = (cik, end) if COVER_SYMBOLS.get(cik) == doc.get("symbol") else ()
        accn = INTERIMS.get(cover_key) or (found.get(end) or (None,))[0]
        transition = TRANSITIONS.get(cover_key)
        if transition:
            start, source = transition
            proof = {
                "type": "transition",
                "valuesChecked": False,
                "start": start,
                "end": end,
                "accn": source,
                "url": filed_url(cik, source),
            }
            decisions[end] = proof
            marks = result["annual"].setdefault("fiscalDuration", [None] * len(section["end"]))
            if marks[i] != proof:
                revs.append(
                    {
                        **fin.revision(
                            PERIOD_KIND,
                            "annual",
                            end,
                            "fiscalDuration",
                            marks[i] and marks[i].get("type"),
                            "transition",
                            now.date().isoformat(),
                        ),
                        "accn": source,
                        "start": start,
                        "url": proof["url"],
                    }
                )
                marks[i] = proof
        elif accn:
            decisions[end] = {
                "type": "interim-not-annual",
                "accn": accn,
                "url": filed_url(cik, accn),
            }
            removed.add(end)
            for name, vals in section["values"].items():
                if vals[i] is not None:
                    rec = {
                        **fin.revision(
                            fin.ROW_KIND,
                            "annual",
                            end,
                            name,
                            vals[i],
                            None,
                            now.date().isoformat(),
                        ),
                        "why": "filed-interim-not-fiscal-year",
                        "accn": accn,
                        "currency": doc["currency"],
                    }
                    if end in found:
                        rec["annualAccn"] = found[end][1]
                    if not any(all(r.get(k) == rec[k] for k in ("accn", "field", "end", "old", "why")) for r in revs):
                        revs.append(rec)
        elif end in short:
            decisions[end] = {"type": "duration-unconfirmed"}
    if removed:
        result["annual"] = select_rows(
            result["annual"],
            [i for i, end in enumerate(section["end"]) if end not in removed],
        )
    if not removed and result["annual"] == section:
        return None, decisions
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    return result, decisions


def protect(doc, previous=None):
    """Normal vendor merge: never resurrect a proved non-year, or replace a backed Q4 with an older quote."""
    if not doc or not fin.foreign_filer(doc):
        return
    q = (doc.get("quality") or {}).get("revisions", [])
    refuted = {r["end"] for r in q if r.get("kind") == fin.ROW_KIND and r.get("why") == "filed-interim-not-fiscal-year"}
    if refuted.intersection(doc["annual"]["end"]):
        doc["annual"] = select_rows(
            doc["annual"],
            [i for i, e in enumerate(doc["annual"]["end"]) if e not in refuted],
        )
    # Currency receipts refer to a specific unit and period. Never restore the
    # GBP version over USD nor use an older Yahoo quote to overwrite reported USD.
    protected = {}
    for r in q:
        if r.get("kind") in (Q4_KIND, CURRENCY_KIND) and r.get("currency") == doc.get("currency"):
            protected[(r["period"], r["end"], r["field"])] = r
    for (period, end, field), base in protected.items():
        block = "halfYear" if period == "semiannual" and "halfYear" in doc else period
        section = doc.get(block, {}) if block in ("annual", "quarterly", "semiannual", "halfYear") else {}
        if end not in section.get("end", ()):
            continue
        value = base["new"]
        # Walk subsequent authenticated revisions. If the vendor later resurrects
        # either old value, the latest positive SEC evidence still wins.
        for o in sorted(q, key=lambda v: v.get("seen") or ""):
            if (
                o is not base
                and o.get("end") == end
                and o.get("period") == period
                and o.get("field") == field
                and (o.get("kind") in fin.PROVEN_KINDS or o.get("kind") == "restated")
                and (o.get("seen") or "") >= (base.get("seen") or "")
                and o.get("accn")
                and o.get("old") == value
                and o.get("currency", doc["currency"]) == doc["currency"]
            ):
                value = o.get("new")
        if value is None and field not in section.get("values", {}):
            continue
        column = section.setdefault("values", {}).setdefault(field, [None] * len(section["end"]))
        column[section["end"].index(end)] = value
    if previous and doc.get("currency") == previous.get("currency"):
        for key in ("semiannual", "earlier"):
            if previous.get(key) and not doc.get(key) and not (key == "semiannual" and doc.get("halfYear")):
                doc[key] = deepcopy(previous[key])

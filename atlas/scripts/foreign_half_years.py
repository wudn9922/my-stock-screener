"""SEC-reported interim statements. Only the isolated semiannual section is written.

Durations are inclusive. No use of vendor estimates, ADR ratios, or aggregate EPS.
Per-share facts retain the filing's unit/basis, not the valuation series' ADS basis.
"""

import re
from copy import deepcopy
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

import build_financials as fin
import foreign_statements as foreign
import sec_ifrs as sec

ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
HALF = range(165, 201)
YEAR = range(350, 381)
FLOW = {
    "revenue",
    "netIncome",
    "operatingIncome",
    "operatingCashFlow",
    "epsDiluted",
    "epsBasic",
}


def index(payload, basis, currency, today, filed_since=""):
    # {duration: {field: {concept: [(filed, accession, amount)]}}}; a precise field-level
    # source is retained even if the balance sheet or comparative was filed separately.
    book = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    quarter = False
    for name, tags in basis.concepts.items():
        unit = sec._unit(name, currency)
        for tag, role in tags:
            if role != "primary":  # no parent vs total substitution
                continue
            entry = payload["facts"].get(basis.taxonomy, {}).get(tag, {})
            for point in entry.get("units", {}).get(unit, ()):
                if not isinstance(point, dict) or any(
                    point.get(k) is not None for k in ("segment", "dimensions", "scenario")
                ):
                    continue
                fact = sec._fact(point)
                if (
                    not fact
                    or not ACC.fullmatch(fact.accn)
                    or not (pub := fin.parse_day(fact.filed))
                    or fact.filed < filed_since
                    or not fact.end <= pub <= today
                ):
                    continue
                annual = fact.form in basis.annual_forms
                if not annual and fact.form not in basis.interim_forms:
                    continue
                length = (fact.end - fact.start).days + 1 if fact.start else 0
                if name in FLOW and 80 <= length <= 120:
                    quarter = True
                if not (
                    length in HALF
                    or (annual and length in YEAR)
                    or (not length and name in sec.INSTANT_FIELDS)
                ):
                    continue
                if (name in sec.INSTANT_FIELDS) != (not length):
                    continue
                book[(fact.start, fact.end)][name][tag].append((fact.filed, fact.accn, fact.value))
    return book, quarter


def resolve(tags, preferred=()):
    """Ambiguous concepts, editions or duplicate contexts are not numbers to join."""
    if not tags:
        return None
    choices = []
    for tag, rows in tags.items():
        use = [r for r in rows if r[1] in preferred] if preferred else rows
        if not use or len({r[2] for r in use}) != 1:
            return None
        filed, accn, raw = max(use)
        choices.append((tag, raw, accn, filed))
    if len({c[1] for c in choices}) != 1:
        return None
    return choices[0]


def cell(tags, end, name, preferred=()):
    c = resolve(tags, preferred)
    if not c:
        return None
    tag, raw, accn, filed = c
    value = abs(raw) if name in sec.OUTFLOW_FIELDS else raw
    return value, {
        "method": "filed",
        "concept": tag,
        "accn": accn,
        "filed": filed,
        "end": end.isoformat(),
        "raw": raw,
    }


def subtract(ytags, htags, first, middle, end, name):
    # Only identical concepts may be subtracted. Across accessions both operands
    # must have one uncontradicted value; a changed basis needs the year and H1
    # printed together in the same annual filing.
    y = resolve(ytags)
    if not y:
        return None
    tag, annual, ya, yf = y
    half = resolve(htags, (ya,)) or resolve(htags)
    if not half or tag != half[0]:
        return None
    _, h1, ha, hf = half
    if ha != ya and hf > yf:
        return None
    raw = Decimal(str(annual)) - Decimal(str(h1))
    if name in sec.OUTFLOW_FIELDS:
        # Signed refund/reclassification or mixed presentation may not be
        # turned into spending by taking the absolute value of the difference.
        if annual * h1 < 0 or abs(annual) < abs(h1):
            return None
        raw = abs(raw)
    val = int(raw) if raw == raw.to_integral() else float(raw)
    return val, {
        "method": "annual-minus-H1",
        "concept": tag,
        "annual": {
            "accn": ya,
            "filed": yf,
            "start": first.isoformat(),
            "end": end.isoformat(),
            "raw": annual,
        },
        "h1": {
            "accn": ha,
            "filed": hf,
            "start": first.isoformat(),
            "end": middle.isoformat(),
            "raw": h1,
        },
    }


def projected(doc, cik, facts, today):
    if not fin.foreign_filer(doc) or not cik or not foreign.same_payload(facts, str(cik).zfill(10)):
        return [], "issuer-or-packet-unconfirmed"
    if not isinstance(facts.get("facts"), dict):
        return [], "missing-companyfacts-taxonomy"
    b = foreign.basis_of(doc)
    currency = doc.get("currency")
    if not b and facts.get("facts"):
        # A vendor-only label is not evidence of the reporting standard or unit.
        presentation = foreign.presentation(facts)
        if presentation and presentation[1] == currency:
            b = presentation[0]
    if not b or not isinstance(currency, str) or not sec.CURRENCY_UNIT.fullmatch(currency):
        return [], "standard-or-currency-unconfirmed"
    if foreign.frequency(fin.read_sections(doc), today) == "quarterly":
        return [], "quarterly-reporter"
    # A known currency migration can have older convenience translations.
    # Only use filings since the documented change, as the previous DEO lane did.
    since = max(
        (
            r.get("effective", "")
            for r in doc.get("currencyHistory", [])
            if isinstance(r, dict) and r.get("to") == currency and r.get("effective")
        ),
        default="",
    )
    book, quarterly = index(facts, b, currency, today, since)
    if quarterly:
        return [], "filed-single-quarter"
    years = {
        key
        for key, row in book.items()
        if key[0]
        and (key[1] - key[0]).days + 1 in YEAR
        and any(resolve(row.get(k)) for k in sec.EXISTENCE_FIELDS)
    }
    halves = {
        key
        for key, row in book.items()
        if key[0] and (key[1] - key[0]).days + 1 in HALF and any(resolve(row.get(k)) for k in FLOW)
    }
    if not years or not halves:
        return [], "no-filed-year-or-half"
    # Foreign issuers can report quarterly under a different standard/currency.
    # Seeing an eligible half in this unit alone does not prove they are half-year-only.
    for other in foreign.BASES.values():
        tags = facts["facts"].get(other.taxonomy, {})
        for name in FLOW:
            for tag, _ in other.concepts[name]:
                for unit, points in tags.get(tag, {}).get("units", {}).items():
                    if other == b and unit == sec._unit(name, currency):
                        continue
                    for point in points:
                        if not isinstance(point, dict) or any(
                            point.get(k) is not None for k in ("segment", "dimensions", "scenario")
                        ):
                            continue
                        f = sec._fact(point)
                        if (
                            f
                            and f.start
                            and f.form in other.interim_forms | other.annual_forms
                            and ACC.fullmatch(f.accn)
                            and (
                                (pub := fin.parse_day(f.filed))
                                and f.end <= pub <= today
                                and 80 <= (f.end - f.start).days + 1 <= 120
                            )
                        ):
                            return [], "filed-single-quarter"
    rows = {}
    ambiguous = set()

    # Anchor H1 to the actual fiscal year start, or the day after a filed year
    # end (latest interim, annual not published yet). Do not invent an annual end.
    def collect(start, end, kind, fy, cells):
        if not any(k in FLOW for k in cells):
            return
        values = {k: v for k, (v, proof) in cells.items()}
        detail = {k: p for k, (v, p) in cells.items()}
        proof = next(iter(detail.values()))
        anchor = proof.get("annual", proof)
        row = fin.period(
            end.isoformat(),
            values,
            "sec",
            {
                "secEnd": end.isoformat(),
                "secPeriodReceipt": {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "accn": anchor["accn"],
                    "filed": anchor["filed"],
                    "standard": "IFRS" if b is sec.IFRS_BASIS else "US GAAP",
                    "currency": currency,
                    "half": kind,
                    "epsBasis": "as-filed per share",
                    "fields": detail,
                    "concepts": {k: [p["concept"]] for k, p in detail.items()},
                },
            },
        )
        row["fy"] = fy
        k = row["end"]
        if k in rows and rows[k] != row:
            ambiguous.add(k)
        rows[k] = row

    def direct(start, end):
        base = book.get((start, end), {})
        cells = {k: c for k, tags in base.items() if (c := cell(tags, end, k))}
        accns = {p["accn"] for _, p in cells.values()}
        for k, tags in book.get((None, end), {}).items():
            if accns and (c := cell(tags, end, k, accns)):
                cells[k] = c
        return cells

    for first, middle in sorted(halves):
        yy = [end for st, end in years if st == first and (end - middle).days in HALF]
        if len(yy) > 1:
            continue
        # Competing H1 ends from the same fiscal start are not necessarily the same reporting scope.
        if len([h for h in halves if h[0] == first]) != 1:
            continue
        if yy:
            end = yy[0]
            fy = end.year
        elif any(first - y == timedelta(days=1) for s, y in years) and not any(s == first for s, y in years):
            end = None
            fy = first.year if first.month == 1 else first.year + 1
        else:
            continue
        entries = direct(first, middle)
        collect(first, middle, "H1", fy, entries)
        if not end:
            continue
        h2start = middle + timedelta(days=1)
        second = direct(h2start, end)
        annual = book[first, end]
        for k, tags in annual.items():
            if k in book.get((h2start, end), {}) or k in sec.PER_SHARE_FIELDS or k not in entries:
                continue
            c = subtract(tags, book[first, middle].get(k), first, middle, end, k)
            if c and c[1]["h1"]["raw"] == entries[k][1]["raw"]:
                second[k] = c
        accns = {p["annual"]["accn"] for _, p in second.values() if p["method"] != "filed"}
        for k, tags in book.get((None, end), {}).items():
            if k not in second and accns and (c := cell(tags, end, k, accns)):
                second[k] = c
        collect(h2start, end, "H2", fy, second)
    # A filing may print H2 on its own. Anchor to the actual annual end
    # and do not fabricate H1 in order to receive a directly printed H2.
    for first, end in sorted(halves):
        if (
            end.isoformat() not in rows
            and len([s for s, y in years if y == end and (first - s).days in HALF]) == 1
        ):
            collect(first, end, "H2", end.year, direct(first, end))
    result = [r for k, r in sorted(rows.items()) if k not in ambiguous]
    return result, "filed-half-years" if result else "fiscal-context-unconfirmed"


def apply(doc, cik, facts, now):
    """Fill an isolated section. Missing or weaker packets cannot erase proved cells."""
    rows, why = projected(doc, cik, facts, now.date())
    if not rows:
        return None, why
    old = doc.get("semiannual") or {}
    previous, ext = fin.read_section(deepcopy(old))
    by_end = {r["end"]: r for r in rows}
    for prior in previous:
        end = prior["end"]
        prior["fy"] = old["fy"][old["end"].index(end)]
        fresh = by_end.get(end)
        if not fresh:
            by_end[end] = prior
            continue
        # Keep an entire existing period when the newer packet contradicts a
        # stored value or loses evidence. Never splice unsupported receipts.
        if fresh["values"] == prior["values"] or any(
            fresh["values"].get(k) != v for k, v in prior["values"].items()
        ):
            by_end[end] = prior
    # If an old H1 was retained, do not publish a derived H2 against a
    # contradictory operand (or a number no longer justified in that H1).
    for row in by_end.values():
        receipt = row["extra"].get("secPeriodReceipt") or {}
        fields = receipt.get("fields", {})
        for name, proof in list(fields.items()):
            if proof["method"] != "annual-minus-H1":
                continue
            h = proof["h1"]
            actual = by_end.get(h["end"], {}).get("values", {}).get(name)
            expected = abs(h["raw"]) if name in sec.OUTFLOW_FIELDS else h["raw"]
            if actual != expected:
                del row["values"][name]
                del fields[name]
                receipt["concepts"].pop(name, None)
    by_end = {k: v for k, v in by_end.items() if v["values"]}
    section = fin.write_section([by_end[k] for k in sorted(by_end)], ext, False)
    if section == old:
        return None, "unchanged"
    return {
        **doc,
        "semiannual": section,
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
    }, why

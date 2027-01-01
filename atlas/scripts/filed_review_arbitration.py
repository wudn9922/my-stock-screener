"""Cell-specific constraints for the last gross-profit review. No I/O, ranking or financial estimation."""

import re

from filing_gross_profit import FIELDS, cell, number
from sec_legacy_total_sales import ACC, TOTAL


def accession(s):
    return isinstance(s, str) and bool(ACC.fullmatch(s))


def filing_url(r):
    url = r.get("source", "")
    if url.startswith("https://www.sec.gov/Archives/edgar/data/"):
        return url
    # The source directory uses the *issuer* CIK, not always the submitter in the accession.
    return ""


def independently_filed(sec, i, field, end, previous):
    """Do not carry a quarantine over a new, directly filed field on the adopted row.
    An accession for a different line or a row-level source label is insufficient."""
    if (cell(sec, "fieldSrc", i) or {}).get(field, cell(sec, "src", i)) != "sec":
        return False
    named = set(previous.get("accessions") or ())
    named.update(previous.get(k) for k in ("accn", "accession", "originalAccn", "nineMonthAccn", "restatedAccn"))
    filed = cell(sec, "filedQuarter", i) or {}
    if (
        filed.get("end") == end
        and filed.get("form") in ("10-Q", "10-K", "6-K", "20-F", "40-F")
        and field in (filed.get("fields") or {})
        and (filed.get("fieldMethods") or {}).get(field, filed.get("method"))
        in ("filed-xbrl", "companyfacts", "companyfacts-comparative")
        and accession(filed.get("accession"))
        and filed["accession"] not in named
        and filing_url(filed)
    ):
        return True
    basis = cell(sec, "secFilingBasis", i) or {}
    return (
        basis.get("end") == end
        and accession(basis.get("accn"))
        and basis["accn"] not in named
        and basis.get("filed")
        and previous.get("filed")
        and basis["filed"] > previous["filed"]
        and field in (basis.get("reportedFields") or ())
        and field not in (basis.get("retainedFields") or ())
    )


def pinned_values(doc):
    """Proof of a particular replacement on the active basis. Mere disagreements, including
    restated comparisons without a field-specific basis, are not locks. A confirmed third
    value is never replaced by this guard. Do not touch EPS or infer missing components."""
    out, gross = {}, {}
    if doc.get("market") != "US":
        return out
    currency = doc.get("currency")
    for r in (doc.get("quality") or {}).get("revisions", ()):
        kind, field, end = r.get("kind"), r.get("field"), r.get("end")
        if field not in FIELDS or not number(r.get("new")) or r.get("new") == r.get("old"):
            continue
        sec = doc.get(r.get("period")) or {}
        if end not in sec.get("end", ()):
            continue
        i = sec["end"].index(end)
        asof = cell(sec, "secEnd", i) or end
        if r.get("currency", currency) != currency or r.get("secEnd", r.get("asOf", asof)) != asof:
            continue
        key = r["period"], end, field
        p = r.get("proof") or {}
        evidence = r.get("evidence") or {}
        if kind == "filed-duplicate-period":
            valid = (
                r.get("currency") == currency
                and accession(r.get("accn"))
                and p.get("value") == r["new"]
                and p.get("accn") == r["accn"]
                and p.get("method")
                and filing_url(r)
            )
        elif kind == "filed-adjacent-year":
            valid = (currency == r.get("currency") == "USD" and accession(r.get("accn"))
                     and accession(r.get("neighbourAccn")) and accession(r.get("comparativeAccn")) and filing_url(r))
        elif kind == "filed-revenue":
            valid = (
                field == "revenue"
                and currency == "USD"
                and r.get("concept") in TOTAL
                and accession(r.get("accession"))
                and re.fullmatch(r"\d{4}-\d\d-\d\d", r.get("filed", ""))
            )
        elif kind == "filed-revenue-scope":
            valid = (
                currency == "USD"
                and isinstance(evidence, dict)
                and evidence.get("value") == r["new"]
                and evidence.get("accn") == r.get("accn")
                and accession(r.get("accn"))
                and evidence.get("end") == asof
                and bool(evidence.get("inputs"))
            )
        elif kind == "foreign-statement-attribution":
            valid = (
                r.get("currency") == currency
                and accession(r.get("accn"))
                and filing_url(r)
                and r.get("sourceEnd") == asof
            )
        elif kind == "filed-fiscal-comparison":
            valid = isinstance(evidence, list) and any(
                accession(x.get("accn"))
                and x.get("end") == asof
                and x.get("unit") == currency
                and x.get("val") == r["new"]
                for x in evidence
            )
        elif kind == "filed-gross-review" and r.get("strictGross") and r.get("standard") == doc.get("standard"):
            if (
                r.get("currency") == currency
                and accession(r.get("accession"))
                and filing_url(r)
                and r.get("inputs")
                and cell(sec.get("values", {}), field, i) == r["new"]
                and not independently_filed(sec, i, field, asof, r)
            ):
                gross[key] = r
            continue
        else:
            continue
        if valid and not independently_filed(sec, i, field, asof, r):
            out[key] = r
    return {**gross, **out}


def blocks_reverse(proof, current, proposal):
    """Only the precise discredited value is vetoed; not a newer independent third value."""
    return bool(proof) and proof["new"] == current and proof["old"] == proposal


def mark_recast_boundary(doc, sec, i, r, indexed):
    """If the old year's four as-reported quarters still total the pre-disposal annual,
    while the adopted filing actually restated that annual, don't cross this boundary
    for YoY or TTM. No income figures are changed; same-side comparisons remain valid."""
    if not r or r["kind"] != "filed-revenue" or cell(sec, "fq", i) != 1 or i < 4:
        return False
    from foreign_filing_basis import mark_before_recast

    a = doc.get("annual") or {}
    fy = cell(sec, "fy", i)
    if not isinstance(fy, int) or fy - 1 not in (a.get("fy") or []) or fy not in a["fy"]:
        return False
    j = a["fy"].index(fy - 1)
    if j + 1 >= len(a["fy"]) or a["fy"][j + 1] != fy:
        return False
    acc = r["accession"]
    prev = range(i - 4, i)
    if (
        [cell(sec, "fq", k) for k in prev] != [1, 2, 3, 4]
        or any(cell(sec, "fy", k) != fy - 1 for k in prev)
        or any(
            not (cell(sec, "secFilingBasis", k) or {}).get("asReported")
            or (cell(sec, "secFilingBasis", k) or {}).get("annualAccn") != acc
            for k in prev
        )
    ):
        return False
    qsales = sec["values"]["revenue"]
    asales = a["values"]["revenue"]
    if any(not number(qsales[k]) for k in prev) or sum(qsales[k] for k in prev) != asales[j]:
        return False

    def printed(k, section, index):
        end = cell(section, "secEnd", index) or section["end"][index]
        return {
            x
            for (tax, _, id_), row in indexed.get((k, end), {}).items()
            if tax == "us-gaap" and id_ == acc
            for x in row.get(r["concept"], ())
        }

    old_year = printed("annual", a, j)
    if (
        len(old_year) != 1
        or asales[j] in old_year
        or printed("annual", a, j + 1) != {asales[j + 1]}
        or printed("quarterly", sec, i) != {qsales[i]}
    ):
        return False
    changed = False
    for series, prior, values in ((a, j, asales), (sec, i - 1, qsales)):
        # Same helper already used by the comparison/TTM gates for foreign recasts.
        before = tuple((v or {}).get("revenueScope") for v in series.get("yearBasis") or ())
        mark_before_recast(
            series,
            prior,
            series["end"][prior],
            {"end": series["end"][prior + 1], "value": values[prior + 1]},
            values[prior],
        )
        changed |= before != tuple((v or {}).get("revenueScope") for v in series.get("yearBasis") or ())
    return changed


def rejected_vendor_amounts(doc):
    """Enforce unresolved exact old amounts only on the same scope, unless a field-specific
    filing supersedes the hold. Newly offered third values remain subject to normal checks."""
    latest = {}
    for r in (doc.get("quality") or {}).get("revisions", ()):
        if r.get("kind") in ("foreign-filing-basis", "q4-filing-basis"):
            latest[r.get("period"), r.get("end"), r.get("field")] = r
    rejected = {}
    for (period, end, field), r in latest.items():
        if (
            r.get("new") is not None
            or not number(r.get("old"))
            or period != "quarterly"
            or not isinstance(field, str)
            or field.startswith("eps")
        ):
            continue
        sec = doc.get(period) or {}
        if end not in sec.get("end", ()):
            continue
        i = sec["end"].index(end)
        if (cell(sec, "secEnd", i) or end) != end or independently_filed(sec, i, field, end, r):
            continue
        if r["kind"] == "foreign-filing-basis":
            accns = r.get("accessions") or ()
            if (
                not doc.get("foreignReporter")
                or r.get("currency") != doc.get("currency")
                or r.get("why") != "cross-vintage-or-perimeter-subtraction"
                or len(set(accns)) < 2
                or not all(accession(a) for a in accns)
                or not r.get("contexts")
                or not any(p.endswith("/" + end) for p in r["contexts"])
            ):
                continue
        else:
            basis = cell(sec, "secFilingBasis", i) or {}
            if (
                doc.get("currency") != "USD"
                or not basis.get("asReported")
                or not basis.get("q4Evidence")
                or field in basis["q4Evidence"]
                or not all(accession(r.get(k)) for k in ("originalAccn", "nineMonthAccn", "restatedAccn"))
                or (
                    basis.get("accn"),
                    basis.get("nineMonthAccn"),
                    basis.get("annualAccn"),
                )
                != (r["originalAccn"], r["nineMonthAccn"], r["restatedAccn"])
            ):
                continue
        rejected[period, end, field] = r["old"]
    return rejected


def vendor_holds(doc):
    changed = False
    for (period, end, field), old in rejected_vendor_amounts(doc).items():
        sec = doc[period]
        i = sec["end"].index(end)
        if cell(sec.get("values", {}), field, i) == old:
            sec["values"][field][i] = None
            changed = True
    return changed


def restore(doc, pins):
    """A quiet rotation need not revisit this company for its existing exact receipt to apply."""
    touched = vendor_holds(doc) if doc.get("market") == "US" else False
    for (period, end, field), r in pins.items():
        sec = doc[period]
        i = sec["end"].index(end)
        col = sec.get("values", {}).get(field)
        if not col or col[i] != r["old"]:
            continue
        col[i] = r["new"]
        origins = cell(sec, "fieldSrc", i) or {}
        if origins.get(field, cell(sec, "src", i)) != "sec":
            sec.setdefault("fieldSrc", [None] * len(sec["end"]))[i] = {
                **origins,
                field: "sec",
            }
        touched = True
    return touched

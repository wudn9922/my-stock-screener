"""Review revenue/cost/gross discrepancies without assuming a universal gross-profit formula.

Amounts below are *looked up*, not solved for. A residual is a scan/identity test only.
Companyfacts is the already-downloaded, non-dimensional SEC projection. Keep accession,
currency, period, taxonomy and consolidation together. Multiple possible bases -> no edit.
"""
from collections import defaultdict
from dataclasses import dataclass

import filed_review_arbitration as arb
import filing_gross_profit as gp
from sec_legacy_total_sales import ACC, date_value, frequency
from sec_gross_reconcile import FORMS, write_value


TOTALS = (*gp.TOTALS, "RegulatedAndUnregulatedOperatingRevenue")
COSTS = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales")
PARTS = ("CostOfGoodsSold", "CostOfServices")
DA_COST = "CostOfRevenueExcludingDepreciationDepletionAndAmortization"
ADJUSTMENTS = {
    "ExciseAndSalesTaxes": "separate-excise-tax",
    "ExciseTaxes": "separate-excise-tax",
    "CostOfGoodsAndServicesSoldExcludingDepreciationDepletionAndAmortization": "cost-excludes-depreciation",
}
ANCHOR_TAGS = {"us-gaap": (("operatingIncome", "OperatingIncomeLoss"), ("netIncome", "NetIncomeLoss")),
               "ifrs-full": (("operatingIncome", "ProfitLossFromOperatingActivities"),
                             ("netIncome", "ProfitLossAttributableToOwnersOfParent"))}
TAGS = (*TOTALS, *COSTS, *PARTS, DA_COST, *ADJUSTMENTS, "GrossProfit",
        *(t for anchors in ANCHOR_TAGS.values() for _, t in anchors))
TRIO = gp.FIELDS

# Historical face statements missing from the rolling MOPS cache. Store only exact
# observed/printed columns and independent reported anchors, not formulas.
# The following year's audited comparative table independently repeats the three lines.
TW_FACES = {
    ("5523.TWO", "annual", "2015-12-31"): {
        "observed": (3_214_000, 5_167_000, 2_496_000), "printed": (3_214_000, 533_000, 2_681_000),
        "anchors": {"pretaxIncome": -81_802_000},
        "filing": "https://www.fong-chien.com.tw/data/a03/2016052313165253983.pdf#page=81",
        "comparative": "https://www.fong-chien.com.tw/data/a01/2017041111343966476.pdf#page=12",
    },
    ("2514.TW", "annual", "2016-12-31"): {
        "observed": (1_458_463_000, 358_604_000, 666_769_000),
        "printed": (742_271_000, 75_502_000, 666_769_000),
        "anchors": {"netIncome": 392_609_000, "operatingIncome": 467_998_000}, "annualInQ4": True,
        "filing": "https://financialfilings.com/filings/long-bon-2514/annual-report/2017/33920945/",
        "comparative": "https://financialfilings.com/filings/long-bon-2514/annual-report/2018/33920987/",
    },
}


# The Q4 face is in EX-99, not the SEC bulk projection. This is a corroborated
# statement receipt keyed by issuer/period, not a ticker multiplier or a residual.
# Refuse mismatching issuer/basis/inputs; a conflicting adopted filing takes precedence.
SEC_FACES = {
    ("PH", "quarterly", "2017-06-30"): {
        "cik": 76334, "currency": "USD", "observed": (3_496_238_000, 2_584_749_000, 841_556_000),
        "printed": (3_496_238_000, 2_654_682_000, 841_556_000),
        "anchors": {"netIncome": 293_305_000, "pretaxIncome": 400_611_000, "epsDiluted": 2.15},
        "accn": "0000076334-17-000073",
        "filing": "https://www.sec.gov/Archives/edgar/data/76334/000007633417000073/exhibit9914qfy17.htm",
        "comparativeAccn": "0000076334-18-000069",
        "comparative": "https://www.sec.gov/Archives/edgar/data/76334/000007633418000069/exhibit9914qfy18.htm",
    }
}


def mismatch(vals):
    r, c, g = vals
    return all(gp.number(v) for v in vals) and r != 0 and 100 * abs(r - c - g) > 2 * abs(r)


def observed(sec, i):
    return tuple(gp.cell(sec.get("values", {}), f, i) for f in TRIO)


def candidates(doc):
    for kind in ("annual", "quarterly"):
        sec = doc.get(kind) or {}
        for i, end in enumerate(sec.get("end", ())):
            vals = observed(sec, i)
            if mismatch(vals):
                yield kind, sec, i, end, vals


def index(payload, cik, currency, ends, today):
    rows, gross_periods = defaultdict(lambda: defaultdict(dict)), defaultdict(set)
    if not cik or str((payload or {}).get("cik") or "").lstrip("0") != str(cik).lstrip("0"):
        return rows, gross_periods
    for tax in ("us-gaap", "ifrs-full"):
        raw = payload.get("facts", {}).get(tax, {})
        for tag in TAGS:
            for item in raw.get(tag, {}).get("units", {}).get(currency, ()):
                start, end, acc, filed, val = (item.get(k) for k in ("start", "end", "accn", "filed", "val"))
                if (not gp.number(val) or not ACC.fullmatch(acc or "") or not date_value(start) or not date_value(end)
                        or not date_value(filed) or not start <= end <= filed <= today
                        or item.get("form", "").removesuffix("/A") not in FORMS
                        or any(item.get(k) for k in ("segment", "axis", "dimensions", "dimh", "coreg"))):
                    continue
                if tag == "GrossProfit":
                    gross_periods[tax, acc, val].add((start, end))
                if end in ends and (kind := frequency(start, end)):
                    rows[kind, end][tax, acc, start].setdefault(tag, set()).add(val)
    return rows, gross_periods


@dataclass(frozen=True)
class Proof:
    reason: str
    source: str = ""
    accession: str = ""
    tags: tuple = ()
    filed: tuple = ()
    changes: tuple = ()
    context: tuple = ()


def filed_choices(row, tags):
    return {(tag, amount) for tag in tags for amount in row.get(tag, ())}


def decide_sec(doc, kind, sec, i, end, old, cik, rows, other):
    r, c, g = old
    dates = gp.cell(sec, "secFilingBasis", i) or {}
    adopted = dates.get("accn")
    original_only = dates.get("asReported") and not adopted
    expected_tax = {"us-gaap": "us-gaap", "ifrs": "ifrs-full"}.get(doc.get("standard"))
    if not expected_tax and not doc.get("foreignReporter"):
        expected_tax = "us-gaap"
    keep, proposals, unresolved = [], [], False
    for (tax, acc, start), row in sorted(rows.items()):
        if expected_tax and tax != expected_tax or adopted and adopted != acc:
            continue
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm"
        # Different consolidated revenue conventions, e.g. tax-inclusive vs tax-exclusive,
        # are not competing estimates. Never replace the adopted revenue here.
        sales = sorted(tag for tag, val in filed_choices(row, TOTALS) if val == r)
        if not sales:
            continue
        rt = sales[0]
        gt, gross = gp.unique(row, ("GrossProfit",))
        costs = filed_choices(row, COSTS)
        broad = gp.unique(row, COSTS)
        # CostOfGoodsSold can be the *entire* file's reported cost. Treat a matching filed
        # trio as legitimate even when it violates the arithmetic identity. A genuine
        # product subtotal with another positive costs-of-services line is not a total.
        possible = costs or filed_choices(row, PARTS)
        held_tag = next((t for t, v in sorted(possible) if v == c), None)
        if held_tag and g == gross:
            why = next((why for tag, why in ADJUSTMENTS.items()
                        if why == "separate-excise-tax" and r-c-g in row.get(tag, ())), "filed-presentation")
            keep.append(Proof(why, url, acc, (rt, held_tag, gt), old, context=(tax, start, end)))
            continue
        if g == gross and any(c in row.get(t, ()) for t in (DA_COST, *[t for t, reason in ADJUSTMENTS.items()
                                                                     if reason == "cost-excludes-depreciation"])):
            keep.append(Proof("cost-excludes-depreciation", url, acc, context=(tax, start, end)))
            continue
        ct, cost = broad
        if cost is None or gross is None:
            # An incomplete/ambiguous broad cost or an absent directly filed gross cannot establish a new amount.
            if len({v for _, v in costs}) > 1 or len(row.get("GrossProfit", ())) > 1:
                unresolved = True
            continue
        # Cross-vintage/cross-scope evidence must not override an as-reported selection.
        if original_only:
            unresolved = True
            continue
        if r - cost != gross:
            unresolved = True
            continue
        tags, filed = (rt, ct, gt), (r, cost, gross)
        values = sec.get("values", {})
        # Require an independent face line from the chosen statement; no borrowing
        # costs/gross from a business which was subsequently sold or restated.
        anchors = [(gp.cell(values, field, i), row.get(tag, ())) for field, tag in ANCHOR_TAGS[tax]]
        anchored = any(gp.number(v) and v in amounts for v, amounts in anchors)
        contradiction = any(gp.number(v) and amounts and v not in amounts for v, amounts in anchors)
        if not anchored or contradiction:
            unresolved = True
            continue
        if gross == g and cost != c:
            parts = [gp.unique(row, (t,))[1] for t in PARTS]
            if None not in parts and all(p > 0 for p in parts) and c in parts and sum(parts) == cost:
                proposals.append(Proof("filed-cost-component", url, acc, tags, filed,
                                       (("costOfRevenue", cost),), (tax, start, end)))
            else:
                unresolved = True
        elif cost == c and gross != g:
            witnesses = other.get((tax, acc, g), set())
            # An unrelated coincidence in a distant year isn't a misplaced quarter.
            # Accept a genuinely different period in the *same comparative table*
            # or a year-to-date column ending on this reporting date.
            comparisons = sorted((a, b) for a, b in witnesses if (a, b) != (start, end)
                                 and (b == end or frequency(a, b) == kind)
                                 and abs((date_value(b) - date_value(end)).days) <= 380)
            if comparisons:
                proposals.append(Proof("filed-gross-other-period", url, acc, tags, filed,
                                       (("grossProfit", gross),), (tax, start, end, *comparisons[0])))
            else:
                unresolved = True
        else:
            unresolved = True
    if not expected_tax and len({tax for (tax, _, _) in rows}) > 1:
        return Proof("unconfirmed-filing-basis")
    if keep:
        return next((p for p in keep if p.reason != "filed-presentation"), keep[0])
    if proposals and not unresolved and len({(p.context[:3], p.changes) for p in proposals}) == 1:
        return proposals[-1]
    return Proof("unconfirmed-filing-basis" if rows else "no-matching-companyfacts-duration")


def direct_sec_face(doc, kind, end, vals, sec, i, cik, rows):
    face = SEC_FACES.get((doc["symbol"], kind, end))
    if (not face or str(cik or "").lstrip("0") != str(face["cik"]) or doc.get("currency") != face["currency"]
            or doc.get("foreignReporter") or face["observed"] != vals
            or gp.cell(sec, "secEnd", i) not in (None, end)
            or any(gp.cell(sec.get("values", {}), field, i) != v for field, v in face["anchors"].items())):
        return None
    basis = gp.cell(sec, "secFilingBasis", i) or {}
    if basis.get("asReported") or basis.get("accn") not in (None, face["accn"], face["comparativeAccn"]):
        return None
    # An accession which *directly* supports the currently stored trio on the
    # same basis outweighs the historical receipt. Never overrule a known conflict.
    for row in rows.values():
        if (any(v == vals[0] for _, v in filed_choices(row, TOTALS)) and vals[2] in row.get("GrossProfit", ())
                and any(v == vals[1] for _, v in filed_choices(row, COSTS))):
            return None
    changes = tuple((field, new) for field, old, new in zip(TRIO, vals, face["printed"], strict=True) if old != new)
    return Proof("filed-face-and-later-comparative", face["filing"], face["accn"],
                 ("Net sales", "Cost of sales", "Gross profit"), face["printed"], changes,
                 ("us-gaap", "USD", end, face["comparative"]))


def annual_used_as_q4(doc, kind, end, before, printed):
    """Prove the mistaken summation without calculating any replacement or changing Q4."""
    if kind != "annual" or not end.endswith("-12-31") or before[2] != printed[2]:
        return False
    qs = doc.get("quarterly") or {}
    ends = qs.get("end", [])
    targets = [end[:4] + suffix for suffix in ("-03-31", "-06-30", "-09-30", "-12-31")]
    if any(ends.count(e) != 1 for e in targets):
        return False
    indices = [ends.index(e) for e in targets]
    if observed(qs, indices[-1]) != tuple(printed):
        return False
    for field, old, filing in zip(TRIO[:2], before[:2], printed[:2], strict=True):
        parts = [gp.cell(qs.get("values", {}), field, i) for i in indices]
        if old == filing or not all(gp.number(v) for v in parts) or sum(parts) != old:
            return False
    return True


def mops_proof(doc, kind, end, vals, section, i, table_values, pages):
    symbol = doc["symbol"]
    face = TW_FACES.get((symbol, kind, end))
    if (face and vals == face["observed"]
            and all(gp.cell(section.get("values", {}), f, i) == v for f, v in face["anchors"].items())
            and (not face.get("annualInQ4") or annual_used_as_q4(doc, kind, end, vals, face["printed"]))
            and (not table_values or tuple(table_values) == face["printed"])):
        changes = tuple((f, new) for f, old, new in zip(TRIO, vals, face["printed"], strict=True) if old != new)
        return Proof("annual-filed-total-counted-as-q4" if face.get("annualInQ4") else "filed-face-and-later-comparative",
                     face["filing"], f"{symbol}/{end}/C",
                     ("4000", "5000", "5900"), face["printed"], changes,
                     ("TWD", "consolidated", end, *face["anchors"], face["comparative"]))
    if not table_values:
        return Proof("no-direct-mops-quarter-or-year")
    yy, mm, _ = end.split("-")
    quarter = 4 if kind == "annual" else 1
    code, _, suffix = symbol.partition(".")
    ident = f"{yy}Q{quarter}:{'sii' if suffix == 'TW' else 'otc'}"
    table = (pages.get(ident) or {}).get(code) or {}
    url = (f"https://mopsov.twse.com.tw/server-java/t164sb01?step=1&CO_ID={code}"
           f"&SYEAR={yy}&SSEASON={quarter}&REPORT_ID=C")
    triples = tuple(table_values)
    tags = tuple(table[f][1] for f in TRIO)
    context = ("TWD", ident, end)   # t163sb04 is a TWD-thousands consolidated YTD table
    if vals == triples:
        return Proof("filed-presentation", url, ident, tags, triples, context=context)
    r, c, g = triples
    anchors = []
    for f in ("operatingIncome", "pretaxIncome"):
        entry = table.get(f)
        if isinstance(entry, list) and len(entry) == 2 and gp.number(entry[0]):
            recorded = gp.cell(section.get("values", {}), f, i)
            if gp.number(recorded):
                anchors.append(entry[0] * 1000 == recorded)
    differences = [(f, new) for f, old, new in zip(TRIO, vals, triples, strict=True) if old != new]
    if (annual_used_as_q4(doc, kind, end, vals, triples) and anchors and all(anchors) and r-c == g):
        return Proof("annual-filed-total-counted-as-q4", url, ident, tags, triples, tuple(differences), context)
    if (len(differences) == 1 and differences[0][0] != "revenue" and anchors and all(anchors)
            and r-c == g and (mm == "12" if kind == "annual" else mm == "03")):
        return Proof("mops-filed-face-line", url, ident, tags, triples, tuple(differences), context)
    return Proof("unconfirmed-filing-basis", url, ident)


def restore(doc, cik, archive, pages, day, mops_reader):
    # A previous receipt is valid only for the exact rejected row on its original basis.
    # Never overwrite a later independent filing, third value or field-level hold.
    ledger = (doc.get("quality") or {}).get("revisions", ())
    if not any(r.get("grossBridge") for r in ledger):
        return False
    latest = {(r.get("period"), r.get("end"), r.get("field")): r for r in ledger}
    pins = arb.pinned_values(doc)
    changed = False
    filings = None
    for (kind, end, field), r in latest.items():
        if not r.get("grossBridge") or r.get("kind") != gp.KIND or field not in TRIO:
            continue
        s = doc.get(kind) or {}
        if (end not in s.get("end", ()) or r.get("currency") != doc.get("currency")
                or r.get("standard") != doc.get("standard") or not r.get("source")
                or (kind, end, field) in pins):
            continue
        i = s["end"].index(end)
        actual = gp.cell(s, "secEnd", i) or end
        basis = gp.cell(s, "secFilingBasis", i) or {}
        if (basis.get("accn") and basis["accn"] != r.get("accession")
                and field in (basis.get("reportedFields") or ()) and field not in (basis.get("retainedFields") or ())):
            continue
        before, after = r.get("beforeRow") or (), r.get("afterRow") or ()
        if (actual != r.get("asOf") or len(before) != 3 or len(after) != 3
                or gp.cell(s, "grossReview", i) or gp.cell(s, "grossInput", i)
                or (r.get("reason") == "annual-filed-total-counted-as-q4"
                    and not annual_used_as_q4(doc, kind, end, before, after))
                or arb.independently_filed(s, i, field, actual, r)):
            continue
        vals = observed(s, i)
        idx = TRIO.index(field)
        if (vals[idx] != r.get("old") or after[idx] != r.get("new")
                or any(v not in (a, b) for v, a, b in zip(vals, before, after, strict=True))
                or any(gp.cell(s.get("values", {}), f, i) != v for f, v in r.get("anchors", {}).items())):
            continue
        if doc["market"] == "TW":
            # A later published company statement outweighs the historical receipt,
            # even if a rotating feed has not retained per-field provenance.
            current_face = mops_reader(pages, doc["symbol"], kind, end)
            if current_face and tuple(current_face) != tuple(after):
                continue
        elif archive and cik:
            if filings is None:
                relevant = {x["asOf"] for x in latest.values() if x.get("grossBridge") and x.get("asOf")}
                filings, _ = index(archive.company_facts(cik), cik, doc.get("currency"), relevant, day)
            adopted = basis.get("accn")
            tax = {"ifrs": "ifrs-full", "us-gaap": "us-gaap"}.get(doc.get("standard"))
            if any((not adopted or adopted == acc) and (not tax or tax == taxonomy)
                   and (before[0] in {n for _, n in filed_choices(row, TOTALS)})
                   and (before[1] in {n for _, n in filed_choices(row, COSTS)})
                   and before[2] in row.get("GrossProfit", ())
                   for (taxonomy, acc, _), row in filings.get((kind, actual), {}).items()):
                continue
        write_value(s, i, field, after[idx], "mops" if doc["market"] == "TW" else "sec")
        changed = True
    return changed


def apply(doc, cik, archive, pages, day, mops_reader):
    """Use the final, post-import row, after the pre-existing gross/duplicate/adopted-basis gates."""
    if doc.get("grossProfitNotApplicable"):
        return [], False
    changed = restore(doc, cik, archive, pages, day, mops_reader)
    cases = list(candidates(doc))
    if not cases:
        return [], changed
    # Exclude inapplicable and actively quarantined rows, never resurrect a blank.
    pins = arb.pinned_values(doc)
    revisions = (doc.get("quality") or {}).get("revisions", ())
    rejected = {(r.get("period"), r.get("end"), r.get("field"), r.get("old"))
                for r in revisions if r.get("field") in TRIO and gp.number(r.get("old")) and r.get("new") != r["old"]}
    currency = doc.get("currency")
    results = []
    is_tw = doc.get("market") == "TW"
    if not is_tw:
        raw = archive.company_facts(cik) if archive and cik else None
        missing = ("sec-bulk-unavailable" if not archive else "issuer-cik-unavailable" if not cik else
                   "issuer-not-in-bulk" if not raw else None)
        rows, other = index(raw, cik, currency, {gp.cell(s, "secEnd", i) or e for _, s, i, e, _ in cases}, day)
    for kind, s, i, end, vals in cases:
        actual = gp.cell(s, "secEnd", i) or end
        period = (kind, end)
        if gp.suspect(vals[0], vals[2]) or gp.cell(s, "grossReview", i) or gp.cell(s, "grossInput", i):
            proof = Proof("existing-review-or-hold")
        elif is_tw:
            td = mops_reader(pages, doc["symbol"], kind, end) if currency == "TWD" else None
            proof = (mops_proof(doc, kind, end, vals, s, i, td, pages)
                     if currency == "TWD" else Proof("unconfirmed-currency"))
        else:
            filings = rows.get((kind, actual), {})
            proof = decide_sec(doc, kind, s, i, actual, vals, cik, filings, other)
            if proof.reason in ("unconfirmed-filing-basis", "no-matching-companyfacts-duration"):
                proof = direct_sec_face(doc, kind, actual, vals, s, i, cik, filings) or (Proof(missing) if missing else proof)
        if proof.changes and any((*period, f) in pins or (*period, f, new) in rejected for f, new in proof.changes):
            proof = Proof("existing-filed-value-or-rejection")
        for f, new in proof.changes:
            old = gp.cell(s["values"], f, i)
            write_value(s, i, f, new, "mops" if is_tw else "sec")
            receipt = {"kind": gp.KIND, "grossBridge": True, "period": kind, "end": end, "asOf": actual,
                       "field": f, "old": old, "new": new, "currency": currency, "standard": doc.get("standard"),
                       "reason": proof.reason, "accession": proof.accession, "source": proof.source,
                       "beforeRow": list(vals), "afterRow": [dict(proof.changes).get(k, v) for k, v in zip(TRIO, vals, strict=True)],
                       "anchors": {k: gp.cell(s["values"], k, i) for k in ("pretaxIncome", "netIncome", "operatingIncome")
                                   if gp.number(gp.cell(s["values"], k, i))},
                       "inputs": dict(zip(proof.tags, proof.filed, strict=True)), "context": list(proof.context)}
            ledger = doc.setdefault("quality", {}).setdefault("revisions", [])
            if not any(all(prior.get(k) == v for k, v in receipt.items()) for prior in ledger):
                ledger.append({**receipt, "seen": day})
            changed = True
        results.append({"symbol": doc["symbol"], "market": "TW" if is_tw else "foreign" if doc.get("foreignReporter") else "US",
                        "period": kind, "end": end, "revenue": vals[0], "cost": vals[1], "gross": vals[2],
                        "field": "|".join(f for f, _ in proof.changes), "after": "|".join(str(v) for _, v in proof.changes),
                        "category": "bridge-corrected" if proof.changes else "bridge-retained", "reason": proof.reason,
                        "source": proof.source, "tags": "|".join(proof.tags), "filedInputs": "|".join(map(str, proof.filed))})
    return results, changed

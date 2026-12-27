"""Compare attribution inside ONE consolidated SEC statement. Never derive a parent income or EPS."""
import json
from datetime import date
from functools import lru_cache
from math import isclose
from pathlib import Path

KIND = "foreign-statement-attribution"
TOTAL = "ProfitLoss"
PARENT = {"ifrs-full": "ProfitLossAttributableToOwnersOfParent", "us-gaap": "NetIncomeLoss"}
MINORITY = {"ifrs-full": "ProfitLossAttributableToNoncontrollingInterests",
            "us-gaap": "NetIncomeLossAttributableToNoncontrollingInterest"}
COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"
REDEEMABLE = "NetIncomeLossAttributableToRedeemableNoncontrollingInterest"
PRODUCT = {"ifrs-full": "RevenueFromSaleOfGoods", "us-gaap": "SalesRevenueGoodsNet"}
REVENUE = {"ifrs-full": "Revenue", "us-gaap": "Revenues"}


def concepts(taxonomy):
    return (TOTAL, PARENT[taxonomy], MINORITY[taxonomy], COMMON, REDEEMABLE, PRODUCT[taxonomy], REVENUE[taxonomy])


def income(row, held, taxonomy):
    """Returns a *filed* number, or a reason to retain. An EPS numerator is not the parent concept."""
    if held is None or row.get(TOTAL) != held:
        return None, "no-cofiled-matching-total"
    parent, nci, common = row.get(PARENT[taxonomy]), row.get(MINORITY[taxonomy]), row.get(COMMON)
    tag = PARENT[taxonomy]
    if any(name in row and row[name] is None for name in (tag, MINORITY[taxonomy])):
        return None, "ambiguous-parent-or-minority-context"
    if parent is None:
        # Does not fill from subtraction. The explicitly disclosed common amount may represent the
        # parent ONLY when the same statement proves they are numerically identical (no residual).
        if taxonomy != "us-gaap" or common is None or nci is None or common + nci != held:
            return None, "no-proven-parent-not-an-eps-numerator"
        parent, tag = common, COMMON
    if parent == held or nci == 0:
        return None, "no-minority-difference"
    if not parent or not held or parent * held < 0 or max(abs(parent), abs(held)) >= min(abs(parent), abs(held)) * 1000:
        return None, "sign-or-scale-needs-primary-statement"
    if nci is not None and not isclose(parent + nci, held, abs_tol=1e-6, rel_tol=1e-12):
        return None, "contradictory-minority-allocation"
    return (parent, tag), "cofiled-parent-attribution"


def revenue(row, held, taxonomy):
    """Component vs top-line; omit ambiguous contexts and never extrapolate from product sales."""
    total = row.get(REVENUE[taxonomy])
    if (held is None or row.get(PRODUCT[taxonomy]) != held or
            total is None or not 0 < held < total):
        return None, "no-cofiled-product-and-total"
    return (total, REVENUE[taxonomy]), "cofiled-product-vs-total"


def decision(ledger, day, frequency, held, receipts=()):
    """Do not cherry-pick a matching comparative: choose latest filed evidence and require one scope."""
    if held is None:
        return None
    taxonomy = ledger.basis.taxonomy
    selector = income if frequency == "annual" else revenue
    expected = TOTAL if frequency == "annual" else PRODUCT[taxonomy]
    primary = PARENT[taxonomy] if frequency == "annual" else REVENUE[taxonomy]
    candidates, comparatives = [], []
    for key, row in ledger.rows_for(day, frequency):
        allowed = (ledger.basis.annual_forms if frequency == "annual" else
                   ledger.basis.annual_forms | ledger.basis.interim_forms)
        if ledger.forms[key[2]] not in allowed:
            continue
        if expected in row or primary in row:
            comparatives.append((ledger.filings[key[2]], key, row))
        if expected not in row or not any(n in row for n in (
                (primary, COMMON, MINORITY[taxonomy]) if frequency == "annual" else (primary,))):
            continue
        pair, reason = selector(row, held, taxonomy)
        candidates.append((ledger.filings[key[2]], key, pair, reason))
    witnessed = [c for c in candidates if c[2] is not None]
    if witnessed:
        newest = max(c[0] for c in witnessed)
        current = [c for c in witnessed if c[0] == newest]
        if len({(k[0], p[0]) for _, k, p, _ in current}) == 1:
            _, key, (value, tag), reason = current[0]
            def still_same(k, pair):
                if k[0] != key[0]:
                    return False
                if pair is not None:
                    return pair[0] == value
                # A later comparative often repeats total and NCI but OMITS the parent tag (e.g. HSBC,
                # DEO). This veto check does not compute our replacement: it must still come from
                # the older complete same-accession statement. A changed or ambiguous allocation vetoes.
                row = ledger.rows[k]
                return (frequency == "annual" and primary not in row and row.get(TOTAL) == held
                        and row.get(MINORITY[taxonomy]) is not None and value + row[MINORITY[taxonomy]] == held)
            # Even an incomplete comparative can refute this allocation: a later revised parent-only
            # or total-only amount must not be ignored merely because no full pair can be extracted.
            no_contradiction = all(k[0] == key[0] and (primary not in row or row[primary] == value)
                                   and (expected not in row or row[expected] == held)
                                   for stamp, k, row in comparatives if stamp >= newest)
            if no_contradiction and all(still_same(k, pair) for stamp, k, pair, _ in candidates if stamp >= newest):
                return value, {**ledger.receipt([key], reason, tag), "accn": key[2]}
    # Untagged or poorly tagged statements: evidence in the reviewed source register must independently
    # identify the issuer, statement scope, currency, period, accession and both printed amounts.
    periods = ledger.rows_for(day, frequency)
    def reviewed_old(r):
        if r["old"] == held:
            return True
        # A fresh seed may select the very signed tag refuted by the printed primary. The original
        # consolidated total AND erroneous candidate must both be present in that same accession.
        return (frequency == "annual" and held != r["new"] and
                any(k[2] == r["accn"] and row.get(expected) == r["old"] and row.get(primary) == held
                    for k, row in periods))
    proofs = [r for r in receipts if r["end"] == day.isoformat() and r["period"] == frequency and reviewed_old(r)]
    if len({p["new"] for p in proofs}) == 1:
        r = max(proofs, key=lambda x: (x["filed"], x["accn"]))
        if any(stamp > r["filed"] and ((primary in info and info[primary] != r["new"])
                                      or (expected in info and info[expected] != r["old"]))
               for stamp, k, info in comparatives):
            return None  # a newer filing supersedes a literal review
        return r["new"], {**{k: r[k] for k in ("source", "accn", "currency", "why", "concept", "filed", "start")},
                          "sourceEnd": r["end"], "accessions": [r["accn"]], "taxonomy": taxonomy}
    return None


@lru_cache
def reviewed_statements():
    return json.loads(Path(__file__).with_name("foreign_attribution_receipts.json").read_text())


def unproven_seed_parent(ledger, day, selected, receipts):
    """A fresh seed must not turn a contradicted signed tag back into 'parent profit'.
    Existing historical cells are left alone. This does not substitute an inferred amount."""
    if selected is None:
        return None
    tax = ledger.basis.taxonomy
    if any(r["period"] == "annual" and r["end"] == day.isoformat() and r["new"] == selected for r in receipts):
        return None
    annual = [(k, row) for k, row in ledger.rows_for(day, "annual")
              if ledger.forms[k[2]] in ledger.basis.annual_forms and row.get(TOTAL) is not None
              and (PARENT[tax] in row or MINORITY[tax] in row or REDEEMABLE in row)]
    if not annual:
        return None
    latest = max(ledger.filings[k[2]] for k, _ in annual)
    statuses = []
    for k, row in annual:
        if ledger.filings[k[2]] != latest:
            continue
        total, parent, minority = row[TOTAL], row.get(PARENT[tax]), row.get(MINORITY[tax])
        if selected != parent and selected != total:
            return None
        # Merely contradictory tags, without minority allocation or a reviewed original, are not
        # evidence for erasing a number. Preserve existing SEC continuity/anchor checks.
        has_nci = minority not in (None, 0) or row.get(REDEEMABLE) not in (None, 0)
        if not has_nci:
            return None
        proven, why = income(row, total, tax)
        if (proven is not None and proven[0] == selected) or selected == parent == total:
            return None
        if selected == total and minority == 0:
            return None
        statuses.append((k, why))
    if statuses:
        keys = [k for k, _ in statuses]
        return ledger.receipt(keys, "unverified-new-seed-parent-allocation")
    return None

def unproven_seed_sales(ledger, day, held, receipts):
    """A known component-only series is not a total. On a new sparse seed wait for the face of the statement."""
    if held is None:
        return None
    tax = ledger.basis.taxonomy
    component = PRODUCT[tax]
    known_detail = any(r["why"] == "consolidated-quarter-product-vs-total" for r in receipts)
    found = []
    for k, row in ledger.rows_for(day, "quarterly"):
        if row.get(REVENUE[tax]) == held or ledger.income_identity(row, held):
            return None
        if row.get(component) == held or (known_detail and row.get("RevenueFromContractsWithCustomers") == held):
            found.append(k)
            # The contractual-revenue field alone cannot distinguish a retrospective segment/product schedule
            # from the face. Do not change a regular multi-line income statement on that basis alone.
            if row.get(component) != held and any(row.get(t) is not None for t in (*ledger.names["grossProfit"],
                    *ledger.names["costOfRevenue"], *ledger.names["netIncome"])):
                return None
    if found and not any(r["period"] == "quarterly" and r["end"] == day.isoformat() and r["new"] == held for r in receipts):
        return ledger.receipt(found, "unverified-new-seed-component-sales")
    return None

def retain_pending(document, previous):
    """Do not restore the identical quarantined input on the next ordinary vendor merge;
    a different amount or new proven allocation clears the marker."""
    if not previous or previous.get("currency") != document.get("currency"):
        return
    pending = []
    quality = document.get("quality") or {}
    for r in (previous.get("quality") or {}).get("attributionPending", ()):
        section = document.get(r["period"], {})
        if r["end"] not in section.get("end", ()):
            continue
        i = section["end"].index(r["end"])
        col = section.get("values", {}).get(r["field"])
        if not col or col[i] not in (None, r["asFiled"]):
            continue
        if any(v.get("kind") == KIND and v.get("period") == r["period"] and v.get("end") == r["end"]
               and v.get("field") == r["field"] and v.get("new") == col[i] for v in quality.get("revisions", ())):
            continue
        pending.append(r)
        col[i] = None
    if pending:
        document.setdefault("quality", {})["attributionPending"] = pending


def retired_issuer_matches(document, ledger):
    """Old tickers may be reused. Require two independent annual statement fields from one accession,
    in two different years, before touching an off-roster issuer. Excludes the two repair targets and EPS."""
    section = document.get("annual") or {}
    ends, columns = section.get("end", []), section.get("values", {})
    anchors = set()
    for i, end in enumerate(ends):
        day = date.fromisoformat((section.get("secEnd") or [None] * len(ends))[i] or end)
        per_accession = {}
        for instant, fields in ((True, ("totalAssets", "cash", "equity")),
                                (False, ("grossProfit", "operatingIncome", "operatingCashFlow"))):
            for key, row in ledger.rows_for(day, "annual", instant):
                if ledger.forms[key[2]] not in ledger.basis.annual_forms:
                    continue
                for name in fields:
                    col = columns.get(name, ())
                    if (i < len(col) and col[i] and any(row.get(t) == col[i] for t in ledger.names.get(name, ()))):
                        per_accession.setdefault(key[2], set()).add((name, col[i]))
        if any(len({name for name, value in pairs}) >= 2 and len({value for name, value in pairs}) >= 2
               for pairs in per_accession.values()):
            anchors.add(day.year)
            if len(anchors) == 2:
                return True
    return False

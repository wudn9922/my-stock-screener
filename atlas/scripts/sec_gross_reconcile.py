"""US revenue / gross-profit reconciliation. Only direct, same-filing witnesses.

The legacy revenue backfill establishes that old tags can be totals, but its
cross-filing/other-period proofs are not sufficient for replacing an existing
number. In this pass use the exact identity within one accession instead.
"""
from collections import defaultdict
from dataclasses import dataclass
import re

import filing_gross_profit as gp
import filed_review_arbitration as arb
import fiscal_reconcile
import sec_legacy_total_sales as legacy

REVENUE = tuple(dict.fromkeys((*gp.TOTALS, *legacy.TOTAL, *legacy.LEGACY)))
COST = tuple(dict.fromkeys((*gp.COSTS, *legacy.COST)))
PARTIAL = frozenset(gp.PARTS) | {"NoninterestIncome", "InterestIncomeExpenseNet"}
FIELDS = gp.FIELDS
KIND = gp.KIND
OP, EXPENSE, GROSS = legacy.OPERATING, legacy.EXPENSE, legacy.GROSS
OPEX = ("OperatingExpenses", "OperatingExpense")
FORMS = {"10-K", "10-Q", "20-F", "40-F", "6-K"}
MONEY = re.compile(r"[A-Z]{3}")
ACC = legacy.ACC


@dataclass(frozen=True)
class Evidence:
    category: str
    reason: str
    changes: tuple = ()
    accession: str = ""
    start: str = ""
    currency: str = ""
    taxonomy: str = ""
    inputs: tuple = ()
    source: str = ""

    def public(self):
        return {"category": self.category, "reason": self.reason,
                "accession": self.accession, "start": self.start, "currency": self.currency,
                "taxonomy": self.taxonomy, "inputs": dict(self.inputs), "source": self.source}


def index(payload, cik, ends):
    """Read only matching issuer/period/undimensioned companyfacts, in every monetary unit."""
    rows = defaultdict(lambda: defaultdict(dict))
    if str((payload or {}).get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        return rows
    for tax in ("us-gaap", "ifrs-full"):
        for tag, concept in payload.get("facts", {}).get(tax, {}).items():
            if tag not in (*REVENUE, *COST, *PARTIAL, GROSS, OP, EXPENSE, *OPEX, *legacy.INCOME) and not legacy.other_sales(tag):
                continue
            for unit, values in concept.get("units", {}).items():
                if not MONEY.fullmatch(unit):
                    continue
                for row in values:
                    start, end, acc, filed, value = (row.get(k) for k in ("start", "end", "accn", "filed", "val"))
                    if (end not in ends or not gp.number(value) or not ACC.fullmatch(acc or "")
                            or row.get("form", "").removesuffix("/A") not in FORMS
                            or any(row.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg"))
                            or not legacy.date_value(filed) or end > filed):
                        continue
                    kind = legacy.frequency(start, end)
                    if kind:
                        rows[kind, end][tax, unit, start, acc].setdefault(tag, set()).add(value)
    return rows


def one(row, tags):
    return gp.unique(row, tags)


def scaled(old, new):
    # Classification only. The scale factor never creates a correction.
    return any(abs(old * factor - new) <= factor / 2 for factor in (1000, 1000000))


def has_component(row, old):
    return any(old in row.get(tag, ()) for tag in PARTIAL) or gp.partial_witness(row, old)


def receipt(cik, key, category, reason, changes=(), inputs=()):
    tax, unit, start, acc = key
    return Evidence(category, reason, tuple(changes), acc, start, unit, tax, tuple(inputs),
                    f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm")


def bridges(row, cik, acc, allow_discontinued=False):
    """Candidate direct totals, never a sum of disjoint revenue components."""
    face = gp.FACE_ROLES.get((str(cik).lstrip("0"), acc))
    # Prefer a directly filed total cost. A product-only cost cannot override a
    # broad cost, except that the existing filed face-role receipt disambiguates.
    priority = next((group for group in (("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales"),
                                         ("CostOfGoodsSold", "CostOfServices")) if legacy.values(row, group)), ())
    ct, cost = one(row, (face[1],) if face and face[1] else priority)
    gt, gross = one(row, (GROSS,))
    et, expense = one(row, (EXPENSE,))
    ot, operating = one(row, (OP,))
    for tag in (face[0],) if face else REVENUE:
        amounts = row.get(tag, set())
        if len(amounts) != 1:
            continue
        value = next(iter(amounts))
        if tag in legacy.LEGACY and not face:
            components = legacy.components(row, tag) - legacy.SUBSETS - {
                "RevenuesFromTransactionsWithOtherOperatingSegmentsOfSameEntity",
                "CashFlowHedgeGainLossReclassifiedToRevenueNet",
            }
            if allow_discontinued:
                # The separately disclosed discontinued operation is outside
                # the continuing-operation gross and operating-income anchors.
                components.discard("DisposalGroupIncludingDiscontinuedOperationRevenue")
            if tag == "HealthCareOrganizationRevenue":
                components -= legacy.HEALTH_SUBSETS
            # A tagged, identical broad total can establish that the legacy
            # line is total even when the filing discloses individual pieces.
            if components and value not in legacy.values(row, legacy.TOTAL):
                continue
        # Legacy helper's same-filing proof (not its cross-filing extensions).
        # A contradictory operating identity may describe a different
        # expense subtotal; accept only the individually exact bridge.
        if cost is not None and gross is not None and value - cost == gross:
            yield tag, value, cost, gross, ((tag, value), (ct, cost), (gt, gross))
        if expense is not None and operating is not None and value - expense == operating:
            yield tag, value, cost, gross, ((tag, value), (et, expense), (ot, operating))


def decide(cik, filings, vals, operating=None, income=None, currency=None, standard=None):
    old_r, old_c, old_g = vals
    candidates, partial, observed, alternative_unit, scale_hint, same_currency, gross_hint = [], [], [], [], [], [], []
    complete_unit_witnesses = set()
    for key, facts in sorted(filings.items()):
        tax, unit, start, acc = key
        if standard in ("us-gaap", "ifrs") and tax != ("us-gaap" if standard == "us-gaap" else "ifrs-full"):
            continue
        if unit != currency:
            if old_r in legacy.values(facts, REVENUE) or old_g in facts.get(GROSS, ()):
                alternative_unit.append((key, facts))
            continue
        same_currency.append((key, facts))
        _, filed_g = one(facts, (GROSS,))
        _, filed_op = one(facts, (OP,))
        ni_tag, filed_ni = one(facts, legacy.INCOME)
        if old_r in legacy.values(facts, REVENUE) or old_g in facts.get(GROSS, ()):
            observed.append((key, facts))
        gross_anchor = old_g == filed_g
        op_anchor = operating is not None and operating == filed_op
        income_anchor = income is not None and income == filed_ni
        # A same-period alternative in a different consolidation scope must
        # not win just because it is larger. Anchor to the stored statement.
        for _tag, r, c, g, inputs in bridges(facts, cik, acc, gross_anchor and op_anchor):
            bridge = "gross-identity" if GROSS in dict(inputs) else "operating-identity"
            if bridge == "gross-identity" and gross_anchor and op_anchor and income_anchor:
                complete_unit_witnesses.add((r, c))
            if r == old_r and g == old_g and c is not None and c < 0 and bridge == "gross-identity":
                changes = () if old_c in (None, c) else (("costOfRevenue", c),)
                candidates.append(receipt(cik, key, "special", "filed-negative-cost", changes, inputs))
            elif r != old_r and r > 0 and r >= old_g and (gross_anchor or op_anchor and income_anchor):
                # Do not substitute a revenue of another basis when gross or
                # costs in this filing contradict the displayed statement.
                if g is not None and g != old_g:
                    continue
                if c is not None and old_c is not None and c != old_c:
                    # A filing may store *every* monetary amount in thousands.
                    # A later complete, exact USD statement matching the
                    # previously stored gross, operating income AND parent
                    # income proves both the sales and cost units (VANI).
                    if (bridge == "gross-identity" and gross_anchor and op_anchor and income_anchor
                            and old_c > 0 and c > 0 and any(old_r * factor == r and old_c * factor == c
                                                           for factor in (1000, 1000000))):
                        candidates.append(receipt(cik, key, "unit", "same-filing-double-unit-bridge",
                                                  (("revenue", r), ("costOfRevenue", c)),
                                                  (*inputs, (OP, filed_op), (ni_tag, filed_ni))))
                    continue
                if bridge == "operating-identity" and not op_anchor:
                    continue
                if bridge == "gross-identity" and not gross_anchor:
                    continue
                category = "unit" if scaled(old_r, r) else "revenue-component" if (
                    has_component(facts, old_r)) else "revenue-scope"
                candidates.append(receipt(cik, key, category, bridge, (("revenue", r),), inputs))
            elif r == old_r and c is not None and old_c == c and bridge == "gross-identity" and g != old_g:
                # Do not shrink the gross to a differently scaled statement
                # whose operating/net-income numbers also contradict the
                # stored period. A matching R/C alone is not a valid anchor.
                scope = [(operating, filed_op), (income, filed_ni)]
                compared = [(a, b) for a, b in scope if a is not None and b is not None]
                if compared and all(a != b for a, b in compared):
                    gross_hint.append((key, facts))
                    continue
                candidates.append(receipt(cik, key, "gross", bridge, (("grossProfit", g),), inputs))
        if has_component(facts, old_r) and (gross_anchor or op_anchor and income_anchor):
            # Explicit hedge / intersegment / non-operating concept refutes
            # treating it as total revenue, independently of the right total.
            tags = tuple((t, old_r) for t in sorted(PARTIAL) if old_r in facts.get(t, ()))
            if tags and any(r != old_r and r > 0 for r in legacy.values(facts, REVENUE)):
                partial.append(receipt(cik, key, "revenue-component", "filed-part-not-total-no-bridge",
                                       (("revenue", None),), tags))
        if gross_anchor and any(scaled(old_r, v) for v in legacy.values(facts, REVENUE)):
            scale_hint.append((key, facts))
        # Existing gross-review engine proved some malformed filed gross tags
        # directly from filed face sales and costs. A stored cost and revenue
        # must independently agree, and the exact gross identity is arithmetic
        # on the same accession, not a vendor estimate.
        face = gp.FACE_ROLES.get((str(cik).lstrip("0"), acc))
        rt, r = one(facts, (face[0],) if face else gp.TOTALS)
        ct, c = one(facts, (face[1],) if face and face[1] else ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales"))
        if (old_r == r and old_c == c and c is not None and c >= 0
                and filed_g == old_g and not has_component(facts, old_r)
                and (op_anchor or income_anchor or face) and r - c != old_g):
            # An inconsistent filed GrossProfit alone proves only that one of
            # R/C/G is wrong. Independently establish G from filed operating
            # expenses + operating income (or a filed total-cost identity).
            # Existing face-role receipts cite the original statement itself.
            xt, x = one(facts, OPEX)
            et, expense = one(facts, (EXPENSE,))
            proof = ((xt, x), (OP, filed_op)) if x is not None and filed_op is not None and x + filed_op == r - c else ()
            if not proof and expense is not None and filed_op is not None and expense + filed_op == r:
                proof = ((et, expense), (OP, filed_op))
            if proof or face and face[1]:
                candidates.append(receipt(cik, key, "gross", "filed-sales-less-total-cost",
                                          (("grossProfit", r-c),), ((rt, r), (ct, c), (GROSS, old_g), *proof)))
            else:
                gross_hint.append((key, facts))
    if any(c.reason == "same-filing-double-unit-bridge" for c in candidates) and len(complete_unit_witnesses) > 1:
        return Evidence("other", "conflicting-same-period-unit-bridges")
    if candidates and len({c.start for c in candidates}) > 1:
        return Evidence("other", "conflicting-period-starts")
    # Different valid totals/versions do not vote. Only one correction
    # across the independently anchored receipts may survive.
    if candidates and len({c.changes for c in candidates}) == 1:
        result = sorted(candidates, key=lambda c: (c.reason == "gross-identity", c.accession))[-1]
        if result.category in ("revenue-scope", "revenue-component") and any(
                has_component(f, old_r) for _, f in observed):
            result = Evidence(**{**result.__dict__, "category": "revenue-component"})
        return result
    if not candidates and partial and len({p.changes for p in partial}) == 1:
        return partial[-1]
    category, reason = ("other", "conflicting-same-period-bridges") if candidates else ("other", "no-exact-filing-identity")
    witnesses = observed
    if not candidates and scale_hint:
        category, reason, witnesses = "unit", "scaled-filing-hint-without-bridge", scale_hint
    elif not candidates and gross_hint:
        category, reason, witnesses = "other", "gross-disagrees-no-independent-bridge", gross_hint
    elif not candidates and alternative_unit:
        category, reason, witnesses = "currency", "different-currency-witness-not-convertible", alternative_unit
    elif not candidates and any(has_component(f, old_r) for _, f in observed):
        category, reason = "revenue-component", "possible-component-no-proved-total"
    if not witnesses:
        witnesses = same_currency
    if witnesses:
        key, row = witnesses[-1]
        inputs = tuple((t, v) for t in (*REVENUE, *sorted(PARTIAL), GROSS, *COST, EXPENSE, *OPEX, OP)
                       for v in row.get(t, ()) if v in vals or t == GROSS)
        return receipt(cik, key, category, reason, inputs=inputs)
    return Evidence(category, reason)


def row_values(section, i):
    return tuple(gp.cell(section.get("values", {}), f, i) for f in FIELDS)


def bad(vals):
    """Gross profit above revenue, beyond rounding."""
    return gp.number(vals[0]) and gp.number(vals[2]) and vals[2] > vals[0] and not gp.equal(vals[0], vals[2])


def drop_receipt(section, i):
    section["grossInput"][i] = None
    if not any(section["grossInput"]):
        section.pop("grossInput")
    return True


def snapshot(document):
    """Local pre-import receipt for comparing candidates, not evidence of correctness."""
    return {"currency": document.get("currency"), "standard": document.get("standard"),
            "rows": {kind: {end: {"asOf": gp.cell(section, "secEnd", i) or end,
                                 "values": list(row_values(section, i)),
                                 "sources": [gp.cell(section, "fieldSrc", i), gp.cell(section, "src", i)]}
                            for i, end in enumerate(section.get("end", ()))}
                     for kind in ("annual", "quarterly") if (section := document.get(kind) or {})},
            "earlier": [snapshot(block) for block in document.get("earlier") or () if isinstance(block, dict)]}


def previous_row(prior, document, kind, end, asof):
    if (prior is None or prior.get("currency") != document.get("currency")
            or prior.get("standard") != document.get("standard")):
        return None
    old = prior.get("rows", {}).get(kind, {}).get(end)
    return old if old and old.get("asOf") == asof else None


def write_value(section, i, field, value, source=None):
    col = section["values"].setdefault(field, [None] * len(section["end"]))
    col[i] = value
    if source:
        sources = gp.cell(section, "fieldSrc", i) or {}
        if sources.get(field, gp.cell(section, "src", i)) != source:
            section.setdefault("fieldSrc", [None] * len(section["end"]))[i] = {**sources, field: source}


def restore(document, cik=None):
    """Never re-offer the old value refuted by this pass, even without today's archive."""
    changed = False
    pins = arb.pinned_values(document)
    for r in reversed((document.get("quality") or {}).get("revisions") or []):
        if (r.get("kind") != KIND or not r.get("strictGross")
                or cik and r.get("cik") and str(cik).lstrip("0") != str(r["cik"]).lstrip("0")):
            continue
        section = document.get(r.get("period")) or {}
        if (r.get("end") not in section.get("end", ()) or r.get("currency") != document.get("currency")
                or r.get("standard") != document.get("standard")):
            continue
        i = section["end"].index(r["end"])
        field = r.get("field")
        if field not in FIELDS or (gp.cell(section, "secEnd", i) or r["end"]) != r.get("asOf"):
            continue
        if arb.blocks_reverse(pins.get((r["period"], r["end"], field)), r.get("old"), r.get("new")):
            continue
        if gp.cell(section.get("values", {}), field, i) == r.get("old"):
            write_value(section, i, field, r.get("new"), "sec" if r.get("new") is not None else None)
            changed = True
    return changed


def gross_holds(document):
    """Previous unsuccessful gross checks can select a row, never certify a price or scope."""
    result = {}
    for r in (document.get("quality") or {}).get("revisions", ()):
        if r.get("kind") != KIND or r.get("field") != "grossProfit":
            continue
        key = r.get("period"), r.get("end")
        result.pop(key, None)  # a later correction/hold supersedes the old one
        observed = r.get("observed")
        if (not r.get("strictGross") and r.get("decision") == "unverified"
                and r.get("reason") in {"conflicting-filings", "no-matching-filing-scope"}
                and r.get("new") is None and isinstance(observed, list) and len(observed) == 3
                and r.get("old") == observed[2] and gp.suspect(observed[0], observed[2])
                and observed[2] > observed[0] * 1.02 and r.get("currency") == document.get("currency")):
            result[key] = r
    return result


def held_sales_proof(cik, filings, vals, op, ni, currency, standard):
    """The withheld gross is only a lead. Require two independent *stored* scope anchors
    on the same filing as the direct sales bridge. Never republish its gross or fill blanks."""
    global_proof = decide(cik, filings, vals, op, ni, currency, standard)
    changes = dict(global_proof.changes)
    if not changes or "revenue" not in changes or not changes.keys() <= {"revenue", "costOfRevenue"}:
        return Evidence("other", global_proof.reason if not changes else "no-proven-sales-correction")
    if any(not gp.number(value) or not gp.number(vals[FIELDS.index(field)]) for field, value in changes.items()):
        return Evidence("other", "no-proven-sales-correction")
    if not gp.number(op) or not gp.number(ni):
        return Evidence("other", "missing-independent-income-anchors")
    for key, facts in sorted(filings.items(), key=lambda entry: entry[0][-1]):
        tax, unit, _, _ = key
        if unit != currency:
            continue
        # Parent income is not necessarily consolidated ProfitLoss or the EPS numerator.
        parent = "NetIncomeLoss" if tax == "us-gaap" else "ProfitLossAttributableToOwnersOfParent"
        if facts.get(OP) != {op} or facts.get(parent) != {ni}:
            continue
        same = decide(cik, {key: facts}, vals, op, ni, currency, standard)
        if same.changes != global_proof.changes:
            continue
        if (same.reason != "same-filing-double-unit-bridge"
                and not (vals[0] in legacy.values(facts, REVENUE) or has_component(facts, vals[0]))):
            continue
        # Cite one equivalent same-filing witness; do not undo the existing gross hold.
        return receipt(cik, key, same.category, same.reason, same.changes,
                       dict((*same.inputs, (OP, op), (parent, ni))).items())
    return Evidence("other", "no-cofiled-sales-and-income-anchors")


def refresh_existing_year_holds(document, facts, day, years):
    """The yearly gate precedes this final gate. Refresh only the reason on an existing
    revenue comparison hold, using its own canonical classifier; never copy financial values."""
    if not years:
        return False
    reviewed, _ = fiscal_reconcile.reconcile(document, facts, day)
    changed = False
    for kind in ("annual", "quarterly"):
        series = document.get(kind) or {}
        for i, mark in enumerate(series.get("yearBasis") or ()):
            if not mark or not mark.get("revenue") or gp.cell(series, "fy", i) not in years:
                continue
            after = gp.cell(reviewed[kind], "yearBasis", i) or {}
            if after.get("revenue") and after["revenue"] != mark["revenue"]:
                mark["revenue"] = after["revenue"]
                changed = True
    return changed


def review(document, cik, archive, day, prior=None, guarded=False, financial=False, incoming=None):
    """Existing unresolved pairs are retained; new/changed pairs cannot leak through publication."""
    pins = arb.pinned_values(document)
    changed = restore(document, cik)
    events, rows = [], []
    holds, rechecks, changed_years = gross_holds(document), set(), set()
    currency, standard = document.get("currency"), document.get("standard")
    for kind in ("annual", "quarterly"):
        sec = document.get(kind) or {}
        for i, end in enumerate(sec.get("end", ())):
            vals = row_values(sec, i)
            asof = gp.cell(sec, "secEnd", i) or end
            old = previous_row(prior, document, kind, end, asof)
            old_vals = tuple(old["values"]) if old else None
            # What tonight's imports brought, before the other review blanked an unproved gross profit.
            came = previous_row(incoming, document, kind, end, asof)
            came = tuple(came["values"]) if came else vals
            refused = guarded and bad(came) and came != old_vals and vals in (came, (*came[:2], None))
            upstream = gp.cell(sec, "grossInput", i)
            raw_vals = (upstream or {}).get("values") if isinstance(upstream, dict) else None
            held = holds.get((kind, end))
            observation = tuple(held["observed"]) if held and held.get("asOf") == asof else None
            if (observation and vals[2] is None and vals[:2] == observation[:2]
                    and (not upstream or raw_vals == list(observation)
                         and upstream.get("asOf") == asof and upstream.get("currency") == currency)
                    and (not guarded or old_vals in (observation, vals))):
                rows.append((kind, sec, i, end, observation, vals, refused))
                rechecks.add((kind, end))
            elif (guarded and isinstance(raw_vals, list) and len(raw_vals) == 3
                    and gp.number(raw_vals[0]) and gp.number(raw_vals[2]) and raw_vals[2] > raw_vals[0]):
                rows.append((kind, sec, i, end, tuple(raw_vals), vals, refused))
            elif refused:
                rows.append((kind, sec, i, end, came, vals, True))
            elif gp.suspect(vals[0], vals[2]) and vals[2] > vals[0] * 1.02:
                rows.append((kind, sec, i, end, vals, vals, False))
            elif guarded and old_vals is not None and gp.suspect(old_vals[0], old_vals[2]) and old_vals != vals:
                # An earlier producer can silently replace the wrong revenue
                # with a guessed total and make the ratio look plausible.
                rows.append((kind, sec, i, end, old_vals, vals, False))
    if not cik and document["symbol"] in gp.HISTORICAL_CIK:
        historic, through = gp.HISTORICAL_CIK[document["symbol"]]
        if all(end <= through for _, _, _, end, _, _, _ in rows):
            cik = historic
    raw = archive.company_facts(cik) if rows and archive and cik else None
    indexed = index(raw, cik, {gp.cell(s, "secEnd", i) or end for _, s, i, end, _, _, _ in rows})
    for kind, sec, i, end, vals, current, refused in rows:
        asof = gp.cell(sec, "secEnd", i) or end
        old = previous_row(prior, document, kind, end, asof)
        held = {r.get("field"): r.get("new") is None for r in (document.get("quality") or {}).get("revisions", ())
                if r.get("kind") == "foreign-filing-basis" and r.get("period") == kind and r.get("end") == end}
        upstream = gp.cell(sec, "grossInput", i)
        if upstream and (upstream.get("asOf") != asof or upstream.get("currency") != currency):
            proof = Evidence("other", "producer-period-or-currency-mismatch")
        elif any(held.values()):
            proof = Evidence("other", "foreign-filing-basis-hold")
        elif financial:
            # Existing, independently confirmed financial-statement-format rule.
            proof = Evidence("special", "financial-statement-no-gross-line", (("grossProfit", None),))
        else:
            evaluate = held_sales_proof if (kind, end) in rechecks else decide
            proof = evaluate(cik, indexed.get((kind, asof), {}), vals,
                           gp.cell(sec.get("values", {}), "operatingIncome", i),
                           gp.cell(sec.get("values", {}), "netIncome", i), currency, standard)
        locks = {field: r for field, value in zip(FIELDS, current, strict=True)
                 if (r := pins.get((kind, end, field))) and r["new"] == value}
        if any(arb.blocks_reverse(locks.get(f), current[FIELDS.index(f)], v) for f, v in proof.changes):
            proof = Evidence("other", "filed-period-or-basis-conflict")
        if ("revenue" in locks and current[2] is None and bad(vals) and
                (not proof.changes or dict(proof.changes).get("grossProfit") is None)):
            # The previous gate already withheld an unproved gross. Reusing
            # the last published trio would revert the certified revenue or
            # resurrect the incompatible gross. Keep its explicit hold.
            if upstream:
                changed = drop_receipt(sec, i) or changed
            continue
        events.append({"symbol": document["symbol"], "market": "foreign" if document.get("foreignReporter") else "US",
                       "period": kind, "end": end, "revenue": vals[0], "cost": vals[1], "gross": vals[2],
                       "field": proof.changes[0][0] if proof.changes else "", "after": proof.changes[0][1] if proof.changes else "",
                       "category": proof.category, "reason": proof.reason, "source": proof.source,
                       "tags": "|".join(t for t, _ in proof.inputs), "filedInputs": "|".join(str(v) for _, v in proof.inputs)})
        if (kind, end) in rechecks and not proof.changes:
            # Keep the explicit existing hold, but do record why the sales recheck had no proof.
            if upstream:
                changed = drop_receipt(sec, i) or changed
            continue
        # The current pair makes sense: another step already proved the total, or the gross profit was blanked.
        # Only an exact same-filing answer may replace it; a missing proof never brings the refuted figures back.
        if current != vals and not bad(current) and not refused and (not proof.changes or any(v is None for _, v in proof.changes)):
            events.pop()
            if upstream:
                changed = drop_receipt(sec, i) or changed
            continue
        witness = proof.public()
        marker = None
        existing = gp.cell(sec, "grossReview", i)
        if (not indexed.get((kind, asof)) and existing and existing.get("category") == "keep"
                and existing.get("reason") == "filed-negative-cost" and existing.get("observed") == list(current)
                and existing.get("currency") == currency and existing.get("asOf") == asof):
            # Exact prior proof remains applicable during an archive outage.
            if upstream:
                changed = drop_receipt(sec, i) or changed
            continue
        if proof.changes:
            # Resolve only the proved cells. If an upstream import already
            # changed the suspect old pair, do not accept its other guesses.
            if ((kind, end) in rechecks and kind == "quarterly" and (gp.cell(sec, "yearBasis", i) or {}).get("revenue")
                    and (fy := gp.cell(sec, "fy", i)) is not None):
                changed_years.add(fy)
            retained = current if (kind, end) in rechecks else vals
            target = dict(zip(FIELDS, retained, strict=True))
            for field, lock in locks.items():
                if field not in dict(proof.changes):
                    target[field] = lock["new"]  # not an unproved sibling from an earlier source
            target.update(proof.changes)
            if current[2] is None and (kind, end) in holds and "grossProfit" not in dict(proof.changes):
                target["grossProfit"] = None
            if current != vals:
                for field, value in target.items():
                    if gp.cell(sec["values"], field, i) != value:
                        write_value(sec, i, field, value)
                        changed = True
            for field, value in proof.changes:
                before = vals[FIELDS.index(field)]
                if before == value:
                    continue
                present = gp.cell(sec["values"], field, i)
                origin = (gp.cell(sec, "fieldSrc", i) or {}).get(field, gp.cell(sec, "src", i))
                if present != value or value is not None and origin != "sec":
                    write_value(sec, i, field, value, "sec" if value is not None else None)
                    changed = True
                revision = {"kind": KIND, "strictGross": True, "period": kind, "end": end,
                            "field": field, "old": before, "new": value, "seen": day, "cik": str(cik) if cik else None,
                            "asOf": asof, "currency": currency, "standard": standard,
                            "decision": proof.category, **witness}
                ledger = document.setdefault("quality", {}).setdefault("revisions", [])
                if not any(all(r.get(k) == v for k, v in revision.items() if k != "seen") for r in ledger):
                    ledger.append(revision)
                    changed = True
        if proof.reason == "filed-negative-cost":
            marker = {"category": "keep", "reason": proof.reason, "original": vals[2],
                      "observed": list(row_values(sec, i)), "currency": currency, "asOf": asof, "source": proof.source, "evidence": witness}
        elif not proof.changes:
            marker = {"category": "revenue-unverified", "reason": proof.reason,
                      "original": vals[2], "observed": list(vals), "currency": currency, "asOf": asof,
                      "evidence": witness}
            if guarded and (old is None or tuple(old["values"]) != current):
                # Not a correction/claim of error: suppress new unverified
                # candidates and retain the last published values, if any.
                old_values = list(old["values"]) if old else [None, None, None]
                for field, lock in locks.items():
                    old_values[FIELDS.index(field)] = lock["new"]
                if locks and bad(old_values) and (not old or old_values != old["values"]):
                    old_values[2] = None  # no filing certifies this gross on the protected basis
                for field, before, previous in zip(FIELDS, current, old_values, strict=True):
                    if before == previous:
                        continue
                    src = old["sources"] if old else [None, None]
                    origin = (src[0] or {}).get(field, src[1])
                    write_value(sec, i, field, previous, origin)
                    changed = True
                marker["category"] = "basis-unverified"
                marker["held"] = [field for field, before, previous
                                  in zip(FIELDS, vals if refused else current, old_values, strict=True)
                                  if before != previous]
                if old and not bad(old_values):
                    marker = None   # back to published figures that agree with each other: nothing left to flag
        if (marker and existing and existing.get("category") == "basis-unverified"
                and existing.get("observed") == marker.get("observed")
                and tuple(row_values(sec, i)) == vals):
            marker = existing
        if upstream:
            changed = drop_receipt(sec, i) or changed
        if marker != existing:
            marks = sec.setdefault("grossReview", [None] * len(sec["end"]))
            marks[i] = marker
            if not any(marks):
                sec.pop("grossReview")
            changed = True
    changed = refresh_existing_year_holds(document, raw, day, changed_years) or changed
    for block in document.get("earlier") or ():
        if not isinstance(block, dict) or block.get("currency") is None:
            continue
        standalone = {**block, "symbol": document["symbol"], "market": "US", "foreignReporter": True}
        previous, before = ([b for b in (rows or {}).get("earlier", ())
                             if b.get("currency") == block.get("currency") and b.get("standard") == block.get("standard")]
                            for rows in (prior, incoming))
        subevents, touched = review(standalone, cik, archive, day, previous[0] if len(previous) == 1 else None,
                                    guarded, financial, before[0] if len(before) == 1 else None)
        if touched:
            changed = True
            for key in ("annual", "quarterly", "quality"):
                if key in standalone:
                    block[key] = standalone[key]
        events.extend({**row, "period": "earlier-" + row["period"]} for row in subevents)
    return events, changed


def assert_publishable(document, prior):
    """One last fail-closed check, including rows a future producer may add."""
    for kind in ("annual", "quarterly"):
        sec = document.get(kind) or {}
        pending = sec.get("grossInput")
        if pending is not None and (not isinstance(pending, list) or any(v is not None for v in pending)):
            raise ValueError("producer gross receipt was not reviewed")
        for i, end in enumerate(sec.get("end", ())):
            r, c, g = vals = row_values(sec, i)
            if not (gp.number(r) and gp.number(g) and g > r and not gp.equal(g, r)):
                continue
            asof = gp.cell(sec, "secEnd", i) or end
            old = previous_row(prior, document, kind, end, asof)
            if old and tuple(old["values"]) == vals:
                continue
            marker = gp.cell(sec, "grossReview", i) or {}
            evidence = marker.get("evidence") or {}
            inputs = evidence.get("inputs") or {}
            costs = [inputs[tag] for tag in COST if tag in inputs]
            revenues = [inputs[tag] for tag in REVENUE if tag in inputs]
            if (marker.get("category") == "keep" and marker.get("observed") == list(vals)
                    and marker.get("currency") == document.get("currency") and marker.get("asOf") == asof
                    and evidence.get("reason") == "filed-negative-cost"
                    and evidence.get("source", "").startswith("https://www.sec.gov/Archives/")
                    and r in revenues and inputs.get(GROSS) == g and len(costs) == 1 and costs[0] < 0
                    and r - costs[0] == g and c in (None, costs[0])):
                continue
            raise ValueError(f"unverified new revenue / gross profit: {kind} {end}")
    for block in document.get("earlier") or ():
        if not isinstance(block, dict) or block.get("currency") is None:
            continue
        old = [p for p in (prior or {}).get("earlier", ())
               if p.get("currency") == block.get("currency") and p.get("standard") == block.get("standard")]
        assert_publishable(block, old[0] if len(old) == 1 else None)

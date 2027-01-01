"""Domestic SEC conflicts: distinguish a candidate from a cell with a matched original filing.

An arithmetic comparison may corroborate a *filed* value, never supply a new value.
All amounts/evidence below are on the same US-GAAP context, accession and currency.
"""
from collections import defaultdict
from datetime import date
from math import isclose

from financial_basis_evidence import ACC, BASIC, BOTH, COMMON, EPS, SH, day, finite, same

KIND = "domestic-filed-conflict"
NET = "NetIncomeLoss"  # Parent net income, not ProfitLoss incl. non-controlling interests.
BSH = "WeightedAverageNumberOfSharesOutstandingBasic"
TAGS = {NET: "USD", "ProfitLoss": "USD", **dict.fromkeys(COMMON, "USD"),
        EPS: "USD/shares", BASIC: "USD/shares", BOTH: "USD/shares", SH: "shares", BSH: "shares"}
EPS_TAG = {"epsDiluted": EPS, "epsBasic": BASIC}


# The same-tag corroboration for operating lines uses reported totals, never creates a total by arithmetic.
MONEY = {
    "revenue": ("Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    "costOfRevenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "grossProfit": ("GrossProfit",),
}
TAGS.update({tag: "USD" for tags in MONEY.values() for tag in tags})


def dollar_line(v, field):
    vals = {v[tag] for tag in MONEY[field] if tag in v}
    return next(iter(vals)) if len(vals) == 1 else None


def gross_identity(v):
    r, c, g = (dollar_line(v, k) for k in MONEY)
    return all(finite(n) for n in (r, c, g)) and same(r-c, g)


def money_proof(row, field, orig, peers):
    v = orig[-1]
    new, old = dollar_line(v, field), row[field]
    if (not scale(new, old) or not gross_identity(v)
            or not all(same(dollar_line(v, k), row.get(k)) for k in MONEY if k != field)):
        return None
    tags = {tag for tag in MONEY[field] if same(v.get(tag), new)}
    if not any(any(same(peer[-1].get(tag), old) for tag in tags) for peer in peers):
        return None
    if any(finite(dollar_line(peer[-1], field)) and not same(dollar_line(peer[-1], field), new)
           and gross_identity(peer[-1]) for peer in peers):
        return None
    return new, {"tag": sorted(tags)[0], "start": orig[0], "accn": orig[2], "filed": orig[1],
                 "evidence": {k: dollar_line(v, k) for k in MONEY}}


def eligible(doc):
    return (doc.get("version") == 1 and doc.get("market") == "US"
            and doc.get("foreignReporter") is False and doc.get("currency") == "USD")


def at(column, index):
    return column[index] if isinstance(column, list) and index < len(column) else None


def scale(a, b):
    # A change in the mantissa (e.g. a later amendment) is a lead, never a multiplier.
    if not finite(a) or not finite(b) or a*b <= 0:
        return False
    r = max(abs(a), abs(b))/min(abs(a), abs(b))
    return any(isclose(r, f, rel_tol=.05) for f in (1000, 1_000_000))


def opposite(a, b):
    return finite(a) and finite(b) and a*b < 0 and same(abs(a), abs(b))


def groups(payload, ends, as_of):
    by_period = defaultdict(dict)
    facts = (payload.get("facts") or {}).get("us-gaap") or {}
    for tag, unit in TAGS.items():
        for fact in ((facts.get(tag) or {}).get("units") or {}).get(unit, ()):
            if not isinstance(fact, dict) or fact.get("end") not in ends or not finite(fact.get("val")):
                continue
            start, end, filed, acc, form = (fact.get(k) for k in ("start", "end", "filed", "accn", "form"))
            if (not day(start) or not day(end) or not day(filed) or not start < end <= filed <= as_of
                    or not ACC.fullmatch(str(acc)) or form not in ("10-K", "10-Q", "10-K/A", "10-Q/A", "8-K", "8-K/A")
                    or any(fact.get(k) for k in ("segment", "dimensions", "axis", "member"))):
                continue
            cell = by_period[(start, end, filed, acc, form)]
            value = fact["val"]
            cell[tag] = value if tag not in cell or cell[tag] == value else None
    indexed = defaultdict(list)
    for (start, end, filed, acc, form), vals in by_period.items():
        span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        period = "annual" if 350 <= span <= 380 and form.startswith("10-K") else "quarterly" if 80 <= span <= 102 else None
        if period:
            indexed[period, end].append((start, filed, acc, form, vals))
    return indexed


def eps_of(v, field):
    explicit, both = v.get(EPS_TAG[field]), v.get(BOTH)
    if (EPS_TAG[field] in v and explicit is None or BOTH in v and both is None
            or finite(explicit) and finite(both) and not same(explicit, both)):
        return None
    return explicit if explicit is not None else both


def dilution_conflict(diluted, basic):
    """Diluted above basic by more than subtraction explains. Annual minus three quarters of rounded EPS on a changing
    share count is off by a cent or two either way (Agilent 2022Q4: 1.24 and 1.23); that is no reason to blank a quarter."""
    return (finite(diluted) and finite(basic) and diluted > basic > 0
            and diluted - basic > max(.0201, .05 * basic))


def corroborates(eps, shares, numerator):
    return (finite(eps) and finite(shares) and finite(numerator) and shares > 0 and eps*numerator > 0
            and abs(eps * shares - numerator) <= .00500001 * shares)


def common_num(v, field):
    # The basic numerator is not interchangeable with diluted income when basic/diluted EPS differ.
    tags = [COMMON[1]] if field == "epsBasic" else [COMMON[0]]
    if field == "epsDiluted" and same(eps_of(v, "epsDiluted"), eps_of(v, "epsBasic")):
        tags.append(COMMON[1])
    candidates = {v[tag] for tag in tags if tag in v}
    if len(candidates) > 1 or None in candidates:
        return None
    return next(iter(candidates)) if candidates else v.get(NET)


def basis(doc, block, i, field):
    return {"currency": doc["currency"], "end": at(block.get("secEnd"), i) or block["end"][i],
            **({"splits": {k: v for k, v in (doc.get("split") or {}).items() if k in ("events","proven","adjusted","carried")}}
               if field in EPS_TAG else {})}


def check_filed(row, field, original, compared):
    """(value, receipt) or None; a structurally plausible but uncorroborated restatement wins the veto."""
    if field in MONEY:
        return money_proof(row, field, original, compared)
    v = original[-1]
    old = row[field]
    if field == "netIncome":
        new = v.get(NET)
        if not (scale(old, new) or opposite(old, new)):
            return None
        # Never exchange parent NI and common earnings. Require stored primary metrics on this filing's basis.
        eps, shares = eps_of(v, "epsDiluted"), v.get(SH)
        if (not same(shares, row.get("dilutedShares")) or not same(eps, row.get("epsDiluted"))
                or not same(common_num(v, "epsDiluted"), new) or not corroborates(eps, shares, new)):
            return None
        tag = NET
        if not any(same(peer[-1].get(NET), old) for peer in compared):
            return None  # no proof that the stored smaller/larger figure was on the same income basis
    else:
        tag = EPS_TAG[field] if EPS_TAG[field] in v else BOTH
        new = eps_of(v, field)
        if not opposite(old, new) or not same(v.get(NET), row.get("netIncome")):
            return None
        eps = new
        shares = v.get(SH if field == "epsDiluted" else BSH)
        if not same(v.get(SH), row.get("dilutedShares")):
            return None
        if not corroborates(eps, shares, common_num(v, field)):
            return None
    if field in EPS_TAG and new * v[NET] < 0 and same(common_num(v, field), -v[NET]):
        return None  # a loss entered as a positive common numerator (PROF 2025): the same slip on both sides
    for peer in compared:
        w = peer[-1]
        if field == "netIncome" and same(w.get(NET), old) and (eps_of(w, "epsDiluted") or eps_of(w, "epsBasic") or 0) * old > 0:
            return None  # a later filing corrected profit and EPS together (QUIT 2012Q3, a loss first entered as a gain)
        # Competing later evidence that confirms its own number is not refuted.
        x = w.get(NET) if field == "netIncome" else eps_of(w, field)
        if x is None or same(x, new):
            continue
        cf = "epsDiluted" if field == "netIncome" else field
        if corroborates(eps_of(w, cf), w.get(BSH if cf == "epsBasic" else SH), common_num(w, cf)):
            return None
    return new, {"tag": tag, "start": original[0], "accn": original[2], "filed": original[1],
                 "filedEps": eps, "filedShares": shares, "filedCommonIncome": common_num(v, "epsDiluted" if field == "netIncome" else field)}


def proposed_is_supported(v, field, proposed, row):
    """The proposed *printed* value has independent, same-filing support, not just a later date."""
    if field in MONEY:
        return (same(dollar_line(v, field), proposed) and gross_identity(v)
                and all(same(dollar_line(v, k), row.get(k)) for k in MONEY))
    if field == "netIncome":
        return (same(v.get(NET), proposed) and same(common_num(v,"epsDiluted"), proposed)
                and same(eps_of(v,"epsDiluted"), row.get("epsDiluted"))
                and same(v.get(SH), row.get("dilutedShares"))
                and corroborates(eps_of(v,"epsDiluted"), v.get(SH), proposed))
    if field in EPS_TAG:
        return (same(eps_of(v,field), proposed) and same(v.get(NET), row.get("netIncome"))
                and same(v.get(SH), row.get("dilutedShares"))
                and corroborates(proposed, v.get(BSH if field == "epsBasic" else SH), common_num(v,field)))
    return False


def hold_unverified_switches(result, current, payload):
    """An unproven new proposal must not become the baseline that the late review 'retains'.

    This is only the material-restatement path, with an existing domestic USD document,
    two real accession numbers, and a published prior value on precisely the same period.
    Filing-level evidence from the new accession releases a verified switch. A rejected
    proposal is an audit receipt, not a permanently refuted number.
    """
    if not current or not eligible(current) or "foreign-filer" in result.issues:
        return
    wanted = []
    for r in result.restatement_revisions:
        old, new, field = r.get("old"), r.get("new"), r.get("field")
        if (field in (*MONEY,*EPS_TAG,"netIncome","operatingIncome","pretaxIncome","taxProvision")
                and r.get("kind") == "restated" and ACC.fullmatch(str(r.get("accn")))
                and ACC.fullmatch(str(r.get("originalAccn"))) and r["accn"] != r["originalAccn"]
                and (scale(old,new) or field in (*EPS_TAG,"netIncome") and opposite(old,new))):
            wanted.append(r)
    if not wanted:
        return
    indexed = groups(payload, {r.get("secEnd") or r["end"] for r in wanted}, "9999-12-31")
    for r in wanted:
        p, end, field, old, new = (r[k] for k in ("period","end","field","old","new"))
        b = current.get(p) or {}
        if (b.get("end") or []).count(end) != 1:
            continue
        i = b["end"].index(end)
        sec_end = r.get("secEnd") or end
        if (not same(at(b.get("values",{}).get(field), i),old) or (at(b.get("secEnd"),i) or end) != sec_end):
            continue
        rows = [row for row in getattr(result,p) if row["end"] == end and same(row["values"].get(field),new)]
        if len(rows) != 1:
            continue
        row = rows[0]
        filings = [g for g in indexed.get((p,sec_end),()) if g[2] in (r["accn"],r["originalAccn"])]
        proposed = [g for g in filings if g[2] == r["accn"]]
        if (len(filings) == 2 and len(proposed) == 1 and len({g[0] for g in filings}) == 1
                and proposed_is_supported(proposed[0][-1], field, new, row["values"])):
            continue
        reason = "unit-or-sign-conflict; published-value-retained"
        retain_proposal(row, field, old, r, reason)
        if p == "annual":
            # Q4 can already have been computed from this annual proposal, and
            # the other quarters can already be on its new reporting scope.
            # Keep this one field on its old annual cycle. Never derive a replacement.
            for qr in result.restatement_revisions:
                if qr.get("period") != "quarterly" or qr.get("field") != field or qr.get("accn") != r["accn"] or qr.get("kind") != "restated":
                    continue
                qb = current.get("quarterly") or {}
                if (qb.get("end") or []).count(qr["end"]) > 1:
                    continue
                prior = at(qb.get("values",{}).get(field), qb["end"].index(qr["end"])) if qr["end"] in qb.get("end",()) else None
                for q in result.quarterly:
                    source = q.get("extra",{}).get("secFilingBasis") or {}
                    if (q["end"] == qr["end"] and source.get("accn") == r["accn"] and source.get("end") == sec_end
                            and same(q["values"].get(field),qr["new"])):
                        retain_proposal(q,field,prior,qr,"unverified-restated-annual; published-quarter-basis-retained")


def retain_proposal(row, field, prior, receipt, reason):
    if prior is None:
        row["values"].pop(field,None)
    else:
        row["values"][field] = prior
    filed_basis = row.get("extra",{}).get("secFilingBasis")
    if isinstance(filed_basis,dict):
        filed_basis["reportedFields"] = [f for f in filed_basis.get("reportedFields",[]) if f != field]
        filed_basis["retainedFields"] = sorted(set(filed_basis.get("retainedFields",())) | {field})
    receipt.update(kind="basis-unrestated",reason=reason,proposed=receipt["new"],old=prior,new=prior)


def release_supports(doc, end, field):
    """Older receipts without field-level detail must not be reinterpreted."""
    receipts = doc.get("q4EpsSources") or {}
    if end not in receipts:
        return False
    receipt = receipts[end]
    printed = receipt.get("reported") if isinstance(receipt,dict) else None
    explicit = {k for k in EPS_TAG if isinstance(printed,dict) and finite(printed.get(k))}
    return field in explicit if explicit else True


def field_derived(doc, i, field):
    """Only an exactly reproducible FY minus three independent quarters, not a row-wide derived flag."""
    b = doc["quarterly"]
    end, fy = b["end"][i], b["fy"][i]
    if (at(b.get("src"), i) != "sec" or at(b.get("derived"), i) != 1
            or (at(b.get("epsQuality"), i) or {}).get(field) != "Y"
            or release_supports(doc,end,field) or field in ((doc.get("secQ4EpsFacts") or {}).get(end) or {})
            or at(b.get("epsFiling"), i) or any((at(b.get(key), i) or {}).get(field) for key in ("fieldSrc", "epsClass"))
            or any((r.get("period"), r.get("end"), r.get("field")) == ("quarterly", end, field)
                   for r in (doc.get("quality") or {}).get("revisions") or [])):
        return False
    a = doc.get("annual") or {}
    if (a.get("fy") or []).count(fy) != 1:
        return False
    j = a["fy"].index(fy)
    annual = at((a.get("values") or {}).get(field), j)
    indices = [k for k, y in enumerate(b["fy"]) if y == fy and at(b.get("fq"), k) in (1, 2, 3)]
    if (len(indices) != 3 or {b["fq"][k] for k in indices} != {1, 2, 3} or at(a.get("end"), j) != end
            or any(b["end"][k] >= end for k in indices)):
        return False
    values = [at(b["values"].get(field), k) for k in indices]
    old = at(b["values"].get(field), i)
    return finite(annual) and finite(old) and all(finite(x) for x in values) and abs(annual-sum(values)-old) < .0006


def derived_receipt(doc, indexed, i, field):
    if not field_derived(doc, i, field):
        return None
    q = doc["quarterly"]
    end, year = q["end"][i], q["fy"][i]
    annual = doc["annual"]
    year_i = annual["fy"].index(year)
    refs = []
    for p, b, j in [("annual", annual, year_i)] + [
            ("quarterly", q, k) for k, fy in enumerate(q["fy"]) if fy == year and q["fq"][k] in (1, 2, 3)]:
        source_end = at(b.get("secEnd"), j) or b["end"][j]
        target = b["values"][field][j]
        facts = indexed.get((p, source_end), [])
        # All explicit original statements, same date and same EPS basis. If the snapshot has a
        # different comparative or multiple contexts, a coincidental sum cannot establish lineage.
        if (not facts or any(not same(eps_of(g[-1], field), target)
                             for g in facts if eps_of(g[-1], field) is not None)):
            return None
        orig = [g for g in facts if same(eps_of(g[-1], field), target)
                and g[3] == ("10-K" if p == "annual" else "10-Q")
                and (day(g[1])-day(source_end)).days <= 200]
        if len(orig) != 1:
            return None
        refs.append({"start": orig[0][0], "end": source_end, "accn": orig[0][2], "filed": orig[0][1], "value": target})
    if any(eps_of(g[-1], field) is not None for g in indexed.get(("quarterly", at(q.get("secEnd"), i) or end), [])):
        return None
    return dict(method="annual-minus-q1-q2-q3", fy=year, accn=refs[0]["accn"], operands=refs)



def held_reason(valid, field, row, compared, originals):
    if not valid:
        return "no-bulk-evidence"
    if not compared:
        return "no-matching-sec-duration"
    if len({g[0] for g in compared}) != 1:
        return "different-period-starts"
    if len(originals) != 1:
        return "no-unique-timely-original"
    v = originals[0][-1]
    if field in EPS_TAG and same(eps_of(v, field), row[field]):
        if (any(t in v for t in COMMON) and finite(row.get("netIncome"))
                and corroborates(row[field], v.get(SH if field == "epsDiluted" else BSH), common_num(v, field))
                and row[field] * row["netIncome"] < 0):
            return "filed-common-earnings-differ-from-parent"
        return "original-confirms-stored-eps"
    if field == "netIncome" and same(v.get(NET), row[field]):
        return "original-confirms-stored-parent-income"
    if field in MONEY and same(dollar_line(v, field), row[field]):
        return "original-confirms-stored-line"
    return "missing-independent-corroboration-or-competing-filing"


def held_q4_reason(doc, b, i, field, valid, indexed, sec_end):
    if at(b.get("fq"), i) != 4:
        return "not-a-derived-fourth-quarter"
    end = b["end"][i]
    if (field in ((doc.get("secQ4EpsFacts") or {}).get(end) or {})
            or (release_supports(doc,end,field))
            or any(eps_of(g[-1], field) is not None for g in indexed.get(("quarterly", sec_end), []))):
        return "has-direct-quarter-filing"
    if not field_derived(doc, i, field):
        return "no-field-level-derivation-proof"
    return "missing-unanimous-filed-operands" if valid else "no-bulk-evidence"


def review(doc, payload, cik, seen):
    if not eligible(doc):
        return []
    ends = {at(b.get("secEnd"), i) or e for p in ("annual", "quarterly") for b in [doc.get(p) or {}]
            for i, e in enumerate(b.get("end") or [])}
    valid = (isinstance(payload, dict) and str(cik).isdigit() and str(payload.get("cik")).isdigit()
             and int(cik) == int(payload["cik"]))
    indexed = groups(payload, ends, seen) if valid else {}
    archive_scales = {(r.get("period"), r.get("end"), r.get("field"), r.get("new"))
                      for r in (doc.get("quality") or {}).get("revisions") or []
                      if r.get("kind") == "restated" and r.get("originalAccn") and r.get("accn")
                      and scale(r.get("old"), r.get("new"))}
    results = []
    for p in ("annual", "quarterly"):
        b = doc.get(p) or {}
        for i, end in enumerate(b.get("end") or []):
            sec_end = at(b.get("secEnd"), i) or end
            comp = indexed.get((p, sec_end), [])
            orig = [g for g in comp if g[3] in ("10-K", "10-Q") and (day(g[1])-day(sec_end)).days <= 200]
            row = {k: at(col, i) for k, col in (b.get("values") or {}).items()}
            net, eps, sh = (row.get(k) for k in ("netIncome", "epsDiluted", "dilutedShares"))
            candidates = {}
            for field in row:
                if field in MONEY and any(scale(dollar_line(peer[-1], field), row[field]) for peer in comp):
                    candidates[field] = "A"
                if finite(row[field]) and (p, end, field, row[field]) in archive_scales:
                    candidates[field] = "A"  # Other fields without a separate equation remain audit-only.
            for field in ("netIncome", "epsDiluted", "epsBasic"):
                val = row.get(field)
                if not finite(val):
                    continue
                vals = [g[-1].get(NET) if field == "netIncome" else eps_of(g[-1], field) for g in comp]
                if field == "netIncome" and (any(scale(v, val) for v in vals) or finite(sh) and finite(eps) and scale(eps*sh, val)):
                    candidates[field] = "A"
                elif (any(opposite(v, val) for v in vals)
                      or field in EPS_TAG and finite(net) and net*val < 0 and corroborates(-val, sh, net)):
                    candidates[field] = "B"
            for field, category in candidates.items():
                old = row[field]
                unique = [g for g in orig if g[3] == ("10-K" if p == "annual" or at(b.get("fq"), i) == 4 else "10-Q")]
                proof = None
                if field in (*EPS_TAG, *MONEY, "netIncome") and len(unique) == 1 and len({g[0] for g in comp}) == 1:
                    proof = check_filed(row, field, unique[0], comp)
                cause = held_reason(valid, field, row, comp, unique)
                results.append(record(doc, b, p, i, field, old, category, proof, cause, cik, seen))
            basic, eps = (at(b["values"].get(k), i) for k in ("epsBasic", "epsDiluted"))
            if p == "quarterly" and dilution_conflict(eps, basic):
                for field in EPS_TAG:
                    if field in candidates and not same(at(b["values"].get(field), i), row[field]):
                        continue  # already corrected from direct SEC evidence this pass
                    receipt = derived_receipt(doc, indexed, i, field) if valid and at(b.get("fq"), i) == 4 else None
                    evidence = (None, receipt) if receipt else None
                    results.append(record(doc, b, p, i, field, row[field], "C", evidence,
                                          held_q4_reason(doc, b, i, field, valid, indexed, sec_end), cik, seen))
    return results


def record(doc, block, period, i, field, old, category, proof, cause, cik, seen):
    end = block["end"][i]
    if proof is None:
        return dict(category=category, period=period, end=end, field=field, old=old, new=old, reason=cause)
    new, receipt = proof
    item = dict(kind=KIND, period=period, end=end, field=field, old=old, new=new, seen=seen,
                basis=basis(doc, block, i, field), category=category, **receipt)
    if receipt.get("accn"):
        item.update(cik=str(int(cik)), url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{receipt['accn'].replace('-', '')}/")
    history = doc.setdefault("quality", {}).setdefault("revisions", [])
    if not any(all(r.get(k) == item.get(k) for k in ("kind","period","end","field","old","new","accn","basis")) for r in history):
        history.append(item)
    block["values"][field][i] = new
    if new is None:
        quality = at(block.get("epsQuality"), i)
        if isinstance(quality, dict):
            quality.pop(field, None)
    return item


def protect(doc, previous=None):
    if not eligible(doc):
        return
    changed = False
    for source in (previous or {}, doc):
        if source.get("symbol") != doc.get("symbol") or not eligible(source):
            continue
        for item in (source.get("quality") or {}).get("revisions") or ():
            if item.get("kind") != KIND:
                continue
            p, end, field = item["period"], item["end"], item["field"]
            b = doc.get(p) or {}
            if (b.get("end") or []).count(end) != 1:
                continue
            i = b["end"].index(end)
            col = (b.get("values") or {}).get(field)
            if basis(doc, b, i, field) != item.get("basis") or not same(at(col, i), item.get("old")):
                continue
            if field in EPS_TAG and (at(b.get("epsFiling"), i) or (at(b.get("epsClass"), i) or {}).get(field)
                                     or field in ((doc.get("secQ4EpsFacts") or {}).get(end) or {})
                                     or release_supports(doc,end,field)):
                continue
            col[i] = item["new"]
            changed = True
            if item not in doc.setdefault("quality", {}).setdefault("revisions", []):
                doc["quality"]["revisions"].append(item)
    return changed

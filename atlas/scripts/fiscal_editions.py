"""USD revenue and parent earnings only. A date label is a search key, never filing proof."""

from copy import deepcopy
from datetime import timedelta

import build_financials as fin
import fiscal_reconcile as fiscal
import fiscal_rows
from fiscal_reconcile import at, end, day, finite, MARK
from sec_revenue_years import edition

SCOPE = "fiscalEdition"
OWNER = "fiscalYearEnd"
SALES = (fiscal.TOTAL, "SalesRevenueNet", fiscal.EX, fiscal.INC, "SalesRevenueGoodsNet")


def put(b, key, i, value):
    b.setdefault(key, [None] * len(b["end"]))[i] = value


def following(end_date):
    return (day(end_date) + timedelta(days=1)).isoformat()


def domestic(doc):
    return (
        doc.get("market") == "US"
        and doc.get("currency") == "USD"
        and not any(doc.get(k) for k in ("foreignReporter", "currencyHistory", "adrRatio"))
    )


def continuous(ends):
    return (
        ends[0] == ends[4]
        and all(map(day, ends))
        and all(75 <= (day(ends[i]) - day(ends[i - 1])).days <= 105 for i in (2, 3, 4))
    )


def ambiguous(doc, gap):
    a, q = doc["annual"], doc["quarterly"]
    return not continuous(gap.ends) or a["fy"].count(gap.fy) != 1 or q["fy"].count(gap.fy) != 4


def align(doc, index, pending, today):
    """Reuse the importer's owner calculation. Change labels only for a full chain
    witnessed by SEC durations, never by moving a value to a nearby year.
    """
    if not index or not domestic(doc) or not any(ambiguous(doc, g) for g in pending):
        return []
    a, q = doc["annual"], doc["quarterly"]
    annual, _ = fin.read_section(a)
    quarters, _ = fin.read_section(q)
    if [p["end"] for p in annual] != a["end"] or [p["end"] for p in quarters] != q["end"]:
        return []
    fin.assign_fiscal_labels(annual, quarters, prefer_sec=True)
    proposed = {v["end"]: (v["fy"], v["fq"]) for v in quarters}
    changed = []
    # A comparative 10-K can describe another full year overlapping an
    # existing good calendar. Never cannibalize a valid four-quarter group.
    pinned = {
        j: g.ends[0]
        for g in fiscal.comparisons(doc, screen=True)
        if continuous(g.ends) and not fiscal.material(g.values, True)
        for j in g.js
    }
    claimed = set()

    def label(j, fy, fq, owner, proof):
        for field, value in (("fy", fy), ("fq", fq)):
            old = q[field][j]
            if old == value:
                continue
            receipt = fin.revision(fiscal.KIND, "quarterly", q["end"][j], field, old, value, today)
            receipt.update(
                secEnd=end(q, j), reason="fiscal-calendar", owner=owner, accn=proof[0]["accn"], evidence=proof
            )
            ledger = doc.setdefault("quality", {}).setdefault("revisions", [])
            if receipt not in ledger:
                ledger.append(receipt)
            q[field][j] = value
            changed.append(receipt)
        if owner:
            put(q, OWNER, j, owner)

    affected = {g.fy for g in pending if ambiguous(doc, g)}
    # Include the next anchor when its first quarters carry the old FY.
    affected.update(year + 1 for year in list(affected))
    for i, fy in enumerate(a["fy"]):
        finish = end(a, i)
        if fy not in affected or fy < 2012 or at(a, "src", i) != "sec" or fin.fiscal_year(finish) != fy:
            continue
        reports = [
            p
            for p in index["FY", finish]
            if p["form"] == "10-K" and p["fp"] == "FY" and p["tag"] in (*SALES, "NetIncomeLoss")
        ]
        starts = {p["start"] for p in reports}
        if len(starts) != 1:
            continue
        start = starts.pop()
        js = [j for j in range(len(q["end"])) if start <= end(q, j) <= finish]
        if len(js) != 4 or end(q, js[-1]) != finish or claimed.intersection(js):
            continue
        if any(pinned.get(j, finish) != finish or at(q, OWNER, j) not in (None, finish) for j in js):
            continue
        targets = proposed
        if a["fy"].count(fy) > 1:
            # A second annual filing can overlap the old fiscal year. Apply
            # the very same labeler, anchored to the proven start/end pair.
            subset = [deepcopy(quarters[j]) for j in js]
            fin.assign_fiscal_labels([annual[i]], subset, prefer_sec=True)
            targets = {v["end"]: (v["fy"], v["fq"]) for v in subset}
        chain = []
        for fq, j in enumerate(js, 1):
            e = end(q, j)
            if at(q, "src", j) != "sec" or targets.get(q["end"][j]) != (fy, fq):
                break
            filings = [
                p
                for p in index["Q", e]
                if p["start"] == start
                and p["tag"] in (*SALES, "NetIncomeLoss")
                and p["form"] in ("10-Q", "10-K")
            ]
            if a["fy"].count(fy) > 1 and fq < 4:
                filings = [p for p in filings if p["fp"] == f"Q{fq}" and p["form"] == "10-Q"]
            if not filings and fq == 4:
                # Many annuals do not print a fourth-quarter table. The last
                # interval still has two reported boundaries (9M and FY).
                filings = [
                    p
                    for p in index["9M", end(q, js[2])]
                    if p["start"] == reports[0]["start"]
                    and p["fp"] == "Q3"
                    and p["form"] == "10-Q"
                    and p["tag"] in (*SALES, "NetIncomeLoss")
                ]
            if not filings:
                break
            chain.append(filings[0])
            start = following(e)
        if len(chain) != 4:
            continue
        claimed.update(js)
        if a["fy"].count(fy) == 1 and all((q["fy"][j], q["fq"][j]) == (fy, n) for n, j in enumerate(js, 1)):
            continue
        for fq, j in enumerate(js, 1):
            label(j, fy, fq, finish, [reports[0], *chain])
        if i == len(a["end"]) - 1:
            # The first 10-Q after the last full year has no next annual
            # anchor. Require its own precise start and fiscal period.
            for j in range(js[-1] + 1, len(q["end"])):
                year, number = proposed[q["end"][j]]
                if number not in (1, 2, 3) or year != fy + 1 or at(q, "src", j) != "sec":
                    break
                first = following(end(q, j - 1))
                hits = [
                    p
                    for p in index["Q", end(q, j)]
                    if p["start"] == first
                    and p["form"] == "10-Q"
                    and p["fp"] == f"Q{number}"
                    and edition(p) == 0
                    and p["tag"] in (*SALES, "NetIncomeLoss")
                ]
                if not hits or number != j - js[-1]:
                    break
                label(j, year, number, None, [hits[0], reports[0]])
    return changed


def filed(rows, year, start):
    matches = [
        p
        for p in rows
        if p["tag"] == year["tag"]
        and p["accn"] == year["accn"]
        and p["filed"] == year["filed"]
        and p["form"] == year["form"]
        and p["start"] == start
        and p["ns"] == year["ns"]
    ]
    if len({p["val"] for p in matches}) == 1:
        return matches[0]


def complete(index, gap, year):
    """Accept a complete annual table, or Q1..3 from one 10-Q cycle
    tied to that year's six and nine months. Never manufacture a Q4.
    """
    if year["form"] not in ("10-K", "10-K/A") or year["fp"] != "FY" or type(year["fy"]) is not int:
        return
    ends = gap.ends[1:]
    starts = [year["start"], *(following(e) for e in ends[:-1])]
    groups = [index["Q", e] for e in ends]
    parts = [filed(rows, year, s) for rows, s in zip(groups, starts, strict=True)]
    # A contradictory table is not a missing table.
    if any(
        not part
        and any(p["accn"] == year["accn"] and p["tag"] == year["tag"] and p["start"] == start for p in rows)
        for part, rows, start in zip(parts, groups, starts, strict=True)
    ):
        return
    proof = [year]
    if not all(parts):
        cycle = edition(year)
        if cycle is None:
            return
        previous = ""
        for j in range(3):
            candidates = [
                p
                for p in groups[j]
                if p["tag"] == year["tag"]
                and p["ns"] == year["ns"]
                and p["start"] == starts[j]
                and p["fp"] == f"Q{j + 1}"
                and p["fy"] == year["fy"]
                and p["form"] in ("10-Q", "10-Q/A")
                and edition(p) == cycle
            ]
            if len(candidates) != 1 or not previous < candidates[0]["filed"] < year["filed"]:
                return
            p = candidates[0]
            if parts[j] and p["val"] != parts[j]["val"]:
                return
            parts[j] = p
            previous = p["filed"]
            if j:
                total = filed(index["H1" if j == 1 else "9M", ends[j]], p, year["start"])
                if not total or total["val"] != sum(x["val"] for x in parts[: j + 1]):
                    return
                proof.append(total)
        if not parts[3]:
            # An already stored Q4 may be corroborated by two direct totals.
            # It is never changed or filled by subtracting the first three.
            if proof[-1]["val"] + gap.values[4] != year["val"] or any(
                p["tag"] == year["tag"]
                and p["start"] == starts[3]
                and p["fy"] == year["fy"]
                and p["val"] != gap.values[4]
                for p in groups[3]
            ):
                return
    values = (year["val"], *(p["val"] if p else gap.values[4] for p in parts))
    if sum(values[1:]) == values[0] and (gap.field != "revenue" or min(values) >= 0):
        return values, [year, *parts], proof[1:]


def conflict(doc, gap, values, primary, index):
    for pos, i in enumerate([gap.i, *gap.js]):
        kind = "quarterly" if pos else "annual"
        b = doc[kind]
        name = gap.field
        if (at(b, "fieldSrc", i) or {}).get(name, at(b, "src", i)) != "sec":
            return "non-SEC"
        mark = at(b, MARK, i) or {}
        if name == "revenue" and (
            mark.get("revenueScope") or mark.get(name) == "scope-unverified" or at(b, "revenueComparison", i)
        ):
            return "scope"
        old, new = gap.values[pos], values[pos]
        if old == new:
            continue
        if name == "netIncome":
            concepts = (doc.get("secConcepts") or {}).get(name)
            rows = index["Q" if pos else "FY", gap.ends[pos]]
            fact = primary[pos]
            if (concepts and "NetIncomeLoss" not in concepts) or fiscal.unique(
                rows, "ProfitLoss", fact["accn"], fact["start"]
            ) == old:
                return "parent-vs-consolidated"
        basis = at(b, "secFilingBasis", i) or {}
        if basis.get("accn") and basis["accn"] != primary[pos]["accn"]:
            return "filed-basis"
        if any(
            r.get("kind") in fin.PROVEN_KINDS
            and r.get("field") == name
            and r.get("period") == kind
            and r.get("end") == b["end"][i]
            and (r.get("new") == old or r.get("old") == new)
            for r in doc.get("quality", {}).get("revisions", ())
        ):
            return "prior-proof"
        if name == "revenue":
            cost, gross = (at(b["values"], f, i) for f in ("costOfRevenue", "grossProfit"))
            if finite(gross) and (
                gross > new or (finite(cost) and abs(gross + cost - new) > max(1, 0.002 * new))
            ):
                return "gross-identity"
    return None


def choose(doc, gap, index):
    """Return only a unique, consistent edition of the *same* concept."""
    reason, _, evidence, _ = fiscal.decide(doc, gap, index)
    if ambiguous(doc, gap):
        return "D-calendar", None, evidence
    if (
        not index
        or not domestic(doc)
        or reason
        in (
            "duplicate-period-review",
            "adjacent-year-review",
            "bank-definition",
            "parent-vs-consolidated",
            "non-SEC-source",
            "bank-non-SEC",
        )
    ):
        return reason, None, evidence
    years = index["FY", gap.ends[0]]
    if fiscal_rows.possible_successor(years):
        return "possible-successor", None, evidence
    if gap.field == "revenue" and any(
        p["tag"] in ("NoninterestIncome", fiscal.TAX, "RevenuesNetOfInterestExpense") for p in years
    ):
        return "scope", None, evidence
    alternatives = []
    for tag in SALES if gap.field == "revenue" else ("NetIncomeLoss",):
        first = fiscal.original(years, tag)
        if not first or first["form"] != "10-K" or first["ns"] != "us-gaap":
            continue
        reports = [
            p for p in years if p["tag"] == tag and p["ns"] == "us-gaap" and p["start"] == first["start"]
        ]
        if gap.values[0] not in {p["val"] for p in reports}:
            continue
        latest = reports[-1]
        if latest["val"] != gap.values[0] and first["val"] != gap.values[0]:
            continue
        for year in [first] if first is latest else [latest, first]:
            if not filed(years, year, year["start"]):
                continue
            match = complete(index, gap, year)
            if not match:
                continue
            if tag == "SalesRevenueGoodsNet" and (
                year["val"] != gap.values[0] or not all(p and p["accn"] == year["accn"] for p in match[1])
            ):
                continue
            values, primary, checks = match
            mode = (
                "original" if year["val"] == first["val"] and year["accn"] == first["accn"] else "comparative"
            )
            if (
                year["val"] == first["val"]
                and year["accn"] != first["accn"]
                and not any(p["val"] != first["val"] for p in reports)
            ):
                mode = "repeated"
            alternatives.append((values, primary, checks, mode, latest))
            break
    if not alternatives:
        return reason, None, evidence
    if len({x[0] for x in alternatives}) != 1:
        return "ambiguous-concepts", None, evidence
    values, primary, checks, mode, latest = alternatives[0]
    if block := conflict(doc, gap, values, primary, index):
        return block, None, evidence
    for pos, j in enumerate((gap.i, *gap.js)):
        if values[pos] == gap.values[pos]:
            continue
        rows = index["Q" if pos else "FY", gap.ends[pos]]
        block = doc["quarterly" if pos else "annual"]
        block_reason, peers = fiscal_rows.verify(doc, block, j, gap.field, primary[pos], rows)
        evidence.extend(p for p in peers if p not in evidence)
        if block_reason:
            return block_reason, None, evidence
        checks.extend(peers)
    return mode, (values, primary, checks, latest), evidence


def classify(gap, index):
    annual, *quarters = gap.values
    for tag in fiscal.TAGS[gap.field]:
        years = index["FY", gap.ends[0]]
        first = fiscal.original(years, tag)
        if not first:
            continue
        if first["val"] == sum(quarters) and any(
            p["tag"] == tag
            and p["val"] == annual
            and p["start"] == first["start"]
            and p["filed"] > first["filed"]
            for p in years
        ):
            return "A"
    for tag in fiscal.TAGS[gap.field]:
        for e, amount in zip(gap.ends[1:], quarters, strict=True):
            group = index["Q", e]
            first = fiscal.original(group, tag)
            versions = {p["val"] for p in group if first and p["tag"] == tag and p["start"] == first["start"]}
            if len(versions) > 1 and amount in versions:
                return "B"
    return "unresolved"


def citation(p):
    if p:
        return dict(value=p["val"], accn=p["accn"], filed=p["filed"], start=p["start"], end=p["end"])


def annual_reports(years, tags, amount):
    """Prefer a tag that reports the stored FY. A comparative alone is not an original."""
    options = []
    for tag in tags:
        first = fiscal.original(years, tag)
        if first and (first["form"] != "10-K" or first["ns"] != "us-gaap"):
            continue
        reports = [
            p
            for p in years
            if p["tag"] == tag
            and p["ns"] == "us-gaap"
            and p["form"] in ("10-K", "10-K/A")
            and filed(years, p, p["start"])
            and (
                p["start"] == first["start"] and p["filed"] >= first["filed"]
                if first
                else (day(p["filed"]) - day(p["end"])).days > 200
            )
        ]
        if not reports or len({p["start"] for p in reports}) != 1:
            continue
        stored = next((p for p in reversed(reports) if p["val"] == amount), None)
        if first or stored:
            options.append((first, stored, reports))
    return max(options, key=lambda x: (bool(x[1]), bool(x[0])), default=(None, None, []))


def describe(index, gap, reason, choice):
    """Attribute the stored amounts, never infer a version from the sum alone."""
    amounts = choice[0] if choice else gap.values
    info = dict(edition=reason if choice else "held", reason=reason, yearEnd=gap.ends[0], proven=False)
    tags = (choice[1][0]["tag"],) if choice else fiscal.TAGS[gap.field]
    first, stored, reports = annual_reports(index["FY", gap.ends[0]], tags, amounts[0])
    if not reports or not all(map(day, gap.ends)):
        return info
    latest = reports[-1]
    tag = latest["tag"]
    if choice:
        stored = choice[1][0]
    info.update(
        concept=tag,
        original=citation(first),
        comparative=citation(latest) if first != latest else None,
        annual=stored["accn"] if stored else None,
        latest=latest["accn"],
        different=amounts[0] != latest["val"],
        quarters=[],
    )
    # A complete direct table or a certified 10-Q cycle ties the four
    # quarters to an annual vintage. Sparse repeats by themselves do not.
    chains = []
    if continuous(gap.ends):
        for year in reports:
            match = complete(index, gap, year)
            if match:
                chains.append((year, *match))
    for pos, finish in enumerate(gap.ends[1:], 1):
        start = latest["start"] if pos == 1 else following(gap.ends[pos - 1])
        rows = index["Q", finish]
        direct = [
            p
            for p in rows
            if p["tag"] == tag
            and p["ns"] == latest["ns"]
            and p["start"] == start
            and p["form"] in ("10-Q", "10-Q/A", "10-K", "10-K/A")
            and filed(rows, p, start)
        ]
        initial = next(
            (
                p
                for p in direct
                if (first and p["accn"] == first["accn"])
                or (p["form"] == "10-Q" and edition(p) == 0 and p["fp"] == f"Q{pos}")
            ),
            None,
        )
        later = next(
            (
                p
                for p in reversed(direct)
                if (p["filed"] > first["filed"] if first else p["accn"] == latest["accn"])
            ),
            None,
        )
        q = dict(end=finish, value=amounts[pos], original=citation(initial), comparative=citation(later))
        labels = set()
        if initial and initial["val"] == amounts[pos]:
            labels.add("original")
        # A later 10-Q can repeat the original quarter before an annual
        # recast. Only tie it to the new year with a table or a full cycle.
        if later and later["val"] == amounts[pos] and later["accn"] == latest["accn"]:
            labels.add("comparative")
        for year, values, primary, checks in chains:
            if values[pos] == amounts[pos]:
                labels.add("original" if first and year["val"] == first["val"] else "comparative")
                if primary[pos] and primary[pos] not in (initial, later):
                    q.setdefault("support", []).append(citation(primary[pos]))
                if not primary[pos]:
                    q.setdefault("boundaries", []).append(
                        dict(annual=citation(year), nineMonths=citation(checks[-1]))
                    )
        q["edition"] = "both" if len(labels) == 2 else next(iter(labels), "unknown")
        info["quarters"].append(q)
    if (
        first
        and stored
        and not choice
        and reason
        not in (
            "D-calendar",
            "possible-successor",
            "adjacent-year-review",
            "duplicate-period-review",
            "ambiguous-concepts",
            "parent-vs-consolidated",
            "scope",
            "non-SEC-source",
            "non-SEC",
        )
    ):
        for year, values, _, _ in chains:
            if values[0] != amounts[0] and values[1:] == amounts[1:]:
                info.update(proven=True, quarterAnnual=citation(year))
                break
    return info


def publish(doc, gap, reason, choice, evidence, today, index):
    if not domestic(doc) or not evidence:
        return
    info = describe(index, gap, reason, choice)
    name = gap.field
    for pos, j in enumerate([gap.i, *gap.js]):
        kind = "quarterly" if pos else "annual"
        b = doc[kind]
        mark = at(b, MARK, j) or {}
        if not choice:
            if not pos and info.get("concept"):
                put(b, SCOPE, j, {**(at(b, SCOPE, j) or {}), name: info})
            if reason == "D-calendar" and pos and at(b, OWNER, j) != gap.ends[0]:
                continue
            if (
                not info["proven"]
                and name not in mark
                and reason
                in (
                    "D-calendar",
                    "scope",
                    "bank-definition",
                    "parent-vs-consolidated",
                    "possible-successor",
                )
            ):
                put(b, MARK, j, {**mark, name: reason})
            continue
        values, primary, checks, latest = choice
        put(b, SCOPE, j, {**(at(b, SCOPE, j) or {}), name: info})
        if mark.get(name):
            mark.pop(name)
        if gap.values[pos] == values[pos]:
            continue
        p = primary[pos]
        r = fin.revision(fiscal.KIND, kind, b["end"][j], name, gap.values[pos], values[pos], today)
        r.update(
            secEnd=gap.ends[pos],
            reason=reason,
            accn=p["accn"],
            filed=p["filed"],
            concept=p["tag"],
            edition=info,
            row=fiscal_rows.snapshot(b, j, name),
            evidence=[item for item in [*primary, *checks, latest] if item],
        )
        doc.setdefault("quality", {}).setdefault("revisions", []).append(r)
        b["values"][name][j] = values[pos]


def review(document, payload, today, *, reserved=()):
    pending = [g for g in fiscal.gaps(document, screen=True) if (g.i, g.field) not in reserved]
    if not pending:
        return document, []
    index = fiscal.index_facts(payload, document["currency"], today, editions=True)
    doc = deepcopy(document)
    audit = []
    changed = align(doc, index, pending, today)
    current = {(g.i, g.field): g for g in fiscal.gaps(doc, screen=True) if (g.i, g.field) not in reserved}
    keys = {(g.i, g.field): g for g in pending}
    # Neither proposal may use another proposed change as a witness.
    decisions = {k: choose(doc, g, index) for k, g in current.items() if not ambiguous(doc, g)}
    writes = {}
    for k, (_, proposal, _) in decisions.items():
        if proposal:
            for pos, fact in enumerate(proposal[1]):
                if proposal[0][pos] != current[k].values[pos]:
                    writes.setdefault((bool(pos), fact["end"]), []).append(k)
    for colliding in writes.values():
        if len(colliding) > 1:
            for k in colliding:
                decisions[k] = "multiple-cell-row", None, decisions[k][2]
    for key in sorted(set(keys) | set(current)):
        gap = keys.get(key) or current[key]
        active = current.get(key)
        year = doc["annual"]
        quarters = doc["quarterly"]
        owner = end(year, gap.i)
        assigned = [j for j in range(len(quarters["end"])) if at(quarters, OWNER, j) == owner]
        selected = active.js if active else assigned
        new_ends = [owner, *(end(quarters, j) for j in selected)]
        observed = (
            at(year["values"], gap.field, gap.i),
            *(at(quarters["values"], gap.field, j) for j in selected),
        )
        if not active or ambiguous(doc, active):
            _, _, evidence, _ = fiscal.decide(document, gap, index)
            reason = "D-calendar" if active else ("D-relabelled" if len(assigned) == 4 else "D-incomplete")
            if not active and reason == "D-incomplete" and evidence and domestic(doc):
                mark = at(year, MARK, gap.i) or {}
                if gap.field not in mark:
                    put(year, MARK, gap.i, {**mark, gap.field: reason})
            category = "D"
            choice = None
            if active:
                publish(doc, active, reason, None, evidence, today, index)
        else:
            reason, choice, evidence = decisions[key]
            category = classify(active, index)
            if choice:
                evidence += [p for p in choice[2] if p not in evidence]
            if active.js != gap.js:
                category = "D"
            if choice and category == "unresolved":
                category = "C" if choice[0][0] == gap.values[0] else "B"
            publish(doc, active, reason, choice, evidence, today, index)
        if category == "D":
            for receipt in changed:
                if receipt.get("owner") == owner:
                    evidence.extend(p for p in receipt["evidence"] if p not in evidence)
            for e in new_ends[1:]:
                for p in index["Q", e]:
                    if p["tag"] in fiscal.TAGS[gap.field] and p not in evidence:
                        evidence.append(p)
        for p in index["FY", gap.ends[0]]:
            if p["ns"] == "ifrs-full" and p not in evidence:
                evidence.append(p)
        audit.append(
            dict(
                symbol=doc["symbol"],
                fy=gap.fy,
                field=gap.field,
                ends=gap.ends,
                old=gap.values,
                new=choice[0] if choice else observed,
                newEnds=new_ends,
                category=category,
                reason=reason,
                initial=key in keys,
                evidence=evidence,
                primary=choice[1] if choice else [],
                labels=changed if category == "D" else [],
            )
        )
    return doc, audit

"""All joins use SEC accession, accounting basis, fiscal date and comparable field.
Indexes discover exhibits, never financial facts. Separate pure projection for replay.
"""

import re
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date

import build_financials as fin
import filed_interim_tables as tables
import foreign_half_years as halves
import foreign_release_quarters as dates
import foreign_statements as foreign
import sec_ifrs

INCOME = {"revenue", "operatingIncome", "pretaxIncome", "netIncome"}


def standard(body):
    # Reconciliation to IFRS/US GAAP is not a statement of the basis of preparation.
    text = re.sub(r"\bU\.S\.", "US", dates.cell_text(body), flags=re.I)
    iasb = re.search(
        r"(?:IFRS(?: accounting)? standards|international financial reporting standards|international accounting standard 34)[^.]{0,75}as issued by (?:the )?(?:international accounting standards board|IASB)",
        text,
        re.I,
    )
    found = set()
    for match in re.finditer(
        r"(?i)\b(?:prepared|presented|compiled)\s+(?:in (?:accordance|conformity|compliance) with|under)\s+(?:the recognition and measurement (?:requirements|principles) of\s+)?([^.;]{1,160})",
        text,
    ):
        val = match[1].lower()
        if re.match(
            r"(?:international accounting standard\s*34|ias\s*34|ifrs\b|international financial reporting standards)",
            val,
        ):
            found.add("IFRS")
        elif iasb and re.search(
            r"\buk[- ]adopted (?:ias\s*34|international accounting standards?(?: 34)?)\b",
            val,
        ):
            found.add("IFRS")
        elif re.match(
            r"(?:u\.?s\.? gaap|generally accepted accounting principles in the united states)",
            val,
        ):
            found.add("US GAAP")
        elif re.search(r"gaap|accounting standard|financial reporting standard", val):
            found.add("other")
    return next(iter(found)) if len(found) == 1 else None


def packet(body, accession, file, filed, doc):
    basis = foreign.basis_of(doc)
    expected = (
        "IFRS"
        if basis is sec_ifrs.IFRS_BASIS
        else "US GAAP"
        if basis is sec_ifrs.US_GAAP_FOREIGN_BASIS
        else None
    )
    if not expected or standard(body) != expected:
        return []
    return [
        dict(c, standard=expected)
        for c in tables.read(
            body,
            accession,
            file,
            filed,
            doc["currency"],
            issuer_symbol=doc.get("symbol"),
        )
    ]


def fiscal_key(end, kind, annual):
    """Find fiscal boundaries from SEC's dated 20-F/40-F, allowing 52/53-week years."""
    d = date.fromisoformat(end)
    matches = set()
    for year in annual:
        anchor = fin.parse_day(year)
        if not anchor or abs((anchor - d).days) > 460:
            continue
        for before in (0, 6) if kind == "halfYear" else (0, 3, 6, 9):
            for cycle in (
                0,
                12,
            ):  # a published fiscal anchor can also establish the next cycle
                expected = dates.quarter_end(anchor, before - cycle)
                if abs((d - expected).days) <= 7:
                    fy = dates.quarter_end(anchor, -cycle).year
                    slot = 2 - before // 6 if kind == "halfYear" else 4 - before // 3
                    matches.add((fy, slot))
    return matches.pop() if len(matches) == 1 else None


def project(doc, cells, annual, asof):
    """Fill only blanks. Balance sheet uses an accepted flow end in the SAME filing.
    Split/ADR handling for quarterly is owned elsewhere; unverified ordinary/ADS EPS
    stays in the row's evidence, not in canonical quarterly valuation EPS.
    """
    reject = Counter()
    if not cells:
        return None, {"no-verified-statutory-table": 1}
    by = defaultdict(list)
    accessions = defaultdict(list)
    for c in cells:
        if c["filed"] <= asof and c["currency"] == doc.get("currency"):
            ident = (c["kind"], c["end"], c["field"], c["standard"], c.get("epsBasis"))
            by[ident].append(c)
            accessions[c["accession"]].append((ident, c))
    proven = {}

    def amounts(group):
        return {
            (c["value"], c["currency"], c["standard"], c.get("epsBasis")) for c in group
        }

    for ident, group in by.items():
        kind, end, name, _, _ = ident
        timely = [c for c in group if 0 <= fin.days_between(end, c["filed"]) <= 120]
        if not timely or len(amounts(group)) != 1:
            reject["comparative-differs-or-no-original"] += 1
            continue
        own = min(timely, key=lambda c: (c["filed"], c["accession"], c["file"]))
        matches = [
            c
            for c in group
            if c["accession"] != own["accession"]
            and 150 <= fin.days_between(end, c["filed"]) <= 550
        ]
        # A new publication does not yet have NEXT year's comparison. Its own
        # prior-year column must reproduce last year's original for this exact line.
        if not matches:
            for oldkey, comp in accessions[own["accession"]]:
                if (oldkey[0], oldkey[2:]) != (
                    ident[0],
                    ident[2:],
                ) or not 345 <= fin.days_between(comp["end"], end) <= 385:
                    continue
                prior = by[oldkey]
                original = [
                    p
                    for p in prior
                    if p["accession"] != own["accession"]
                    and 0 <= fin.days_between(p["end"], p["filed"]) <= 120
                ]
                if original and len(amounts(prior)) == 1:
                    matches.extend(original)
        if not matches:
            reject["no-independent-comparison"] += 1
            continue
        comparison = min(matches, key=lambda c: (c["filed"], c["accession"], c["file"]))
        proven[ident] = {
            **own,
            "comparison": {
                k: comparison[k]
                for k in ("accession", "file", "end", "value", "title", "label")
            },
        }
    out = deepcopy(doc)
    changed = False
    qualified = {}
    stored_quarter_ends = halves.conflicting_quarter_dates(doc)
    for kind in ("quarterly", "halfYear"):
        old = doc.get(kind) or {}
        if kind == "halfYear" and doc.get("semiannual"):
            reject["legacy-section-awaiting-migration"] += 1
            continue
        saved, extras = fin.read_section(deepcopy(old))
        for r in saved:
            i = old["end"].index(r["end"])
            r["fy"] = old["fy"][i]
            if kind == "quarterly":
                r["fq"] = old["fq"][i]
        rowmap = {r["end"]: r for r in saved}
        changed_section = False
        for end in sorted({key[1] for key in proven if key[0] == kind}):
            by_field = defaultdict(list)
            for key, c in proven.items():
                if key[0] == kind and key[1] == end:
                    by_field[c["field"]].append(c)
            f = fiscal_key(end, kind, annual)
            if not f:
                reject["no-unambiguous-filed-fiscal-year"] += 1
                continue
            fy, slot = f
            cadence = (doc.get("reportingCadenceByYear") or {}).get(str(fy))
            if kind == "halfYear" and (
                cadence == "quarterly"
                or any(
                    (period := fiscal_key(d.isoformat(), "quarterly", annual))
                    and period[0] == fy
                    for d in stored_quarter_ends
                )
                or any(
                    key[0] == "quarterly"
                    and key[2] in INCOME
                    and fiscal_key(key[1], "quarterly", annual)
                    and fiscal_key(key[1], "quarterly", annual)[0] == fy
                    for key in by
                )
            ):
                reject["quarter-or-ytd-not-half-only"] += 1
                continue
            if kind == "quarterly" and cadence == "half-year":
                reject["existing-cadence-disagrees"] += 1
                continue
            if not by_field.keys() & (INCOME - {"revenue"}):
                reject["no-consolidated-interim-profit"] += 1
                continue
            income_sources = {
                c["accession"] for key in INCOME for c in by_field.get(key, ())
            }
            for key, c in proven.items():
                if (
                    key[0] == "instant"
                    and key[1] == end
                    and c["accession"] in income_sources
                ):
                    by_field[c["field"]].append(c)
            if kind == "halfYear" and slot == 1 and by_field.get("revenue"):
                a = doc.get("annual") or {}
                annual_amounts = [
                    v
                    for y, v in zip(
                        a.get("fy", ()),
                        a.get("values", {}).get("revenue", ()),
                        strict=False,
                    )
                    if y == fy and v is not None
                ]
                if annual_amounts and min(annual_amounts) < max(
                    c["value"] for c in by_field["revenue"]
                ):
                    reject["negative-implied-second-half-revenue"] += 1
                    continue
            if any(e != end and abs(fin.days_between(e, end)) <= 7 for e in rowmap):
                reject["existing-nearby-end-not-proved-identical"] += 1
                continue
            r = rowmap.get(end) or fin.period(end, {}, "sec")
            if (
                kind == "halfYear"
                and (r.get("extra") or {}).get("half", slot) != slot
                or "fy" in r
                and r["fy"] != fy
            ):
                reject["stored-period-label-conflict"] += 1
                continue
            if any(
                name in r["values"]
                and any(c["value"] != r["values"][name] for c in group)
                for name, group in by_field.items()
                if not name.startswith("eps")
            ):
                reject["stored-statement-conflict"] += 1
                continue
            changed_row = False
            for name, group in by_field.items():
                if len(group) != 1:
                    reject["ambiguous-class-or-unit"] += 1
                    continue
                c = group[0]
                if name in r["values"] or fin.refuted(doc, kind, end, name, c["value"]):
                    continue
                if kind == "quarterly" and name.startswith("eps"):
                    # Per ADS and ordinary values must not enter a split-adjusted TTM series without proof.
                    key = "reportedPerShare"
                    target = r["extra"].setdefault(key, {})
                    if target.get(name) == c:
                        continue
                    if name in target:
                        reject["prior-raw-eps-differs"] += 1
                        continue
                    target[name] = c
                else:
                    r["values"][name] = c["value"]
                    r["extra"].setdefault("filedInterim", {})[name] = c
                    if r["src"] != "sec":
                        r["extra"].setdefault("fieldSrc", {})[name] = "sec"
                changed_row = True
                changed_section = True
            if r["values"] and changed_row:
                r["fy"] = fy
                if kind == "quarterly":
                    r["fq"] = slot
                else:
                    r["extra"]["half"] = slot
                rowmap[end] = r
                qualified[str(fy)] = "quarterly" if kind == "quarterly" else "half-year"
        if changed_section:
            out[kind] = fin.write_section(
                [rowmap[e] for e in sorted(rowmap)], extras, kind == "quarterly"
            )
            changed = True
    if changed:
        out["reportingCadenceByYear"] = dict(
            sorted({**(out.get("reportingCadenceByYear") or {}), **qualified}.items())
        )
        latest = max(out["reportingCadenceByYear"])
        if not halves.has_newer_fiscal_year(out, latest):
            out["reportingCadence"] = out["reportingCadenceByYear"][latest]
    return out if changed else None, dict(reject)

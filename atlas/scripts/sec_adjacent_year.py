"""Identify a misplaced comparative, not merely two equal amounts in the published file.

Only the local companyfacts member is evidence. Amounts are never rounded into a match.
The year and quarter on a comparative fact describe its FILING, not its period.
"""

from collections import defaultdict
from copy import deepcopy
from math import isclose

import sec_adjacent_split as splits

from duplicate_filed_periods import (
    ACC,
    EPS,
    PER_SHARE,
    TAGS,
    access,
    cell,
    day,
    exact_end,
    number,
    span,
    subsections,
)

KIND = "filed-adjacent-year"
FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}
EXCLUDE = (
    "segment",
    "dimensions",
    "axis",
    "dimh",
    "coreg",
    "parentSource",
    "filedForm",
)


def eligible(doc):
    return (
        doc.get("market") == "US"
        and doc.get("currency") == "USD"
        and not doc.get("foreignReporter")
        and not doc.get("adrRatio")
        and not doc.get("currencyHistory")
    )


def source(section, field, i):
    return (cell(section, "fieldSrc", i) or {}).get(field, cell(section, "src", i))


def unit(field):
    return "USD/shares" if field in EPS else "shares" if field == "dilutedShares" else "USD"


def fields(doc):
    tags = dict(TAGS)
    # Do not switch from consolidated to parent/common income.
    net = (doc.get("secConcepts") or {}).get("netIncome")
    if net:
        tags["netIncome"] = tuple(t for t in net if t in ("NetIncomeLoss", "ProfitLoss"))
    return tags


class Index:
    def __init__(self, doc, payload, today):
        self.gaap = (payload.get("facts") or {}).get("us-gaap") or {}
        self.lines = defaultdict(list)
        self.last = {}
        self.tagmap = fields(doc)
        self.nonadditive_tags = {t for f in PER_SHARE for t in self.tagmap.get(f, ())}
        self.endings = defaultdict(set)
        self.by_filing = defaultdict(list)
        used = {(tag, unit(field)) for field, tags in self.tagmap.items() for tag in tags}
        for tag, units in sorted(used | {("Assets", "USD"), ("LiabilitiesAndStockholdersEquity", "USD")}):
            for p in ((self.gaap.get(tag) or {}).get("units") or {}).get(units, ()):
                if not isinstance(p, dict):
                    continue
                acc, finish, filed = (p.get(k) for k in ("accn", "end", "filed"))
                if (
                    not isinstance(acc, str)
                    or not ACC.fullmatch(acc)
                    or not day(finish)
                    or not day(filed)
                    or not finish <= filed <= today
                    or p.get("form") not in FORMS
                    or not number(p.get("val"))
                    or any(p.get(k) for k in EXCLUDE)
                ):
                    continue
                if (tag, units) in used:
                    if not day(p.get("start")) or p["start"] >= finish:
                        continue
                    self.lines[tag, finish].append(p)
                    self.by_filing[tag, acc].append(p)
                    if span(p["start"], finish, 1):
                        self.endings[tag].add(finish)
                elif p.get("start"):
                    continue
                self.last[acc] = max(self.last.get(acc, ""), finish)

    def own(self, tag, finish, fq, length=1):
        records = [
            p
            for p in self.lines.get((tag, finish), ())
            if self.last[p["accn"]] == finish
            and (day(p["filed"]) - day(finish)).days <= 200
            and p.get("fp") == ("FY" if fq == 4 else f"Q{fq}")
            and p["form"].removesuffix("/A") == ("10-K" if fq == 4 else "10-Q")
            and type(p.get("fy")) is int
            and span(p["start"], finish, length)
        ]
        if len(
            {(p["accn"], p["val"], p["start"], p["filed"], p["fy"]) for p in records}
        ) == 1 and not records[0]["form"].endswith("/A"):
            return records[0]
        return None

    def coherent_restatement(self, tag, point):
        # A complete revised four-quarter schedule that independently adds to the reported
        # annual for the target year is not overruled by a numerical match to another year.
        rows = self.by_filing[tag, point["accn"]]
        for year in rows:
            if (
                not span(year["start"], year["end"], 4)
                or not year["start"] <= point["start"] < point["end"] <= year["end"]
            ):
                continue
            quarters = sorted(
                {
                    (r["start"], r["end"], r["val"])
                    for r in rows
                    if year["start"] <= r["start"] < r["end"] <= year["end"] and span(r["start"], r["end"], 1)
                }
            )
            if (
                len(quarters) == 4
                and quarters[0][0] == year["start"]
                and quarters[-1][1] == year["end"]
                and all(
                    (day(right[0]) - day(left[1])).days == 1
                    for left, right in zip(quarters, quarters[1:], strict=False)
                )
                and (tag in self.nonadditive_tags or sum(v for _, _, v in quarters) == year["val"])
            ):
                return True
        return False

    def raw_proof(self, tag, finish, fq, old):
        original = self.own(tag, finish, fq)
        if not original or old == original["val"]:
            return None, None
        same = [
            p
            for p in self.lines[tag, finish]
            if p["start"] == original["start"]
            and p["filed"] > original["filed"]
            and p["val"] != original["val"]
        ]
        displaced = [p for p in same if p["val"] == old and p["form"] == "10-K"]
        if not displaced:
            return None, None
        peers = []
        for end in self.endings[tag]:
            if not 350 <= abs((day(end) - day(finish)).days) <= 380:
                continue
            peer = self.own(tag, end, fq)
            if (
                peer
                and peer["val"] == old
                and abs(peer["fy"] - original["fy"]) == 1
                and 350 <= abs((day(peer["start"]) - day(original["start"])).days) <= 380
            ):
                peers.append(peer)
        if not peers:
            return None, None
        if len(peers) != 1 or any(p["form"] != "10-K" or p["val"] != old for p in same):
            return None, "other-filing-or-ambiguous-neighbour"
        if any(self.coherent_restatement(tag, p) for p in displaced):
            return None, "coherent-four-quarter-comparative"
        return (
            original,
            peers[0],
            {
                **max(displaced, key=lambda p: (p["filed"], p["accn"])),
                "comparatives": sorted({p["accn"] for p in displaced}),
            },
        ), None

    def veto_original_values(self, candidates):
        # Check (c) in the entire original accession, not just the chosen quarter or
        # the preferred concept. For example, another EPS line may really have 0.50.
        # companyfacts only includes structured values; never claim to have read the HTML.
        wanted = defaultdict(set)
        for r in candidates:
            wanted[r["accn"], unit(r["field"])].add(r.get("rawOld", r["old"]))
        present = set()
        if wanted:
            for concept in self.gaap.values():
                for u, rows in (concept.get("units") or {}).items():
                    if u not in ("USD", "shares", "USD/shares"):
                        continue
                    for p in rows:
                        if (
                            isinstance(p, dict)
                            and number(p.get("val"))
                            and p["val"] in wanted.get((p.get("accn"), u), ())
                        ):
                            present.add((p["accn"], u, p["val"]))
        return present


def receipt(doc, cik, field, i, tag, proof, today):
    q = doc["quarterly"]
    original, peer, bad = proof
    return dict(
        kind=KIND,
        period="quarterly",
        end=q["end"][i],
        secEnd=original["end"],
        field=field,
        old=bad["val"],
        new=original["val"],
        seen=today,
        concept=tag,
        currency="USD",
        cik=int(cik),
        start=original["start"],
        accn=original["accn"],
        filed=original["filed"],
        source=access(cik, original["accn"]),
        neighbourEnd=peer["end"],
        neighbourAccn=peer["accn"],
        comparativeAccn=bad["accn"],
        comparativeAccessions=bad["comparatives"],
        accessions=[original["accn"], peer["accn"], *bad["comparatives"]],
        comparativeFiled=bad["filed"],
        reason="adjacent-original-in-later-10-K",
    )


def supported_basis(doc, field, end, shared):
    if field not in PER_SHARE:
        return True
    # companyfacts' per-share facts are not class-qualified. Do not cross share classes
    # or translate split presentations without a separately verified per-share basis.
    return not shared and splits.saved_events(doc, end) == []


def proposal(doc, idx, cik, today, shared):
    q = doc.get("quarterly") or {}
    out, held = [], []
    for i in range(len(q.get("end", ()))):
        fq, finish = cell(q, "fq", i), exact_end(q, i)
        if fq not in (1, 2, 3, 4) or not day(finish):
            continue
        for field, tags in idx.tagmap.items():
            old = cell(q.get("values", {}), field, i)
            if not number(old):
                continue
            proven = []
            veto = None
            split_proofs = None
            if field in PER_SHARE and not shared and not supported_basis(doc, field, finish, False):
                split_proofs = splits.certified(doc, idx, finish, today)
            raw_old = splits.translated(old, field, split_proofs, raw=True) if split_proofs else old
            # Unverified events may explain why we are holding a candidate; never write using them.
            hinted = splits.saved_events(doc, finish) if field in PER_SHARE and not split_proofs else None
            for tag in tags:
                proof, reason = idx.raw_proof(tag, finish, fq, raw_old)
                if not proof and not reason and hinted:
                    hypothetical = splits.translated(old, field, [{"ratio": v} for _, v in hinted], raw=True)
                    if idx.raw_proof(tag, finish, fq, hypothetical)[0]:
                        reason = "share-class-or-split-basis"
                if reason:
                    veto = reason
                if proof:
                    r = receipt(doc, cik, field, i, tag, proof, today)
                    if split_proofs:
                        # If editions straddle the effective date they may already be restated.
                        if max(p["filed"] for p in proof) >= split_proofs[0]["end"] or not splits.companion(
                            doc, idx, field, i, proof[1], split_proofs
                        ):
                            veto = "unproved-split-presentation"
                        else:
                            r.update(
                                rawOld=r["old"],
                                rawNew=r["new"],
                                old=old,
                                new=splits.translated(r["new"], field, split_proofs),
                                splitEvidence=split_proofs,
                            )
                    proven.append(r)
            if not proven and not veto:
                continue
            decision = dict(period="quarterly", end=q["end"][i], field=field, old=old)
            if source(q, field, i) != "sec":
                veto = "source-not-SEC"
            elif not split_proofs and not supported_basis(doc, field, finish, shared):
                veto = "share-class-or-split-basis"
            elif len({(r["accn"], r["new"]) for r in proven}) != 1:
                veto = veto or "conflicting-concepts"
            elif any(
                orig and orig["val"] != proven[0].get("rawNew", proven[0]["new"])
                for t in tags
                if (orig := idx.own(t, finish, fq))
            ):
                veto = "ambiguous-filing-scope"
            if not veto and proven:
                from filed_review_arbitration import independently_filed

                basis = (cell(q, "lineTotals", i) or {}).get(field)
                if basis and basis != proven[0]["concept"]:
                    veto = "different-filed-concept"
                elif independently_filed(q, i, field, finish, proven[0]):
                    veto = "newer-independent-field-filing"
                elif cell(q, "fy", i) != idx.own(proven[0]["concept"], finish, fq)["fy"]:
                    veto = "fiscal-year-label-mismatch"
            if veto:
                held.append(dict(proven[0] if proven else decision, reason=veto))
            else:
                out.append(proven[0])
    present = idx.veto_original_values(out)
    accepted = []
    for r in out:
        if (r["accn"], unit(r["field"]), r.get("rawOld", r["old"])) in present:
            held.append(dict(r, reason="stored-value-also-in-original"))
        else:
            accepted.append(r)
    return accepted, held


def _parts(block, name, ids):
    return [cell(block.get("values", {}), name, j) for j in ids]


def q4(doc, idx, fy, rows):
    """Invalidate only a proven residual. A row-level derived flag alone is NOT proof."""
    q, a = doc["quarterly"], doc.get("annual", {})
    ids, y = subsections(doc, fy)
    if y is None or set(ids) != {1, 2, 3, 4} or exact_end(a, y) != exact_end(q, ids[4]):
        return rows, []
    ordered = [ids[k] for k in (1, 2, 3, 4)]
    ends = [exact_end(q, j) for j in ordered]
    if (
        sum(1 for y in q.get("fy", ()) if y == fy) != 4
        or not all(map(day, ends))
        or any(not 75 <= (day(b) - day(a)).days <= 105 for a, b in zip(ends, ends[1:], strict=False))
        or any(cell(q, "fiscalYearEnd", j) not in (None, ends[-1]) for j in ordered)
    ):
        return [], [dict(r, reason="fiscal-calendar-not-contiguous") for r in rows]
    held, save = [], []
    for field in sorted({r["field"] for r in rows}):
        subset = [r for r in rows if r["field"] == field]
        values, full = _parts(q, field, ordered), cell(a.get("values", {}), field, y)
        if not all(map(number, [*values, full])):
            save.extend(subset)
            continue
        changed = {r["end"]: r["new"] for r in subset}
        proposed = [changed.get(q["end"][j], v) for j, v in zip(ordered, values, strict=True)]
        end, last = exact_end(q, ids[4]), q["end"][ids[4]]
        filed = (cell(q, "filedQuarter", ids[4]) or {}).get("fields") or {}
        direct = [
            p for tag in idx.tagmap[field] for p in idx.lines.get((tag, end), ()) if span(p["start"], end, 1)
        ]
        logged = any(
            r.get("period") == "quarterly"
            and r.get("end") == last
            and r.get("field") == field
            and r.get("new") == values[3]
            and (r.get("accn") or r.get("accession"))
            for r in (doc.get("quality") or {}).get("revisions", ())
        )
        residual = (
            field != "dilutedShares"
            and cell(q, "derived", ids[4]) == 1
            and field not in filed
            and not logged
            and (field not in EPS or not (cell(q, "epsFiling", ids[4]) or cell(q, "epsClass", ids[4])))
            and source(q, field, ids[4]) == "sec"
            and last not in changed
            and not direct
            and all(source(q, field, j) == "sec" for j in ordered)
            and source(a, field, y) == "sec"
            and isclose(full - sum(values[:3]), values[3], rel_tol=0, abs_tol=1e-7)
        )
        if residual:
            new, why = None, "clear-refuted-derived-Q4"
            tag = subset[0]["concept"]
            year = idx.own(tag, end, 4, 4)
            nine = [
                p
                for p in idx.lines.get((tag, exact_end(q, ids[3])), ())
                if year
                and p["accn"] == year["accn"]
                and p["start"] == year["start"]
                and span(p["start"], p["end"], 3)
            ]
            if (
                field not in PER_SHARE
                and year
                and year["val"] == full
                and len({p["val"] for p in nine}) == 1
                and nine[0]["val"] == sum(proposed[:3])
            ):
                new, why = full - nine[0]["val"], "same-10-K-year-minus-nine-months"
            if new != values[3]:
                data = dict(
                    subset[0],
                    end=last,
                    secEnd=end,
                    old=values[3],
                    new=new,
                    reason=why,
                    inputChanges=[{k: r[k] for k in ("end", "accn", "old", "new")} for r in subset],
                    originalParts=values[:3],
                    annualValue=full,
                )
                if new is not None:
                    data.update(
                        accn=year["accn"],
                        start=year["start"],
                        filed=year["filed"],
                        source=access(data["cik"], year["accn"]),
                        nineEnd=nine[0]["end"],
                        nineValue=nine[0]["val"],
                    )
                else:
                    data.pop("start", None)
                subset.append(data)
        elif field not in PER_SHARE and abs(full - sum(proposed)) > abs(full - sum(values)) + 1e-7:
            held.extend(dict(r, reason="worse-year-to-four-quarter-tie") for r in subset)
            continue
        save.extend(subset)
    return save, held


def eps_error(v):
    e, n, s = (v[k] for k in ("epsDiluted", "netIncome", "dilutedShares"))
    return abs(n - e * s) / max(abs(n), abs(e * s), 1) if all(map(number, (e, n, s))) and s > 0 else None


def review(doc, payload, cik, today, *, shared=False):
    if (
        not eligible(doc)
        or not cik
        or str((payload or {}).get("cik", "")).lstrip("0") != str(cik).lstrip("0")
    ):
        return doc, [], []
    idx = Index(doc, payload, today)
    proposed, held = proposal(doc, idx, cik, today, shared)
    if not proposed:
        return doc, [], held
    q = doc["quarterly"]
    years = defaultdict(list)
    for r in proposed:
        years[cell(q, "fy", q["end"].index(r["end"]))].append(r)
    saved = []
    for fy, rows in years.items():
        candidate, blocked = q4(doc, idx, fy, rows)
        held.extend(blocked)
        # Compare the proposed whole set (including a directly printed replacement EPS);
        # never derive EPS or pick a sign using this consistency check.
        for end in {r["end"] for r in candidate}:
            i = q["end"].index(end)
            keys = ("epsDiluted", "netIncome", "dilutedShares")
            vals = {k: cell(q["values"], k, i) for k in keys}
            new = {
                **vals,
                **{r["field"]: r["new"] for r in candidate if r["end"] == end},
            }

            before, after = eps_error(vals), eps_error(new)
            if before is not None and after is not None and after > before + 1e-9:
                sensitive = {"epsBasic", "epsDiluted", "netIncome", "dilutedShares"}
                held.extend(
                    dict(r, reason="worse-income-versus-reported-EPS")
                    for r in candidate
                    if r["field"] in sensitive
                )
                candidate = [r for r in candidate if r["field"] not in sensitive]
                break
        saved.extend(candidate)
    if not saved:
        return doc, [], held
    result = deepcopy(doc)
    for r in saved:
        result["quarterly"]["values"][r["field"]][q["end"].index(r["end"])] = r["new"]
        result.setdefault("quality", {}).setdefault("revisions", []).append(r)
    return result, saved, held


def protect(doc, previous):
    if not eligible(doc):
        return
    for src in (previous or {}, doc):
        if src.get("symbol") != doc.get("symbol") or not eligible(src):
            continue
        for r in (src.get("quality") or {}).get("revisions", ()):
            if r.get("kind") != KIND or not r.get("neighbourAccn") or not r.get("comparativeAccn"):
                continue
            q, field = doc.get("quarterly") or {}, r["field"]
            if r["end"] not in q.get("end", ()) or field not in q.get("values", {}):
                continue
            i = q["end"].index(r["end"])
            if (
                exact_end(q, i) != r["secEnd"]
                or cell(q["values"], field, i) != r["old"]
                or source(q, field, i) != "sec"
            ):
                continue
            from filed_review_arbitration import independently_filed

            if independently_filed(q, i, field, r["secEnd"], r) or not splits.protects(
                doc, field, r["secEnd"], r
            ):
                continue
            q["values"][field][i] = r["new"]
            ledger = doc.setdefault("quality", {}).setdefault("revisions", [])
            if r not in ledger:
                ledger.append(r)


def reject_logged_comparatives(payload, current):
    """Before ranking, remove only the exact refuted fact previously proved for this issuer.
    Do not edit the shared companyfacts input or discard a later genuine restatement.
    """
    if not current or not eligible(current):
        return payload
    gaap = (payload.get("facts") or {}).get("us-gaap", {})
    reject = defaultdict(set)
    for r in (current.get("quality") or {}).get("revisions", []):
        if (
            r.get("kind") == KIND
            and r.get("reason") == "adjacent-original-in-later-10-K"
            and str(r.get("cik")) == str(payload.get("cik", "")).lstrip("0")
            and r.get("comparativeAccn")
            and r.get("neighbourAccn")
        ):
            for bad_acc in r.get("comparativeAccessions") or [r["comparativeAccn"]]:
                reject[r["concept"], unit(r["field"])].add(
                    (r["start"], r["secEnd"], bad_acc, r.get("rawOld", r["old"]))
                )
    clean = {}
    for (tag, u), bad in reject.items():
        item = gaap.get(tag, {})
        units = item.get("units", {})
        raw = units.get(u, [])
        rows = [p for p in raw if (p.get("start"), p.get("end"), p.get("accn"), p.get("val")) not in bad]
        if len(rows) != len(raw):
            clean[tag] = {**item, "units": {**units, u: rows}}
    return {**payload, "facts": {**payload["facts"], "us-gaap": {**gaap, **clean}}} if clean else payload

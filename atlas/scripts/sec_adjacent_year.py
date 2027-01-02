"""Identify a misplaced comparative, not merely two equal amounts in the published file.

Only the local companyfacts member is evidence. Amounts are never rounded into a match.
The year and quarter on a comparative fact describe its FILING, not its period.
"""

import itertools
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
    from sec_parse import CONCEPTS

    tags = dict(TAGS)
    for field in ("equity", "totalAssets", "capex"):
        tags[field] = tuple(tag for tag, method in CONCEPTS[field] if method == "value")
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
        self.originals = {}
        self.tagmap = fields(doc)
        self.nonadditive_tags = {t for f in PER_SHARE for t in self.tagmap.get(f, ())}
        self.instant_tags = set(self.tagmap["totalAssets"] + self.tagmap["equity"])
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
                    if tag in self.instant_tags:
                        if p.get("start") is not None:
                            continue
                    elif not day(p.get("start")) or p["start"] >= finish:
                        continue
                    self.lines[tag, finish].append(p)
                    self.by_filing[tag, acc].append(p)
                    self.endings[tag].add(finish)
                elif p.get("start"):
                    continue
                self.last[acc] = max(self.last.get(acc, ""), finish)

    def own(self, tag, finish, fq, length=1):
        key = (tag, finish, fq, length)
        if key in self.originals:
            return self.originals[key]
        records = [
            p
            for p in self.lines.get((tag, finish), ())
            if self.last[p["accn"]] == finish
            and (day(p["filed"]) - day(finish)).days <= 200
            and p.get("fp") == ("FY" if fq == 4 else f"Q{fq}")
            and p["form"].removesuffix("/A") == ("10-K" if fq == 4 else "10-Q")
            and (tag in self.instant_tags or span(p["start"], finish, length))
        ]
        if len({(p["accn"], p["val"], p.get("start"), p["filed"]) for p in records}) == 1 and not records[0][
            "form"
        ].endswith("/A"):
            self.originals[key] = records[0]
        else:
            self.originals[key] = None
        return self.originals[key]

    def coherent_restatement(self, tag, point):
        # A complete revised four-quarter schedule that independently adds to the reported
        # annual for the target year is not overruled by a numerical match to another year.
        if tag in self.instant_tags:
            return False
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
                    (day(right[0]) - day(left[1])).days == 1 for left, right in itertools.pairwise(quarters)
                )
                and (tag in self.nonadditive_tags or sum(v for _, _, v in quarters) == year["val"])
            ):
                return True
        return False

    def cofiled(self, tag, accn, start, end):
        records = [p for p in self.by_filing[tag, accn] if p.get("start") == start and p["end"] == end]
        return records[0] if records and len({p["val"] for p in records}) == 1 else None

    def eps_share_variant(self, original, alternate, tag, fq, good):
        """One alternate diluted-EPS presentation is not a displaced adjacent-year value.
        It is distinguishable only when the accession prints unchanged income, a directly
        reported different diluted share count, and the identical annual EPS."""
        if fq == 4 or len(good) < 2 or len({p["accn"] for p in alternate}) != 1:
            return None
        alt = alternate[0]
        if any(p["form"] != "10-K" or p["val"] != alt["val"] for p in alternate):
            return None
        start, end = original["start"], original["end"]
        old_sh, new_sh = [
            self.cofiled(self.tagmap["dilutedShares"][0], p["accn"], start, end) for p in (original, alt)
        ]
        if (
            not old_sh
            or not new_sh
            or min(old_sh["val"], new_sh["val"]) <= 0
            or old_sh["val"] == new_sh["val"]
        ):
            return None
        proof = []
        for income_tag in self.tagmap["netIncome"]:
            orig_net, alt_net = [self.cofiled(income_tag, p["accn"], start, end) for p in (original, alt)]
            if (
                orig_net
                and alt_net
                and orig_net["val"] == alt_net["val"]
                and all(
                    abs(orig_net["val"] - eps["val"] * sh["val"]) <= 0.005 * sh["val"]
                    for eps, sh in ((original, old_sh), (alt, new_sh))
                )
            ):
                proof.append(orig_net["val"])
        if len(set(proof)) != 1:
            return None
        years = [
            p
            for p in self.by_filing[tag, alt["accn"]]
            if span(p["start"], p["end"], 4) and p["start"] <= start and end <= p["end"]
        ]
        if len({(p["start"], p["end"], p["val"]) for p in years}) != 1:
            return None
        year = self.own(tag, years[0]["end"], 4, 4)
        if not year or year["start"] != years[0]["start"] or year["val"] != years[0]["val"]:
            return None
        return {
            "accession": alt["accn"],
            "eps": alt["val"],
            "shares": new_sh["val"],
            "originalShares": old_sh["val"],
            "annualEps": year["val"],
        }

    def raw_proof(self, tag, finish, fq, old, length=1, *, allow_income_pair=False):
        original = self.own(tag, finish, fq, length)
        if not original or old == original["val"]:
            return None, None
        same = [
            p
            for p in self.lines[tag, finish]
            if p.get("start") == original.get("start")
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
            peer = self.own(tag, end, fq, length)
            if (
                peer
                and peer["val"] == old
                and (
                    tag in self.instant_tags
                    or 350 <= abs((day(peer["start"]) - day(original["start"])).days) <= 380
                )
            ):
                peers.append(peer)
        if not peers:
            return None, "no-exact-adjacent-original"
        if len(peers) != 1:
            return None, "other-filing-or-ambiguous-neighbour"
        alternate = [p for p in same if p["val"] != old]
        if any(p["form"] != "10-K" for p in same):
            return None, "other-filing-or-ambiguous-neighbour"
        independent = {
            p["accn"]
            for p in self.lines[tag, finish]
            if p.get("start") == original.get("start")
            and p["filed"] > original["filed"]
            and p["val"] == original["val"]
        }
        # Do not erase a real intervening restatement. If there is a single differently
        # rounded diluted EPS edition, only matching printed share counts and income
        # can establish the original basis of the cofiled pair.
        variant = (
            self.eps_share_variant(original, alternate, tag, fq, independent)
            if (alternate and allow_income_pair and tag == "EarningsPerShareDiluted")
            else None
        )
        if alternate and not variant:
            return None, "other-filing-or-ambiguous-neighbour"
        # Repetitions in distinct later 10-Ks can be a genuine restatement or a rounding policy.
        # They are a repeated mislabel only when a report on a LATER period, outside those 10-Ks,
        # independently printed the original amount again (CNX, DLTR, TWI).
        bad_editions = {p["accn"] for p in displaced}
        good_editions = {
            p["accn"]
            for p in self.lines[tag, finish]
            if p.get("start") == original.get("start")
            and p["filed"] > original["filed"]
            and p["val"] == original["val"]
            and self.last[p["accn"]] > finish
        } - bad_editions
        cent = tag in {t for f in EPS for t in self.tagmap.get(f, ())} and abs(old - original["val"]) < 0.0101
        if len(bad_editions) > 1 and (not good_editions or cent):
            return None, "consistent-later-filings"
        coherent = any(self.coherent_restatement(tag, p) for p in displaced)
        if coherent and not allow_income_pair:
            return None, "coherent-four-quarter-comparative"
        return (
            original,
            peers[0],
            {
                **max(displaced, key=lambda p: (p["filed"], p["accn"])),
                "comparatives": sorted({p["accn"] for p in displaced}),
                "needsIncomePair": coherent or bool(variant),
                "epsShareVariant": variant,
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


def receipt(doc, cik, period, field, i, tag, proof, today):
    q = doc[period]
    original, peer, bad = proof
    return {
        "kind": KIND,
        "period": period,
        "end": q["end"][i],
        "secEnd": original["end"],
        "field": field,
        "old": bad["val"],
        "new": original["val"],
        "seen": today,
        "concept": tag,
        "currency": "USD",
        "cik": int(cik),
        "start": original.get("start"),
        "accn": original["accn"],
        "filed": original["filed"],
        "source": access(cik, original["accn"]),
        "neighbourEnd": peer["end"],
        "neighbourAccn": peer["accn"],
        "comparativeAccn": bad["accn"],
        "comparativeAccessions": bad["comparatives"],
        "accessions": [original["accn"], peer["accn"], *bad["comparatives"]],
        "comparativeFiled": bad["filed"],
        "reason": "adjacent-original-in-later-10-K",
    }


def supported_basis(doc, field, end, shared):
    if field not in PER_SHARE:
        return True
    # companyfacts' per-share facts are not class-qualified. Do not cross share classes
    # or translate split presentations without a separately verified per-share basis.
    return not shared and splits.saved_events(doc, end) == []


def filed_tags(doc, q, i, field, tags, idx, finish, fq, length):
    # Prefer a cell-specific line, then the concept order/usage saved by the SEC importer.
    # Without that provenance, distinguishable scopes remain ambiguous.
    named = (cell(q, "lineTotals", i) or {}).get(field)
    if named:
        return (named,) if named in tags else ()
    concepts = doc.get("secConcepts") or {}
    used = concepts.get(field)
    if isinstance(used, list) and used:
        tags = tuple(t for t in tags if t in used)
    if field == "revenue":
        order = (concepts.get("arbiter") or {}).get(field, ())
        for t in order:
            if t in tags and idx.own(t, finish, fq, length):
                return (t,)
    return tags


def proposal(doc, idx, cik, today, shared, period, checked):
    q = doc.get(period) or {}
    length = 4 if period == "annual" else 1
    out, held = [], []
    for i in range(len(q.get("end", ()))):
        fq, finish = 4 if period == "annual" else cell(q, "fq", i), exact_end(q, i)
        for field, tags in idx.tagmap.items():
            old = cell(q.get("values", {}), field, i)
            if not number(old):
                continue
            decision = {
                "period": period,
                "end": q["end"][i],
                "field": field,
                "old": old,
            }
            if fq not in (1, 2, 3, 4) or not day(finish):
                if checked is not None:
                    checked.append(dict(decision, reason="missing-period-boundaries"))
                continue
            tags = filed_tags(doc, q, i, field, tags, idx, finish, fq, length)
            proven = []
            veto = None
            split_proofs = None
            if field in PER_SHARE and not shared and not supported_basis(doc, field, finish, False):
                split_proofs = splits.certified(doc, idx, finish, today)
            paired_only = False
            if not split_proofs and field in EPS and not shared:
                split_proofs = splits.for_printed_pair(doc, idx, finish, today)
                paired_only = bool(split_proofs)
            raw_old = splits.translated(old, field, split_proofs, raw=True) if split_proofs else old
            # Unverified events may explain why we are holding a candidate; never write using them.
            hinted = splits.saved_events(doc, finish) if field in PER_SHARE and not split_proofs else None
            for tag in tags:
                proof, reason = idx.raw_proof(
                    tag, finish, fq, raw_old, length, allow_income_pair=field in EPS
                )
                if not proof and not reason and hinted:
                    hypothetical = splits.translated(old, field, [{"ratio": v} for _, v in hinted], raw=True)
                    if idx.raw_proof(tag, finish, fq, hypothetical, length)[0]:
                        reason = "share-class-or-split-basis"
                if reason:
                    veto = reason
                if proof:
                    r = receipt(doc, cik, period, field, i, tag, proof, today)
                    if proof[2].get("needsIncomePair"):
                        r["needsIncomePair"] = True
                    if proof[2].get("epsShareVariant"):
                        r["epsShareVariant"] = proof[2]["epsShareVariant"]
                        r["requiredShareValue"] = splits.translated(
                            r["epsShareVariant"]["originalShares"], "dilutedShares", split_proofs or ()
                        )
                    if split_proofs:
                        # If editions straddle the effective date they may already be restated.
                        needs_pair = (
                            paired_only
                            or r.get("needsIncomePair", False)
                            or not splits.companion(doc, idx, field, i, proof[1], split_proofs, period)
                        )
                        if max(p["filed"] for p in proof) >= min(
                            e.get("basisBefore", e["end"]) for e in split_proofs
                        ) or (needs_pair and field not in EPS):
                            veto = "unproved-split-presentation"
                        else:
                            r.update(
                                rawOld=r["old"],
                                rawNew=r["new"],
                                old=old,
                                new=splits.translated(r["new"], field, split_proofs),
                                splitEvidence=split_proofs,
                                needsIncomePair=needs_pair,
                            )
                    proven.append(r)
            if not proven and not veto:
                if checked is not None:
                    originals = [p for t in tags if (p := idx.own(t, finish, fq, length))]
                    if not tags:
                        why = "no-selected-filed-concept"
                    elif not originals:
                        why = "no-unique-original-for-period"
                    elif any(p["val"] == raw_old for p in originals):
                        why = "matches-original"
                    else:
                        why = "no-later-10-K-with-stored-value"
                    checked.append(
                        dict(
                            decision,
                            reason=why,
                            concepts=list(tags),
                            originals=[{"accn": p["accn"], "value": p["val"]} for p in originals],
                        )
                    )
                continue
            if source(q, field, i) != "sec":
                veto = "source-not-SEC"
            elif not split_proofs and not supported_basis(doc, field, finish, shared):
                veto = "share-class-or-split-basis"
            elif len({(r["accn"], r["new"]) for r in proven}) != 1:
                veto = veto or "conflicting-concepts"
            elif any(
                orig and orig["val"] != proven[0].get("rawNew", proven[0]["new"])
                for t in tags
                if (orig := idx.own(t, finish, fq, length))
            ):
                veto = "ambiguous-filing-scope"
            if not veto and proven and field in {"totalAssets", "capex"} and proven[0]["new"] < 0:
                veto = "negative-asset-or-outflow-basis"
            if not veto and proven:
                from filed_review_arbitration import independently_filed

                basis = (cell(q, "lineTotals", i) or {}).get(field)
                if basis and basis != proven[0]["concept"]:
                    veto = "different-filed-concept"
                elif independently_filed(q, i, field, finish, proven[0]):
                    veto = "newer-independent-field-filing"
            if veto:
                if checked is not None and not proven:
                    decision["concepts"] = list(tags)
                    decision["originals"] = [
                        {"concept": t, "accn": p["accn"], "value": p["val"]}
                        for t in tags
                        if (p := idx.own(t, finish, fq, length))
                    ]
                    decision["comparativeAccessions"] = sorted(
                        {
                            p["accn"]
                            for t in tags
                            for p in idx.lines.get((t, finish), ())
                            if p["form"] == "10-K" and p["val"] == raw_old
                        }
                    )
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
    additional = paired_share_receipts(doc, idx, cik, today, period, accepted)
    for r in additional:
        prior = [h for h in held if h["end"] == r["end"] and h["field"] == r["field"]]
        if prior:
            r["independentHoldReasons"] = sorted({h["reason"] for h in prior})
        held = [h for h in held if h not in prior]
    accepted.extend(additional)
    return accepted, held


def paired_share_receipts(doc, idx, cik, today, period, direct):
    """When an earnings pair is anchored, a directly printed old share count on the
    same refuted row may also be from the adjacent year. Require the adjacent original
    or two separate adjacent-period editions to print it, not an EPS calculation."""
    q = doc[period]
    extras = []
    for net in (r for r in direct if r["field"] == "netIncome"):
        er = next((r for r in direct if r["field"] == "epsDiluted" and r["end"] == net["end"]), None)
        if not linked(net, er) or any(
            r["end"] == net["end"] and r["field"] == "dilutedShares" for r in direct
        ):
            continue
        i = q["end"].index(net["end"])
        old = cell(q["values"], "dilutedShares", i)
        if not number(old) or old <= 0 or source(q, "dilutedShares", i) != "sec":
            continue
        fq, length = (4, 4) if period == "annual" else (cell(q, "fq", i), 1)
        events = er.get("splitEvidence", ())
        raw = splits.translated(old, "dilutedShares", events, raw=True)
        tag = idx.tagmap["dilutedShares"][0]
        original = idx.own(tag, net["secEnd"], fq, length)
        peer = idx.own(tag, net["neighbourEnd"], fq, length)
        if (
            not original
            or not peer
            or original["accn"] != net["accn"]
            or original["val"] <= 0
            or original["val"] == raw
        ):
            continue
        bad_ids = set(net["comparativeAccessions"]) & set(er["comparativeAccessions"])
        target = [
            p
            for p in idx.lines[tag, net["secEnd"]]
            if p.get("start") == original["start"] and p["val"] == raw
        ]
        bad = [p for p in target if p["accn"] in bad_ids and p["form"] == "10-K"]
        if not bad or len(bad) != len(target):
            continue
        neighbours = [
            p
            for p in idx.lines[tag, peer["end"]]
            if p.get("start") == peer["start"]
            and p["val"] == raw
            and p["form"] in ("10-K", "10-Q")
            and p["accn"] not in bad_ids
        ]
        if events:
            boundary = min(e.get("basisBefore", e["end"]) for e in events)
            if max(p["filed"] for p in [original, *bad]) >= boundary:
                continue
            neighbours = [p for p in neighbours if p["filed"] < boundary]
        neighbour_ids = {p["accn"] for p in neighbours}
        if peer["accn"] not in neighbour_ids and (
            len(neighbour_ids) < 2
            or len({p["filed"] for p in neighbours}) < 2
            or not any(p["form"] == "10-Q" for p in neighbours)
        ):
            continue
        if (cell(q, "lineTotals", i) or {}).get("dilutedShares", tag) != tag:
            continue
        bad = dict(max(bad, key=lambda p: p["filed"]), comparatives=sorted({p["accn"] for p in bad}))
        witness = min(neighbours, key=lambda p: p["filed"])
        r = receipt(doc, cik, period, "dilutedShares", i, tag, (original, witness, bad), today)
        r.update(
            old=old,
            new=splits.translated(original["val"], "dilutedShares", events),
            rawOld=raw,
            rawNew=original["val"],
            cofiledShareBasis=True,
            shareNeighbourAccessions=sorted(neighbour_ids),
            shareNeighbourOriginalAccn=peer["accn"],
            accessions=sorted({*r["accessions"], *neighbour_ids}),
        )
        if events:
            r["splitEvidence"] = events
        from filed_review_arbitration import independently_filed

        if not independently_filed(q, i, "dilutedShares", net["secEnd"], r) and not idx.veto_original_values(
            [r]
        ):
            extras.append(r)
    return extras


def _parts(block, name, ids):
    return [cell(block.get("values", {}), name, j) for j in ids]


def q4(doc, idx, fy, rows, annual):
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
        or any(not 75 <= (day(b) - day(a)).days <= 105 for a, b in itertools.pairwise(ends))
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
        new_year = next(
            (r["new"] for r in annual if r["field"] == field and r["end"] == a["end"][y]),
            full,
        )
        proposed = [changed.get(q["end"][j], v) for j, v in zip(ordered, values, strict=True)]
        end, last = exact_end(q, ids[4]), q["end"][ids[4]]
        filed = (cell(q, "filedQuarter", ids[4]) or {}).get("fields") or {}
        if field in ("totalAssets", "equity"):
            save.extend(subset)
            continue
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
                and year["val"] == new_year
                and len({p["val"] for p in nine}) == 1
                and nine[0]["val"] == sum(proposed[:3])
            ):
                new, why = new_year - nine[0]["val"], "same-10-K-year-minus-nine-months"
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
                    annualValue=new_year,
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
        elif field not in PER_SHARE and abs(new_year - sum(proposed)) > abs(full - sum(values)) + 1e-7:
            held.extend(dict(r, reason="worse-year-to-four-quarter-tie") for r in subset)
            continue
        save.extend(subset)
    return save, held


def eps_error(v):
    e, n, s = (v[k] for k in ("epsDiluted", "netIncome", "dilutedShares"))
    return abs(n - e * s) / max(abs(n), abs(e * s), 1) if all(map(number, (e, n, s))) and s > 0 else None


def contradicts_income(section, i, new, rows):
    """Per-share figures changed without the income of that row may not move away from it. An
    original can itself be mis-tagged: ULBI filed its 2020 basic EPS of $0.33 as 33."""
    changed = {r["field"] for r in rows}
    if "netIncome" in changed or not changed & PER_SHARE:
        return False
    old = {k: cell(section["values"], k, i) for k in ("netIncome", "dilutedShares", *EPS)}
    new = {**old, **new, **{r["field"]: r["new"] for r in rows}}

    def gap(v, field):
        e, n, s = v[field], v["netIncome"], v["dilutedShares"]
        return abs(n / s - e) if all(map(number, (e, n, s))) and s > 0 else None

    return any(
        (before := gap(old, field)) is not None
        and (after := gap(new, field)) is not None
        and after > before + 0.0051
        for field in EPS
    )


def linked(a, b):
    return (
        a
        and b
        and all(a.get(k) == b.get(k) for k in ("period", "start", "secEnd", "accn", "neighbourAccn"))
        and bool(set(a["comparativeAccessions"]) & set(b["comparativeAccessions"]))
    )


def validate_pair(rows, section, held):
    """Accept a split-only EPS only as part of the proven income + EPS pair. No EPS is estimated."""
    accepted = []
    for end in dict.fromkeys(r["end"] for r in rows):
        subset = [r for r in rows if r["end"] == end]
        by_field = {r["field"]: r for r in subset}
        net = by_field.get("netIncome")
        linked_eps = any(linked(net, by_field.get(k)) for k in EPS)
        discarded = set()
        for r in subset:
            if (
                r["field"] in EPS
                and r["reason"] == "adjacent-original-in-later-10-K"
                and (r.get("needsIncomePair") or (net and net["reason"] == r["reason"]))
                and not linked(net, r)
            ):
                discarded.add(r["field"])
                held.append(dict(r, reason="missing-cofiled-income-and-EPS"))
        if net and discarded.intersection(EPS):
            # Both were identified by the review as potentially displaced lines. If one
            # cannot be matched to the income accession, neither leg is established.
            for r in subset:
                if r["field"] in PER_SHARE | {"netIncome"} and r["field"] not in discarded:
                    discarded.add(r["field"])
                    held.append(dict(r, reason="missing-cofiled-income-and-EPS"))
        i = section["end"].index(end)
        vals = {k: cell(section["values"], k, i) for k in ("epsDiluted", "netIncome", "dilutedShares")}
        new = {
            **vals,
            **{r["field"]: r["new"] for r in subset if r["field"] not in discarded},
        }
        if contradicts_income(section, i, new, [r for r in subset if r["field"] not in discarded]):
            for r in subset:
                if r["field"] in PER_SHARE and r["field"] not in discarded:
                    discarded.add(r["field"])
                    held.append(dict(r, reason="worse-income-versus-reported-EPS"))
            accepted.extend(r for r in subset if r["field"] not in discarded)
            continue
        er = by_field.get("epsDiluted")
        if (
            er
            and er.get("reason") == "adjacent-original-in-later-10-K"
            and (er.get("epsShareVariant") and new["dilutedShares"] != er["requiredShareValue"])
        ):
            for r in subset:
                if r["field"] in PER_SHARE | {"netIncome"} and r["field"] not in discarded:
                    discarded.add(r["field"])
                    held.append(dict(r, reason="unproved-original-diluted-share-basis"))
            accepted.extend(r for r in subset if r["field"] not in discarded)
            continue
        before, after = eps_error(vals), eps_error(new)
        # Published cents introduce an unavoidable rounding interval. Use the same scale for the
        # comparison only; a share count can never supply the number that goes into an EPS cell.
        er = by_field.get("epsDiluted")
        tolerance = splits.translated(0.005, "epsDiluted", (er or {}).get("splitEvidence", ()))
        rounded_pair = (
            linked_eps
            and linked(net, er)
            and after is not None
            and abs(new["netIncome"] - new["epsDiluted"] * new["dilutedShares"])
            <= tolerance * new["dilutedShares"]
        )
        if before is not None and after is not None and after > before + 1e-9 and not rounded_pair:
            for r in subset:
                if r["field"] in PER_SHARE | {"netIncome"} and r["field"] not in discarded:
                    discarded.add(r["field"])
                    held.append(dict(r, reason="worse-income-versus-reported-EPS"))
        accepted.extend(r for r in subset if r["field"] not in discarded)
    return accepted


def check_annual_ties(doc, rows, held):
    """Annual balances are instants; additive flows must not worsen a known four-quarter tie.
    Hold dependent quarterly changes too when accepting them alone would undo their evidence."""
    q, a = doc.get("quarterly") or {}, doc.get("annual") or {}
    reject = set()
    for r in rows:
        if r["period"] != "annual" or r["field"] in PER_SHARE | {
            "equity",
            "totalAssets",
        }:
            continue
        field = r["field"]
        y = a["end"].index(r["end"])
        ids, year = subsections(doc, cell(a, "fy", y))
        if year != y or set(ids) != {1, 2, 3, 4} or exact_end(a, y) != exact_end(q, ids[4]):
            continue
        ends = [q["end"][ids[k]] for k in range(1, 5)]
        old_parts = _parts(q, field, [ids[k] for k in range(1, 5)])
        quarters = {p["end"]: p["new"] for p in rows if p["period"] == "quarterly" and p["field"] == field}
        new_parts = [quarters.get(end, v) for end, v in zip(ends, old_parts, strict=True)]
        if (
            all(map(number, old_parts + new_parts))
            and abs(r["new"] - sum(new_parts)) > abs(r["old"] - sum(old_parts)) + 1e-7
        ):
            reject.add(("annual", r["end"], field))
            reject.update(("quarterly", end, field) for end in ends if end in quarters)
    for r in rows:
        # If an income leg is rejected, no paired EPS can be committed by itself.
        if (r.get("needsIncomePair") or r["field"] in EPS) and (
            r["period"],
            r["end"],
            "netIncome",
        ) in reject:
            reject.add((r["period"], r["end"], r["field"]))
    held.extend(
        dict(r, reason="worse-year-to-four-quarter-tie")
        for r in rows
        if (r["period"], r["end"], r["field"]) in reject
    )
    return [r for r in rows if (r["period"], r["end"], r["field"]) not in reject]


def close_dependencies(doc, direct, rows, held):
    """All-or-none replacement of the cofiled pair after every independent gate.
    Residual Q4 receipts depend on surviving direct corrections, not merely proposed numbers."""

    def key(r):
        return r["period"], r["end"], r["field"]

    groups = defaultdict(set)
    for r in direct:
        if r["field"] in EPS | {"netIncome"} or r.get("cofiledShareBasis"):
            groups[r["period"], r["end"]].add(key(r))
    paired = [g for g in groups.values() if len(g) > 1 and any(k[2] == "netIncome" for k in g)]
    live = {key(r): r for r in rows}
    while True:
        reject = set()
        for group in paired:
            present = group.intersection(live)
            if present and present != group:
                reject.update(present)
        for k, r in live.items():
            if r["reason"] not in {"clear-refuted-derived-Q4", "same-10-K-year-minus-nine-months"}:
                continue
            for d in r.get("inputChanges", ()):
                adopted = live.get(("quarterly", d["end"], r["field"]))
                if not adopted or any(adopted.get(p) != d.get(p) for p in ("accn", "old", "new")):
                    reject.add(k)
                    break
            a = doc.get("annual") or {}
            if r["end"] in a.get("end", ()):
                original = cell(a.get("values") or {}, r["field"], a["end"].index(r["end"]))
                year = live.get(("annual", r["end"], r["field"]))
                if (year["new"] if year else original) != r["annualValue"]:
                    reject.add(k)
        if not reject:
            break
        for k in sorted(reject):
            held.append(dict(live.pop(k), reason="paired-field-or-residual-dependency-held"))
    return [r for r in rows if key(r) in live]


def review(doc, payload, cik, today, *, shared=False, checked=None):
    if (
        not eligible(doc)
        or not cik
        or str((payload or {}).get("cik", "")).lstrip("0") != str(cik).lstrip("0")
    ):
        return doc, [], []
    idx = Index(doc, payload, today)
    annual, ah = proposal(doc, idx, cik, today, shared, "annual", checked)
    proposed, held = proposal(doc, idx, cik, today, shared, "quarterly", checked)
    held.extend(ah)
    saved = validate_pair(annual, doc.get("annual") or {}, held)
    q = doc.get("quarterly") or {}
    years = defaultdict(list)
    for r in validate_pair(proposed, q, held):
        years[cell(q, "fy", q["end"].index(r["end"]))].append(r)
    for fy, rows in years.items():
        candidate, blocked = q4(doc, idx, fy, rows, saved)
        held.extend(blocked)
        # A tie check can veto one leg of a split-backed pair; never publish an orphan EPS.
        saved.extend(validate_pair(candidate, q, held))
    saved = check_annual_ties(doc, saved, held)
    saved = close_dependencies(doc, [*annual, *proposed], saved, held)
    if not saved:
        return doc, [], held
    result = deepcopy(doc)
    for r in saved:
        block = result[r["period"]]
        block["values"][r["field"]][block["end"].index(r["end"])] = r["new"]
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
            q, field = doc.get(r.get("period")) or {}, r["field"]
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

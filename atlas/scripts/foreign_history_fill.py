"""Fill only proved empty cells in foreign issuers' *current* financial statement basis. No requests.

Taiwan single quarters, Taiwan derived Q4 and annuals are three distinct extraction methods.
Never use an agreeing method to license a dissimilar one. The SEC Q4 proof separately matches
all four stored operands to consolidated facts, exact contiguous contexts and an unchanged annual.
"""
from calendar import monthrange
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

import build_financials as fin
import foreign_statements as foreign
import foreign_period_review as period_review
import sec_ifrs

AMOUNTS = ("revenue", "netIncome")
EPS = ("epsBasic", "epsDiluted")
# First entire post-formation periods only. 3711 began 2018-04-30 (ASE's investor Q&A);
# ChipMOS Taiwan survived the Bermuda merger on 2016-10-31 (2017 Form 20-F, Item 4).
TWINS = {"TSM": ("2330.TW", "2013-01-01"), "UMC": ("2303.TW", "2013-01-01"),
         "CHT": ("2412.TW", "2013-01-01"), "ASX": ("3711.TW", "2018-04-30"),
         "IMOS": ("8150.TW", "2016-10-31")}
FILING = re.compile(r"^\d{10}-\d{2}-\d{6}$")
PROOF = "foreignHistoryFill"
MIN_ANCHORS = 2
# A prospectus ratio is a veto, never a sufficient reason to convert EPS. In
# particular two stored ordinary-share values agreeing at 1 are NOT proof of one share per ADS.
TERMS = {"TSM": (5, "TSMC 2025 Annual Report, 4.2.2"),
         "UMC": (5, "0001193125-26-193757"), "CHT": (10, "0001193125-26-155848"),
         "ASX": (2, "0001193125-26-135585"), "IMOS": (20, "0001193125-18-121873")}


class Holds(Counter):
    """Replay and the progress ledger identify each refusal without changing published values."""
    def __init__(self):
        super().__init__()
        self.periods = defaultdict(dict)

    def note(self, reason, kind, end, field="*"):
        self[reason] += 1
        self.periods[f"{kind}:{end}"][field] = reason


def flagged(row):
    e = row["extra"]
    return (any(e.get(k) for k in ("secKeepAsReported", "secRestatementIssues", "yahooAnnualBackfill"))
            or (e.get("secFilingBasis") or {}).get("restated") is True)


def blocked(document, kind, end):
    """Previously quarantined null is not a hole to fill (e.g. a proven cross-vintage subtraction)."""
    return {r.get("field") for r in (document.get("quality") or {}).get("revisions", ())
            if r.get("period") == kind and r.get("end") == end and r.get("kind") in fin.PROVEN_KINDS
            and "new" in r and r["new"] is None}


def independent(row, name):
    return not (((row["extra"].get(PROOF) or {}).get("fields") or {}).get(name))


def thousand(v):
    return Decimal(str(v)).quantize(Decimal("1E3"), rounding=ROUND_HALF_UP)


def local_start(day, kind):
    d = date.fromisoformat(day)
    if d.month not in (3, 6, 9, 12) or d.day != monthrange(d.year, d.month)[1] or (kind == "annual" and d.month != 12):
        return None
    return date(d.year, 1 if kind == "annual" else d.month - 2, 1).isoformat()


def actual_source(row, field):
    return (row["extra"].get("fieldSrc") or {}).get(field, row["src"])


def source_group(kind, row):
    # Q4 is annual-minus-Q1..3 in the Taiwan adapter, not a fourth independent single.
    return (kind if kind == "annual" else "Q4" if row["end"].endswith("12-31") else "interim",
            *(actual_source(row, name) for name in AMOUNTS))


def book(rows):
    return {r["end"]: r for r in rows}


def eps_factor(anchors, name):
    """At least two different, independent monetary anchors agree on one integer ADS ratio.
    No EPS from another field, previously backfilled cell, nearly-zero EPS, or stored ratio hint."""
    pairs = [(Decimal(str(a["values"][name])), Decimal(str(b["values"][name]))) for a, b in anchors
             if independent(a, name) and a["values"].get(name) is not None
             and b["values"].get(name) is not None and abs(b["values"][name]) >= .1
             and actual_source(b, name) in ("mops", "finmind")]
    if len(pairs) < MIN_ANCHORS:
        return None
    k = int((pairs[0][0] / pairs[0][1]).to_integral_value(rounding=ROUND_HALF_UP))
    return k if 1 <= k <= 100 and all(abs(a - k*b) <= Decimal(".005") for a, b in pairs) else None


def same_share_era(doc, tw, end, anchors):
    # A same-date factor established after a split or a ratio/capital reorganization need
    # not hold before it. No adjustment or implied-share-count arithmetic here.
    stops = []
    for document in (doc, tw):
        for event in (document.get("split") or {}).get("events", []):
            if not isinstance(event, list) or not event or not fin.parse_day(event[0]):
                return False
            stops.append(event[0])
    for name in ("stockDividends", "capitalReductions", "twSplits"):
        for e in (tw.get(name) or {}).get("events", []):
            if not isinstance(e, dict):
                return False
            day = e.get("date") or e.get("exDate") or e.get("resumeDate")
            if not fin.parse_day(day):
                return False
            stops.append(day)
    return not any(min([end, *anchors]) < d <= max([end, *anchors]) for d in stops)


def add(rows, kind, end, cells, src, receipt, changed):
    if not cells:
        return
    target = rows.get(end)
    new = target is None
    if new:
        target = rows[end] = fin.period(end, {}, src)
    proof = target["extra"].get(PROOF) or {}
    fields = proof.get("fields") or {}
    fresh = {k: v for k, v in cells.items() if target["values"].get(k) is None}
    if fresh:
        target["values"].update(fresh)
        sources = dict(target["extra"].get("fieldSrc") or {})
        for field in fresh:
            sources[field] = receipt[field].get("source", src)
        target["extra"]["fieldSrc"] = sources
        target["extra"][PROOF] = {"fields": {**fields, **{k: receipt[k] for k in fresh}}}
        changed.append((kind, end, sorted(fresh), new))


def compatible_tw_series(sections, other, since, reasons):
    """All overlapping non-legacy observations count, not just the concordant quarters.
    The same share class / currency doesn't imply TIFRS figures equal the issuer's SEC basis."""
    compatible = True
    for kind in fin.PERIOD_TYPES:
        partner = book(other[kind])
        for a in sections[kind]:
            end = a["end"]
            b = partner.get(end)
            if not b or (local_start(end, kind) or "") < since:
                continue
            for k in AMOUNTS:
                left, right = a["values"].get(k), b["values"].get(k)
                if left is not None and right is not None and independent(a, k) and thousand(left) != thousand(right):
                    reasons.note("adr-overlap-conflict", kind, end, k)
                    compatible = False
    return compatible


def twins(document, tw, sections, output, reasons):
    key = document["symbol"]
    changes = []
    if key not in TWINS:
        return changes
    symbol, since = TWINS[key]
    if (not isinstance(tw, dict) or tw.get("symbol") != symbol or tw.get("market") != "TW"
            or document.get("currency") != "TWD" or tw.get("currency") != "TWD"
            or {k for k in foreign.BASES if k in (document.get("quality") or {}).get("issues", [])} != {"ifrs"}
            or document.get("fyEndMonth") != 12 or tw.get("fyEndMonth") != 12):
        reasons["adr-identity-currency-or-ifrs"] += 1
        return changes
    other = fin.read_sections(tw)
    if any(len(book(other[k])) != len(other[k]) for k in fin.PERIOD_TYPES):
        reasons["adr-duplicate-period"] += 1
        return changes
    if not compatible_tw_series(sections, other, since, reasons):
        return changes
    for kind in fin.PERIOD_TYPES:
        found, agrees = defaultdict(list), defaultdict(list)
        rows = sections[kind]
        dst = output[kind]
        src = book(other[kind])
        if len(src) != len(other[kind]) or len(dst) != len(rows):
            reasons["adr-duplicate-period"] += 1
            continue
        for a in rows:
            end = a["end"]
            b = src.get(end)
            start = local_start(end, kind)
            if not b or not start or start < since or flagged(a) or flagged(b) or not all(independent(a, k) for k in AMOUNTS):
                continue
            group = source_group(kind, b)
            if any(k not in ("finmind", "mops") for k in group[1:]):
                continue
            # One incompatible amount vetoes the whole same-method series, even on a partial row.
            comparable = [k for k in AMOUNTS if a["values"].get(k) is not None and b["values"].get(k) is not None]
            match = all(thousand(a["values"][k]) == thousand(b["values"][k]) for k in comparable)
            if comparable:
                agrees[group].append(match)
            if len(comparable) == 2 and match:
                found[group].append((a, b))
        ends = [r["end"] for r in rows]
        for end, b in src.items():
            start = local_start(end, kind)
            if not start or start < since or not ends or end > max(ends):
                continue
            # Exact period only. A nearby differently-labelled row cannot become a duplicate.
            if end not in dst and any(abs(fin.days_between(d, end)) < (330 if kind == "annual" else 70) for d in ends):
                reasons["adr-calendar"] += 1
                continue
            group = source_group(kind, b)
            a = dst.get(end) or fin.period(end, {})
            anchors = found[group]
            if not all(agrees[group]) or len(anchors) < MIN_ANCHORS:
                reasons["adr-overlap-conflict" if not all(agrees[group]) else "adr-insufficient-overlap"] += 1
                continue
            if any(b["values"].get(n) is None for n in AMOUNTS):
                reasons["adr-incomplete-source"] += 1
                continue
            if flagged(a) or flagged(b):
                reasons["protected-period"] += 1
                continue
            reject = blocked(document, kind, end)
            cells, receipts = {}, {}
            dates = sorted(a0["end"] for a0, _ in anchors)
            for name, val in b["values"].items():
                source = actual_source(b, name)
                if (a["values"].get(name) is not None or name in reject or source not in ("mops", "finmind")
                        or name == "dilutedShares"):
                    continue
                proof = {"from": symbol, "source": source, "anchors": dates, "sourceStandard": "Taiwan-IFRS", "matchedBasis": "SEC-IFRS", "currency": "TWD"}
                if name in EPS:
                    k = eps_factor(anchors, name)
                    # Annual or Q4 inferred Taiwan EPS is not a filed per-share figure.
                    if (k != TERMS[key][0] or b["extra"].get("derived") or group[0] == "Q4" or (group[0] == "annual" and source != "mops")
                            or (group[0] == "interim" and source == "mops" and not end.endswith("03-31"))
                            or not same_share_era(document, tw, end, dates)):
                        reasons["adr-unproved-share-basis-or-eps"] += 1
                        continue
                    val = fin.clean_value(val * k)
                    proof.update(ordinarySharesPerADS=k, depositaryTerms=TERMS[key][1])
                elif name not in AMOUNTS:
                    # Additional fields (e.g. cash, equity) have their own definitions;
                    # revenue and income do not prove them. Require every same-method overlap.
                    pairs = [(a0["values"][name], b0["values"][name]) for a0, b0 in anchors
                             if independent(a0, name) and a0["values"].get(name) is not None
                             and b0["values"].get(name) is not None and actual_source(b0, name) == source]
                    if len(pairs) < MIN_ANCHORS or any(thousand(x) != thousand(y) for x, y in pairs):
                        continue
                cells[name], receipts[name] = val, proof
            add(dst, kind, end, cells, b["src"], receipts, changes)
    return changes


def targets(doc):
    """A fiscal year and three distinct stored Q1..3 rows; no assumption about calendar December."""
    qs = doc["quarterly"]
    years = defaultdict(dict)
    invalid = set()
    for i, (fy, q, end) in enumerate(zip(qs.get("fy", []), qs.get("fq", []), qs["end"], strict=False)):
        if type(fy) is not int or type(q) is not int or q not in (1, 2, 3, 4):
            continue
        if q in years[fy]:
            invalid.add(fy)
        years[fy][q] = (i, end)
    annual = doc["annual"]
    annual_count = Counter(annual.get("fy", []))
    for i, (fy, end) in enumerate(zip(annual.get("fy", []), annual["end"], strict=False)):
        parts = years[fy]
        if type(fy) is not int or annual_count[fy] != 1 or fy in invalid or not all(q in parts for q in (1, 2, 3)):
            continue
        if q4 := parts.get(4):
            if q4[1] != end or not any(qs["values"].get(f, [None]*len(qs["end"]))[q4[0]] is None for f in AMOUNTS):
                continue
        elif any(abs(fin.days_between(day, end)) < 70 for day in qs["end"]):
            continue
        if any(not 75 <= fin.days_between(x, y) <= 110 for x, y in
               zip([parts[1][1], parts[2][1], parts[3][1]], [parts[2][1], parts[3][1], end], strict=True)):
            continue
        yield i, end, [parts[q] for q in (1, 2, 3)]


class Facts:
    def __init__(self, payload, basis, unit, asof):
        self.basis, self.unit = basis, unit
        self.tables = defaultdict(lambda: defaultdict(dict))
        self.disposals = set()
        concepts = {t for f in AMOUNTS for t, role in basis.concepts[f] if role == "primary"}
        block = (payload.get("facts") or {}).get(basis.taxonomy) or {}
        for tag, entry in block.items():
            disposal = "DiscontinuedOperation" in tag and ("Income" in tag or "ProfitLoss" in tag)
            if not disposal and tag not in concepts:
                continue
            for p in (entry.get("units") or {}).get(unit, []):
                if not isinstance(p, dict) or any(p.get(k) is not None for k in ("segment", "dimensions", "scenario")):
                    continue
                f = sec_ifrs._fact(p)
                if (not f or not f.start or not FILING.fullmatch(f.accn) or not fin.parse_day(f.filed)
                        or f.end.isoformat() > f.filed
                        or f.filed > asof or f.form not in basis.annual_forms | basis.interim_forms):
                    continue
                if disposal:
                    if f.value:
                        self.disposals.add((f.start, f.end))
                    continue
                rows = self.tables[tag][f.start, f.end]
                rows[f.accn] = f if f.accn not in rows or rows[f.accn] == f else None

    def prove(self, name, annual_value, quarters, ends):
        e1, e2, e3, end = map(date.fromisoformat, ends)
        one = timedelta(days=1)
        results, refused = [], "missing-filed-operands"
        for tag, role in self.basis.concepts[name]:
            if role != "primary":       # no consolidated total profit in place of owners' profit
                continue
            table = self.tables[tag]
            for (start, stop), annual in list(table.items()):
                if stop != end or not 350 <= (end-start).days <= 379 or not 75 <= (e1-start).days <= 109:
                    continue
                if any(s >= start and s <= e <= end for s, e in self.disposals):
                    return None, "discontinued-perimeter"
                if any(not f or f.value != annual_value for f in annual.values()):
                    return None, "annual-restatement-or-disagreement"
                records = [f for f in annual.values() if f.form in self.basis.annual_forms]
                originals = [f for f in records if 0 <= (date.fromisoformat(f.filed)-end).days <= 183]
                if not originals:
                    refused = "original-and-comparative-annual-required"
                    continue
                first = min(f.filed for f in originals)
                receipts, amounts = {}, []
                for (left, right), v in zip(((start, e1), (e1+one, e2), (e2+one, e3)), quarters, strict=True):
                    filings = table.get((left, right), {})
                    if not filings or any(not f or f.value != v for f in filings.values()):
                        break
                    receipts[(left, right)] = min(filings, key=lambda a: (filings[a].filed, a))
                    amounts.append(v)
                if len(amounts) != 3:
                    continue
                nine = table.get((start, e3), {})
                direct = table.get((e3+one, end), {})
                val = annual_value - sum(amounts)
                if any(not f or f.value != sum(amounts) for f in nine.values()) or any(
                        not f or f.value != val for f in direct.values()):
                    return None, "interim-restatement-or-scope-disagreement"
                # Original and subsequent comparative nine-month totals must both reproduce
                # all three singles. A lone later YTD could be on an unrelated restated basis.
                # Alternatively accept a matching explicit filed Q4. Record the actual bridges.
                first_nine = [f for f in nine.values() if f.filed <= first]
                later_nine = [f for f in nine.values() if f.filed > first]
                direct_q4 = [f for f in direct.values() if f.filed >= end.isoformat()]
                # Stronger than two comparative filings: the year and its Q4 or first
                # nine months are explicitly on the SAME accession. Every stored
                # single has already matched identical concept/currency/period facts.
                original_accns = {f.accn for f in originals}
                same_q4 = [f for f in direct_q4 if f.accn in original_accns]
                same_nine = [f for f in nine.values() if f.accn in original_accns]
                repeat = len({f.accn for f in records}) >= 2 and any(
                    f.filed >= (end + timedelta(days=330)).isoformat() for f in records)
                if same_q4 or same_nine:
                    bridge = [min(same_q4 or same_nine, key=lambda f: (f.filed, f.accn))]
                    bridge_kind = "original-year-and-printed-Q4" if same_q4 else "original-year-and-9m"
                elif not repeat:
                    refused = "original-and-comparative-annual-required"
                    continue
                elif direct_q4:
                    bridge = [min(direct_q4, key=lambda f: f.filed)]
                    bridge_kind = "reported-Q4"
                elif first_nine and later_nine:
                    bridge = [min(first_nine, key=lambda f: f.filed), max(later_nine, key=lambda f: f.filed)]
                    bridge_kind = "original-and-comparative-9m"
                else:
                    refused = "no-annual-vintage-bridge"
                    continue
                printed = direct_q4 and min(direct_q4, key=lambda f: (f.filed, f.accn))
                proof = {"source": "sec", "method": "filed-single-quarter" if printed else "annual-minus-three-proved-quarters",
                         "concept": tag, "currency": self.unit, "taxonomy": self.basis.taxonomy, "start": start.isoformat(),
                         "accn": printed.accn if printed else bridge[-1].accn, "bridge": bridge_kind,
                         "accessions": sorted({*receipts.values(), *(f.accn for f in records), *(f.accn for f in bridge),
                                               *((printed.accn,) if printed else ())})}
                results.append((printed.value if printed else val, proof))
        return (results[0], None) if results else (None, refused)


def extend(document, tw, payload, cik, now, *, adr=True, q4=True):
    """Updated document or None, changes (period/end/names/new), material refusal counts."""
    reasons = Holds()
    if not fin.foreign_filer(document) or document.get("market") != "US":
        return None, [], reasons
    sections = fin.read_sections(document)
    if any(len(book(sections[k])) != len(sections[k]) for k in fin.PERIOD_TYPES):
        reasons["duplicate-period"] = 1
        return None, [], reasons
    output = {k: book(deepcopy(sections[k])) for k in fin.PERIOD_TYPES}
    changes = twins(document, tw, sections, output, reasons) if adr else []
    basis = foreign.basis_of(document)
    if sum(b in (document.get("quality") or {}).get("issues", []) for b in foreign.BASES) != 1:
        basis = None
    facts = None
    # ADR may have supplied one of Q1..3 just now. Examine that exact view in this
    # same pass, not a second day's run. Fiscal labels of new Taiwan rows are unambiguous.
    periods = document
    if changes:
        periods = {k: deepcopy(document[k]) for k in fin.PERIOD_TYPES}
        for kind in fin.PERIOD_TYPES:
            section = periods[kind]
            original = {d: (fy, fq) for d, fy, fq in zip(section["end"], section.get("fy", []),
                        section.get("fq") or [None]*len(section["end"]), strict=True)}
            ordered = sorted(output[kind].values(), key=lambda row: row["end"])
            for row in ordered:
                day = row["end"]
                row["fy"], row["fq"] = original.get(day, (int(day[:4]), int(day[5:7]) // 3))
            periods[kind] = fin.write_section(ordered, sections["extras"][kind], kind == "quarterly")
    for _, end, parts in targets(periods) if q4 else ():
        if (not cik or not basis or not document.get("currency")
                or (payload is not None and not foreign.same_payload(payload, str(cik).zfill(10)))
                or (payload is None and not period_review.has_printed_q4(document["symbol"], cik, end))):
            reasons.note("unproved-cik-standard-or-currency", "quarterly", end)
            continue
        if facts is None and payload is not None:
            facts = Facts(payload, basis, document["currency"], now.date().isoformat())
        year = output["annual"][end]
        stored = output["quarterly"].get(end) or fin.period(end, {})
        reject = blocked(document, "quarterly", end)
        cells, receipts = {}, {}
        for name in AMOUNTS:
            if stored["values"].get(name) is not None:
                continue
            if name in reject or any(flagged(r) for r in (stored, year, *(output["quarterly"][d] for _, d in parts))):
                reasons.note("protected-period", "quarterly", end, name)
                continue
            a = year["values"].get(name)
            qs = [output["quarterly"][d]["values"].get(name) for _, d in parts]
            if a is None or any(v is None for v in qs):
                reasons.note("missing-stored-operands", "quarterly", end, name)
                continue
            proof, reason = (facts.prove(name, a, qs, [d for _, d in parts]+[end]) if facts else (None, "no-bulk-facts"))
            printed = period_review.printed_q4(document, cik, end, name, a, qs, [d for _, d in parts], now)
            if printed and (proof and proof[0] != printed[0] or reason in (
                    "discontinued-perimeter", "annual-restatement-or-disagreement", "interim-restatement-or-scope-disagreement")):
                proof, reason = None, "conflicting-filed-Q4"
            elif printed:
                proof, reason = printed, None
            if proof is None:
                if period_review.has_printed_q4(document["symbol"], cik, end) and reason in ("no-bulk-facts","missing-filed-operands"):
                    reason = "printed-quarter-does-not-match-stored-prior-periods-or-scope"
                reasons.note(reason, "quarterly", end, name)
                continue
            cells[name], receipts[name] = proof
        add(output["quarterly"], "quarterly", end, cells, "sec", receipts, changes)
    if not changes:
        return None, [], reasons
    # Preserve all original section columns, fiscal labels, quality revisions and unrelated metadata.
    # assemble recalculates fiscal labels for new dates; do not relabel an existing row.
    updated = foreign.assemble(document, sections, *[sorted(output[k].values(), key=lambda r: r["end"])
                               for k in ("annual", "quarterly")], document["symbol"], now)
    for kind in fin.PERIOD_TYPES:
        new_section, old_section = updated[kind], document[kind]
        for i, day in enumerate(old_section["end"]):
            j = new_section["end"].index(day)
            for key in ("fy", "fq"):
                if key in old_section:
                    new_section[key][j] = old_section[key][i]
    updated["source"] = document.get("source", fin.SOURCE_MIXED)  # exact added sources are on each cell
    if not foreign.keeps_stored_values(sections, fin.read_sections(updated)):
        raise ValueError("foreign history pass would alter an existing value or source")
    updated["quality"]["revisions"] = list(updated["quality"].get("revisions") or [])
    for kind, end, names, _ in changes:
        if kind != "quarterly":
            continue
        for name in names:
            row = output[kind][end]
            receipt = row["extra"][PROOF]["fields"][name]
            if receipt.get("accn"):
                record = fin.revision(period_review.Q4_KIND, kind, end, name, None, row["values"][name], now.date().isoformat())
                record.update(accn=receipt["accn"], source=receipt.get("url") or period_review.filed_url(cik, receipt["accn"]), currency=document["currency"], method=receipt["method"])
                updated["quality"].setdefault("revisions", []).append(record)
    return updated, changes, reasons

"""Repair *units*, not shares/EPS from an estimate. Compare the SAME filing, duration, issuer and USD share basis.

The net income / EPS relation only selects a cheap offline shortlist and rejects a contradictory filing. The
replacement itself must be the reported diluted weighted average, exactly 1000 times the stored count. No split,
ordinary-share/ADS conversion, class allocation or corporate action is inferred from adjacent observations.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import json
import re

from filed_eps_sign import at, filing_url, primary_name
from financial_basis_evidence import ACC, BASIC, BOTH, COMMON, EPS, NET, SH, day, finite, same
from sec_client import FetchError

KIND = "filed-share-unit"
FIELD = "dilutedShares"
BASIC_SH = "WeightedAverageNumberOfSharesOutstandingBasic"
COVER = "EntityCommonStockSharesOutstanding"
TAGS = {**dict.fromkeys((EPS, BOTH, BASIC), "USD/shares"), **dict.fromkeys((*NET, *COMMON), "USD"),
        SH: "shares", BASIC_SH: "shares"}
# A small explicit vocabulary of diluted (not basic, incremental, antidilutive or pro-forma) totals.
EXTENSION = "WeightedAverageNumberOfCommonAndCommonEquivalentSharesOutstanding"
LABEL = "weighted average number of common and common equivalent shares outstanding"
FREQUENCIES = ("annual", "quarterly")
MAX_ORIGINALS = 2


def candidates(doc):
    if (doc.get("market") != "US" or doc.get("currency") != "USD" or doc.get("foreignReporter")
            or doc.get("adrRatio") or doc.get("currencyHistory")
            or "split-check-pending" in ((doc.get("quality") or {}).get("issues") or [])):
        return
    for kind in FREQUENCIES:
        block = doc.get(kind) or {}
        vals, ends = block.get("values") or {}, block.get("end") or []
        for i, end in enumerate(ends):
            n, e, s = (at(vals.get(k), i) for k in ("netIncome", "epsDiluted", FIELD))
            # Screening only. Never write a rounded income/EPS quotient to a report.
            if not all(finite(v) and v for v in (n, e, s)) or s <= 0 or not 500 <= n/e/s <= 2000:
                continue
            actual = at(block.get("secEnd"), i) or end
            if not day(actual) or ends.count(end) != 1 or any(at(block.get(k), i) for k in ("epsClass", "secFilingBasis")):
                continue
            yield kind, i, end, actual, n, e, s


def group_facts(payload, cik, end, cutoff):
    """Collapsing duplicates must never let distinct accession numbers or YTD/quarter amounts mix."""
    if not str(cik).isdigit() or not 0 < int(cik) < 10**10 or str(payload.get("cik")).lstrip("0") != str(cik).lstrip("0"):
        return {}, {}
    facts = payload.get("facts") or {}
    groups, covers = defaultdict(lambda: defaultdict(set)), defaultdict(set)
    for tag, unit in {**TAGS, COVER: "shares"}.items():
        ns = "dei" if tag == COVER else "us-gaap"
        for p in ((facts.get(ns) or {}).get(tag, {}).get("units") or {}).get(unit, ()):
            if not isinstance(p, dict):
                continue
            a, s, d, f, v, form = (p.get(k) for k in ("accn", "start", "end", "filed", "val", "form"))
            if (not isinstance(a, str) or not ACC.fullmatch(a) or not day(f) or not day(d) or not d <= f <= cutoff
                    or not finite(v) or form not in ("10-Q", "10-Q/A", "10-K", "10-K/A")):
                continue
            if tag == COVER:
                if not s and end <= d and 0 <= (day(d) - day(end)).days <= 100 and v > 0:
                    covers[a].add(v)
            elif d == end and day(s) and s < d:
                groups[s, a, f, form][tag].add(v)
    return groups, covers


def inline_totals(body, cik):
    """Only a visible, non-dimensional shares fact with an unambiguous diluted denominator label and fiscal duration."""
    from filed_eps_xbrl import Inline

    if len(body) > 15_000_000 or "<ix:nonfraction" not in body.lower():
        return None
    p = Inline(allow_plain=True)
    p.feed(body)
    p.close()
    rows = []
    for label, ctx, name, unit, count in p.rows:
        context = p.contexts.get(ctx, {})
        if (not isinstance(name, str) or name.count(":") != 1 or name.split(":")[1] != EXTENSION
                or label.rstrip(":") != LABEL or p.units.get(unit, {}).get("measure") != ["xbrli:shares"]
                or context.get("members") or context.get("typed") or not day(context.get("startdate"))
                or not day(context.get("enddate")) or not context.get("identifier")
                or context["identifier"].lstrip("0") != str(cik).lstrip("0") or count <= 0):
            continue
        rows.append([context["startdate"], context["enddate"], count, ctx, name])
    return rows


class Originals:
    """Optional SEC extension-tag evidence; no extra workflow, fallbacks, or unbounded requests."""
    def __init__(self, fetch, cache):
        self.fetch, self.cache, self.left = fetch, cache, MAX_ORIGINALS

    def __call__(self, cik, accession):
        if accession not in self.cache and self.left and self.fetch:
            self.left -= 1
            try:
                index = self.fetch(filing_url(cik, accession, f"{accession}-index.htm"))
                name = primary_name(index, cik, accession)
                if name:
                    url = filing_url(cik, accession, name)
                    rows = inline_totals(self.fetch(url), cik)
                    if rows is not None:
                        self.cache[accession] = {"cik": cik, "url": url, "rows": rows}
            except (FetchError, OSError, RuntimeError, ValueError):
                self.left = 0  # SEC refusal/rate-limit/read error: do not attempt more originals this run
        entry = self.cache.get(accession) or {}
        if entry.get("cik") == cik and str(entry.get("url") or "").startswith(filing_url(cik, accession)):
            return entry
        return {}


def clear_basis(doc, start):
    # A mixed pre/post split basis is not a scale error, even for a split of exactly 1,000:1.
    events = (doc.get("split") or {}).get("events", [])
    return isinstance(events, list) and all(
        isinstance(x, list) and len(x) == 2 and day(x[0]) and finite(x[1]) and x[1] > 0 and x[0] < start for x in events)


def supports(eps, numerator, shares):
    return (all(finite(x) for x in (eps, numerator, shares)) and shares > 0 and eps * numerator > 0
            and abs(numerator/shares-eps) <= min(.00501, abs(eps)*.01))


def corroborated(support, shares):
    return bool(support) and all(isinstance(row, (list, tuple)) and len(row) == 2 and row[0] in (BASIC_SH, COVER)
                                 and finite(row[1]) and .8 * shares <= row[1] <= 1.2 * shares for row in support)


def evidence(doc, cell, payload, cik, cutoff, originals):
    kind, _, end, sec_end, net, eps, old = cell
    groups, covers = group_facts(payload, cik, sec_end, cutoff)
    span = (350, 380) if kind == "annual" else (80, 102)
    eligible = {k: v for k, v in groups.items() if (kind != "annual" or k[-1].startswith("10-K"))
                and span[0] <= (day(sec_end)-day(k[0])).days+1 <= span[1]}
    if len({k[0] for k in eligible}) != 1:
        return None
    new = old * 1000
    proofs = []
    for (start, a, filed, form), v in sorted(eligible.items(), key=lambda it: it[0][2], reverse=True):
        if not clear_basis(doc, start):
            return None
        if not (v.get(EPS, v.get(BOTH)) == {eps} and any(v[t] == {net} for t in NET)):
            continue
        if v.get(EPS) and v.get(BOTH) and v[EPS] != v[BOTH]:
            return None
        common = v.get(COMMON[0]) or v.get(COMMON[1])
        if common and not v.get(COMMON[0]) and v.get(BASIC, v.get(BOTH)) != {eps}:
            continue  # a basic numerator does not prove diluted EPS
        if common and len(common) != 1:
            return None
        numerator = next(iter(common)) if common else net
        if not supports(eps, numerator, new):
            continue
        if v.get(SH) and (len(v[SH]) != 1 or not same(next(iter(v[SH])), new)):
            return None
        peers = v.get(BASIC_SH) or set()
        if len(peers) > 1 or len(covers[a]) > 1:
            continue
        independent = [(BASIC_SH, x) for x in peers] + [(COVER, x) for x in covers[a]]
        if not corroborated(independent, new):
            continue
        totals = v.get(SH)
        tag, url, context = SH, filing_url(cik, a, f"{a}-index.htm"), None
        if not totals:
            note = originals(cik, a) if originals else {}
            matches = [r for r in note.get("rows", ()) if len(r) == 5 and r[:2] == [start, sec_end]]
            totals = {r[2] for r in matches}
            if not totals:
                continue
            tag, url, context = matches[0][4], note["url"], matches[0][3]
        if len(totals) != 1 or not same(next(iter(totals)), new):
            return None  # a different explicitly reported diluted total vetoes rather than averages competing evidence
        proofs.append(dict(symbol=doc["symbol"], cik=cik, accession=a, filed=filed, form=form, url=url, context=context,
                           start=start, secEnd=sec_end, numerator=numerator, storedNetIncome=net, eps=eps, reportedShares=new,
                           reportedTag=tag, corroboratingShares=independent, factor=1000))
    return proofs[0] if proofs else None


def restore(doc, cutoff):
    """A new Yahoo refresh may repeat the rejected unit. Reuse the exact receipt, never move it over a split/restatement."""
    revisions = (doc.get("quality") or {}).get("revisions") or ()
    fixed = None
    for kind, i, end, sec_end, net, eps, old in candidates(doc):
        for r in reversed(revisions):
            if (r.get("kind"), r.get("period"), r.get("end"), r.get("field"), r.get("old"), r.get("new")) != (
                    KIND, kind, end, FIELD, old, old * 1000):
                continue
            p = r.get("evidence") or {}
            a, cik, start = str(p.get("accession") or ""), str(p.get("cik") or ""), p.get("start")
            if (not ACC.fullmatch(a) or not re.fullmatch(r"\d{10}", cik) or not int(cik)
                    or not str(p.get("url") or "").startswith(filing_url(cik, a)) or not day(start)
                    or not day(p.get("filed")) or not start < sec_end <= p["filed"] <= cutoff or not clear_basis(doc, start)
                    or (p.get("symbol"), p.get("secEnd"), p.get("storedNetIncome"), p.get("eps"), p.get("reportedShares"),
                        p.get("factor")) != (doc.get("symbol"), sec_end, net, eps, old * 1000, 1000)
                    or not corroborated(p.get("corroboratingShares"), old * 1000)
                    or not supports(eps, p.get("numerator"), old * 1000)):
                continue
            if fixed is None:
                fixed = deepcopy(doc)
            fixed[kind]["values"][FIELD][i] = r["new"]
            break
    return fixed


def audit_files(out, ciks, archive, now, originals=None, write=None):
    """Cheap scan also catches solitary non-null cells. No extra companyfacts HTTP calls; all reads are pre-fetched."""
    counts = Counter(str(int(c)) for c in ciks.values() if str(c).isdigit())
    rows, cutoff = [], now.date().isoformat()
    for path in sorted(Path(out).glob("*.json")):
        if path.stem not in ciks:
            continue
        cik = str(ciks[path.stem]).zfill(10)
        if not re.fullmatch(r"\d{10}", cik) or not int(cik) or counts[str(int(cik))] != 1:
            continue
        try:
            with path.open() as stream:
                doc = json.load(stream)
        except (OSError, ValueError):
            continue  # preserve an unreadable existing file
        if not isinstance(doc, dict) or doc.get("symbol") != path.stem:
            continue
        cells = list(candidates(doc))
        if not cells:
            continue
        facts = archive.company_facts(cik)
        if not isinstance(facts, dict):
            continue
        changed = False
        for cell in cells:
            p = evidence(doc, cell, facts, cik, cutoff, originals)
            if not p:
                continue
            kind, i, end, _, _, _, old = cell
            rev = {"kind": KIND, "period": kind, "end": end, "field": FIELD, "old": old, "new": p["reportedShares"],
                   "seen": cutoff, "evidence": p}
            prev = doc.setdefault("quality", {}).setdefault("revisions", [])
            if not any((x.get("kind"), x.get("period"), x.get("end"), x.get("old"), x.get("new"), (x.get("evidence") or {}).get("accession"))
                       == (KIND, kind, end, old, rev["new"], p["accession"]) for x in prev):
                prev.append(rev)
            doc[kind]["values"][FIELD][i] = rev["new"]
            rows.append(rev)
            changed = True
        if write and changed:
            doc["generatedAt"] = now.isoformat().replace("+00:00", "Z")
            write(str(path), doc)
    return rows

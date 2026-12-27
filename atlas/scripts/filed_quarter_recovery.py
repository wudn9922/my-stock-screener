"""Recover a *missing* US fiscal quarter from filed evidence; citations survive later rotations.

No estimated EPS. Raw duration, issuer, legal-entity scope, form and share basis are distinct gates.
"""

from collections import Counter, defaultdict
from itertools import pairwise
from math import prod
from xml.etree.ElementTree import ParseError

import build_financials as fin
import filed_quarter_sources as src
from sec_history_heal import FILING_LIST_FROM as START, RECENT_FROM, insert_row

MIN_Q, MAX_Q = 80, 105
RECEIPT = "filedQuarter"
SCOPE_KIND = "filed-quarter-scope"
DURATION_KIND = "filed-quarter-duration"


def quarters(doc):
    block = doc.get("quarterly") or {}
    ends = block.get("end", [])
    actual = block.get("secEnd") or ends
    years, qs = block.get("fy") or [], block.get("fq") or []
    if not len(actual) == len(years) == len(qs) == len(ends) or ends != sorted(set(ends)):
        return []
    return [(e, a or e, y, q) for e, a, y, q in zip(ends, actual, years, qs, strict=True)]


def latest_missing(a, b):
    """Estimate the final missing fiscal end for queue priority; never date a filed value with it."""
    n = len(labels(a, b)) + 1
    step = round(src.days(a[1], b[1]) / n) if n >= 2 else MIN_Q
    return src.plus(b[1], -step)


def gap_era(a, b):
    """History-bearing intervals use the authenticated historical source provider.

    A mixed gap may include a 2025 quarter, but still needs the older submissions
    shards to authenticate the earlier dates. The scheduler prioritizes those mixed
    intervals ahead of all wholly historic intervals.
    """
    return "legacy" if src.plus(a[1], MIN_Q) < RECENT_FROM else "recent"


def mixed(a, b):
    return gap_era(a, b) == "legacy" and latest_missing(a, b) >= RECENT_FROM


def holes(doc, era=None):
    rows = quarters(doc)
    return [
        (a, b)
        for a, b in pairwise(rows)
        if src.days(a[1], b[1]) > 125
        and latest_missing(a, b) >= START
        and (era is None or era == gap_era(a, b))
    ]


def labels(a, b):
    if any(not isinstance(x[2], int) or x[3] not in (1, 2, 3, 4) for x in (a, b)):
        return []
    first, last = (x[2] * 4 + x[3] - 1 for x in (a, b))
    n = last - first
    if not 2 <= n <= 8 or not MIN_Q * n <= src.days(a[1], b[1]) <= MAX_Q * n:
        return []
    return [(i // 4, i % 4 + 1) for i in range(first + 1, last)]


def checked_split(doc, facts, fact):
    """A reported EPS restatement confirms the split basis; NEVER divide net income by units."""
    split = doc.get("split") or {}
    events = split.get("events")
    if not isinstance(events, list) or not isinstance(split.get("adjusted"), bool):
        return None
    try:
        later = sorted((d, float(r)) for d, r in events if d > fact.end)
        if any(not src.day(d) or not 0 < r < 100_000 for d, r in later):
            return None
    except (ValueError, TypeError):
        return None
    if not later:
        return fact
    if not split["adjusted"]:
        return None
    # Two actually filed per-unit observations on opposite sides of the known unit split(s).
    versions = [r for r in facts if not r.member and (r.tag, r.start, r.end) == (fact.tag, fact.start, fact.end)]
    before = {r.value for r in versions if r.filed < later[0][0]}
    after = [r for r in versions if r.filed >= later[-1][0]]
    if len(before) != 1 or len({v.value for v in after}) != 1 or not after:
        return None
    if abs(next(iter(before)) / prod(r for _, r in later) - after[0].value) > 0.0051:
        return None
    return max(after, key=lambda r: (r.filed, r.accession))


def supplement_units(doc, facts, class_verified=None):
    """Already-filed basic/diluted unit earnings. Only empty cells and an identifiable common-unit class."""
    if not class_verified:
        return 0
    tagged = [r for r in facts if any(r.tag in tags for tags in src.LP.values()) and not r.member]
    if not tagged:
        return 0
    by_end = defaultdict(list)
    for r in tagged:
        by_end[r.end].append(r)
    changed = 0
    for kind in ("quarterly", "annual"):
        section = doc[kind]
        annual = kind == "annual"
        ends = section["end"]
        lo, hi = (350, 380) if annual else (MIN_Q - 1, MAX_Q - 1)
        for i in range(len(ends) - 1, -1, -1):
            label = ends[i]
            end = (section.get("secEnd") or ends)[i] or label
            prior = ((section.get("secEnd") or ends)[i - 1] or ends[i - 1]) if i else None
            for field, tags in src.LP.items():
                col = section["values"].get(field, [None] * len(ends))
                if col[i] is not None:
                    continue
                group = [
                    r
                    for r in by_end[end]
                    if r.tag in tags
                    and lo <= src.days(r.start, r.end) <= hi
                    and (not annual or r.form.startswith("10-K"))
                    and (not prior or src.days(prior, end) > hi + 14 or src.days(prior, r.start) == 1)
                ]
                if not group or len({r.start for r in group}) != 1:
                    continue
                newest = max(group, key=lambda r: (r.filed, r.accession, -tags.index(r.tag)))
                if len({r.value for r in group if r.accession == newest.accession}) != 1:
                    continue
                chosen = checked_split(doc, group, newest)
                if (
                    chosen is None
                    or fin.refuted(doc, kind, label, field, chosen.value)
                    or (not any(e[0] > end for e in doc["split"]["events"]) and len({r.value for r in group}) > 1)
                ):
                    continue
                proof = class_verified(chosen)
                if not isinstance(proof, dict) or not proof:
                    continue
                section["values"].setdefault(field, col)[i] = chosen.value
                receipts = section.setdefault("filedUnitEps", [None] * len(ends))
                receipts[i] = {
                    **(receipts[i] or {}),
                    field: {
                        **proof,
                        "tag": chosen.tag,
                        "accession": chosen.accession,
                        "start": chosen.start,
                        "end": end,
                        "filed": chosen.filed,
                        "unit": "USD/shares",
                    },
                }
                changed += 1
    return changed


def values_at(doc, facts, start, filing, multiple_listings):
    result, selected = {}, {}
    for field, tags in {**src.AMOUNTS, **src.PER_SHARE}.items():
        if field in src.PER_SHARE and multiple_listings:
            continue
        offered = tuple(t for t in tags if t in (doc.get("secConcepts") or {}).get(field, ()))
        chosen = src.unique(facts, offered or tags, start, filing.end, filing.accession)
        # The sole ASC 606 fact can be fees/commissions rather than the issuer's total (banks/REITs).
        if chosen and field == "revenue" and chosen.tag not in ("Revenues", "SalesRevenueNet") and not offered:
            q = doc.get("quarterly") or {}
            anchors = {
                end: val
                for end, val in zip(
                    q.get("end", ()),
                    (q.get("values") or {}).get(field, ()),
                    strict=False,
                )
                if val is not None
            }
            matched = {
                r.end
                for r in facts
                if r.tag == chosen.tag
                and not r.member
                and r.value == anchors.get(r.end)
                and MIN_Q - 1 <= src.days(r.start, r.end) <= MAX_Q - 1
            }
            if not matched:
                chosen = None
        if chosen and field in src.PER_SHARE:
            chosen = checked_split(doc, facts, chosen)
        if chosen and not fin.refuted(doc, "quarterly", filing.end, field, chosen.value):
            result[field], selected[field] = chosen.value, chosen.tag
    return result, selected


def comparatives(doc, facts, listing, start, filing, multi):
    """Companyfacts can omit the original but contain its exact 3-month comparative in a later 10-Q."""
    if not listing.valid:
        return {}, {}, {}
    issuances = {
        f.accession: f
        for f in listing.rows
        if f.form == filing.form
        and f.end > filing.end
        and f.filed >= filing.filed
        and src.days(filing.end, f.end) <= 3 * 380
    }
    out, tags, where = {}, {}, {}
    groups = defaultdict(list)
    for fact in facts:
        if (
            fact.accession in issuances
            and fact.filed == issuances[fact.accession].filed
            and fact.start == start
            and fact.end == filing.end
        ):
            groups[fact.accession].append(fact)
    for field in {**src.AMOUNTS, **src.PER_SHARE}:
        choices = []
        for a, reported in groups.items():
            f = issuances[a]
            counterpart = src.Filing(f.cik, filing.end, a, f.form, f.filed, f.primary)
            vals, used = values_at(doc, reported, start, counterpart, multi)
            if field in vals:
                choices.append((vals[field], used[field], f))
        if choices and len({(v, t) for v, t, _ in choices}) == 1:
            val, tag, f = max(choices, key=lambda row: row[2].filed)
            out[field], tags[field], where[field] = (
                val,
                tag,
                {"accession": f.accession, "source": f.url()},
            )
    return out, tags, where


def comparative_dates(cf, listing, low, high):
    """A filer can disclose pre-IPO quarters in a *later* 10-Q, without an original for that quarter."""
    if not listing.valid:
        return {}, {}
    admitted = {f.accession: f for f in listing.rows if f.form in ("10-Q", "10-K")}
    groups = defaultdict(lambda: defaultdict(list))
    for r in cf:
        f = admitted.get(r.accession)
        if (
            f
            and f.filed == r.filed
            and f.form == r.form
            and not r.member
            and low < r.end < high
            and MIN_Q - 1 <= src.days(r.start, r.end) <= MAX_Q - 1
            and r.end < f.end
            and src.days(r.end, f.end) <= 3 * 380
            and r.tag in src.TAGS
        ):
            groups[r.end][f.accession].append(r)
    return groups, admitted


def comparative_row(doc, candidates, issuances, start, end, multi):
    per_field = defaultdict(list)
    for accession, group in candidates.items():
        f = issuances[accession]
        dated = src.Filing(f.cik, end, accession, f.form, f.filed, f.primary)
        # Dates must match the adjacent quarters, not merely be within three months.
        values, tags = values_at(doc, group, start, dated, multi)
        for k in values:
            per_field[k].append((values[k], tags[k], f))
    values, tags, proofs = {}, {}, {}
    for k, rows in per_field.items():
        if len({(v, t) for v, t, _ in rows}) != 1:
            continue
        value, tag, f = max(rows, key=lambda row: row[2].filed)
        values[k], tags[k] = value, tag
        proofs[k] = {
            "accession": f.accession,
            "source": f.url(),
            "filedReportEnd": f.end,
        }
    return values, tags, proofs


def proven_quarter_revenue(block, i):
    """A dated filing receipt is stronger than an apparent arithmetic identity."""
    def row(key):
        values = block.get(key) or []
        return (values[i] or {}) if i < len(values) else {}

    filed, basis = row(RECEIPT), row("secFilingBasis")
    return bool("revenue" in (filed.get("fields") or {})
                or basis.get("nineMonthAccn") and ("revenue" in (basis.get("q4Evidence") or {})
                or "revenue" in (basis.get("reportedFields") or [])))


def potential_duration(doc):
    """All recent Q2–Q4 receipts, not ticker/size/outlier-specific. Exclude quarters lacking dated neighbours."""
    sec = doc.get("quarterly") or {}
    rows = quarters(doc)
    col = (sec.get("values") or {}).get("revenue") or []
    return [
        (i, r, src.plus(rows[i - 1][1], 1), col[i])
        for i, r in enumerate(rows)
        if i
        and i < len(col)
        and r[0] >= RECENT_FROM
        and r[3] in (2, 3, 4)
        and isinstance(col[i], (int, float))
        and MIN_Q <= src.days(rows[i - 1][1], r[1]) <= MAX_Q
        and not proven_quarter_revenue(sec, i)
    ]


def correct_duration(doc, cf, cik):
    """Correct only when the stored amount *equals* a filed YTD, and the same filing has a distinct direct quarter."""
    corrected = 0
    for i, (label, end, fy, fq), start, old in potential_duration(doc):
        known = tuple((doc.get("secConcepts") or {}).get("revenue") or ())
        tags = tuple(t for t in src.AMOUNTS["revenue"] if t in known) or (
            "Revenues",
            "SalesRevenueNet",
        )
        candidates = []
        for r in cf:
            if (
                r.member
                or r.tag not in tags
                or r.end != end
                or r.value != old
                or r.fy != fy
                or r.fp != ("FY" if fq == 4 else f"Q{fq}")
                or r.form != ("10-K" if fq == 4 else "10-Q")
                or not 0 < src.days(end, r.filed) <= 110
                or not MIN_Q * fq - 1 <= src.days(r.start, end) <= MAX_Q * fq - 1
            ):
                continue
            actual = src.unique(cf, (r.tag,), start, end, r.accession)
            versions = src.unique(cf, (r.tag,), start, end)
            if (
                actual
                and versions
                and versions.value == actual.value
                and actual.value != old
                and not any(
                    x.value == old for x in cf if x.tag in src.AMOUNTS["revenue"] and x.end == end and x.start == start
                )
                and not fin.refuted(doc, "quarterly", label, "revenue", actual.value)
            ):
                candidates.append((r, actual))
        if candidates and len({(x.value, x.tag) for _, x in candidates}) == 1:
            ytd, actual = max(candidates, key=lambda pair: pair[0].filed)
            filing = src.Filing(cik, end, ytd.accession, ytd.form, ytd.filed, "")
            doc["quality"].setdefault("revisions", []).append(
                {
                    "kind": DURATION_KIND,
                    "period": "quarterly",
                    "end": label,
                    "field": "revenue",
                    "old": old,
                    "new": actual.value,
                    "concept": actual.tag,
                    "reason": "filed-ytd-stored-in-single-quarter",
                    "ytdStart": ytd.start,
                    "quarterStart": start,
                    "source": filing.url(),
                    "accession": actual.accession,
                    "seenAt": actual.filed,
                }
            )
            doc["quarterly"]["values"]["revenue"][i] = actual.value
            corrected += 1
    return corrected


def cumulative(facts, prev, end, fq, accession):
    """Two directly filed totals with identical FY start, concept, accession and entity. No EPS."""
    if fq == 1:
        return {}, {}  # one directly reported Q1 is not a difference
    out, tags = {}, {}
    for name, concepts in src.AMOUNTS.items():
        choices = []
        for r in facts:
            if (
                r.tag not in concepts
                or r.member
                or r.end != end
                or r.accession != accession
                or not (MIN_Q * fq - 1 <= src.days(r.start, end) <= MAX_Q * fq - 1)
            ):
                continue
            before = src.unique(facts, (r.tag,), r.start, prev, r.accession)
            after = src.unique(facts, (r.tag,), r.start, end, r.accession)
            if before and after and MIN_Q * (fq - 1) - 1 <= src.days(r.start, prev) <= MAX_Q * (fq - 1) - 1:
                choices.append((after.value - before.value, r.tag))
        if len({v for v, _ in choices}) == 1:
            out[name], tags[name] = choices[0]
    return out, tags


def wrong_scope_candidates(doc):
    annual, quarter = doc.get("annual") or {}, doc.get("quarterly") or {}

    def rev(block):
        return (block.get("values") or {}).get("revenue") or []

    years = dict(zip(annual.get("end", ()), rev(annual), strict=False))
    return [
        (i, day, years[day], v)
        for i, (day, fq, v) in enumerate(
            zip(
                quarter.get("end", ()),
                quarter.get("fq", ()),
                rev(quarter),
                strict=False,
            )
        )
        if day >= "2024-01-01"
        and fq == 4
        and isinstance(v, (int, float))
        and v < 0
        and isinstance(years.get(day), (int, float))
        and years[day] > 0
        and not proven_quarter_revenue(quarter, i)
    ]


def protect_scope(doc, original, filing):
    """A negative number is NOT evidence. Match the exact bad arithmetic to a named, different legal entity."""
    corrected = 0
    q = doc["quarterly"]
    for i, end, annual, old in wrong_scope_candidates(doc):
        if (
            not i
            or q["fq"][i - 1] != 3
            or q["fy"][i - 1] != q["fy"][i]
            or not MIN_Q <= src.days(q["end"][i - 1], end) <= MAX_Q
        ):
            continue
        prior = q["end"][i - 1]
        for other in original:
            if (
                not other.member
                or other.tag not in src.AMOUNTS["revenue"]
                or other.end != prior
                or not 251 <= src.days(other.start, prior) <= 288
                or annual - other.value != old
            ):
                continue
            own = src.unique(original, (other.tag,), other.start, prior, other.accession)
            if not own or own.value == other.value:
                continue
            doc["quality"].setdefault("revisions", []).append(
                {
                    "kind": SCOPE_KIND,
                    "period": "quarterly",
                    "field": "revenue",
                    "end": end,
                    "old": old,
                    "new": None,
                    "reason": "annual-minus-different-legal-entity-ytd",
                    "source": filing.url(),
                    "accession": filing.accession,
                    "concept": other.tag,
                    "foreignMember": other.member,
                    "otherEntityYtd": other.value,
                    "consolidatedYtd": own.value,
                    "ytdEnd": prior,
                    "annual": annual,
                    "seenAt": filing.filed,
                }
            )
            q["values"]["revenue"][i] = None
            corrected += 1
            break
    return corrected


def restore_refuted(doc):
    for r in (doc.get("quality") or {}).get("revisions", []):
        if r.get("kind") not in (SCOPE_KIND, DURATION_KIND):
            continue
        q = doc.get("quarterly") or {}
        if r.get("end") in q.get("end", ()):
            i = q["end"].index(r["end"])
            col = (q.get("values") or {}).get("revenue") or []
            if i < len(col) and col[i] == r.get("old"):
                col[i] = r.get("new")
    return doc


def cf_filings(cf, cik, a, b):
    """Only the original current-fiscal-period fact; SEC stamps comparison years with the later filing's FY/FP."""
    found = {}
    for r in cf:
        if (
            r.tag not in src.TAGS
            or not a[1] < r.end < b[1]
            or not 0 < src.days(r.end, r.filed) <= 110
            or (r.fy, r.fp) not in {(y, "FY" if q == 4 else f"Q{q}") for y, q in labels(a, b)}
            or r.form not in ("10-Q", "10-K")
            or r.form == "10-K"
            and r.fp != "FY"
        ):
            continue
        found[r.accession] = src.Filing(cik, r.end, r.accession, r.form, r.filed, "")
    return list(found.values())


def local_complete(doc, cf, cik, multi, era=None):
    """A fully dated, unambiguous recent original in companyfacts needs no HTTP at all.

    Historic missing periods additionally require the actual submissions list and lifecycle
    proof (not even a direct companyfacts observation proves it belongs to today's issuer).
    """
    if era != "legacy" and wrong_scope_candidates(doc):
        return False
    for a, b in holes(doc, era):
        if src.plus(a[1], MIN_Q) < RECENT_FROM:
            return False
        expected, fs = (
            labels(a, b),
            sorted(cf_filings(cf, cik, a, b), key=lambda f: f.end),
        )
        ends = [a[1], *(f.end for f in fs), b[1]]
        if (
            not expected
            or len(expected) != len(fs)
            or any(not MIN_Q <= src.days(x, y) <= MAX_Q for x, y in pairwise(ends))
        ):
            return False
        for prev, f in zip(ends, fs, strict=False):
            values, _ = values_at(doc, cf, src.plus(prev, 1), f, multi)
            if not {"revenue", "netIncome"} <= values.keys():
                return False
    return True


def historical_cumulative(doc, facts, prev, f, fq):
    """One accession and one concept, same entity/USD and fiscal-year start on both totals.

    Do not reuse a potentially broader/narrower ASC 606 concept just because its difference
    happens to be plausible. A stored revenue concept (or a whole-company revenue tag) anchors
    scope; a non-additive, per-share or member fact can never participate in subtraction.
    """
    values, tags = cumulative(facts, prev, f.end, fq, f.accession)
    for name in tuple(values):
        offered = set((doc.get("secConcepts") or {}).get(name, ())) & set(src.AMOUNTS[name])
        if (
            offered and tags[name] not in offered
            or name == "revenue" and not offered and tags[name] not in ("Revenues", "SalesRevenueNet")
            or fin.refuted(doc, "quarterly", f.end, name, values[name])
        ):
            del values[name], tags[name]
    return values, tags


def subsequent_shell_transition(listing, end):
    return any(
        (event if src.day(event) else filed) > end
        for form, filed, event, _, items in listing.other_forms
        if form in ("8-K", "8-K/A") and "5.06" in items.replace(";", " ").replace(",", " ").split()
    )


def historical_lifecycle(listing, f, focus, facts):
    """Prove a non-shell issuer and contemporary public-security evidence.

    Older forms may lack the newer DEI exchange tags. Do not infer IPO dates merely
    from 10-K/10-Q filings: a non-shell registrant can be an unlisted REIT, and an
    earlier positive public float alone can reflect a shell's public securities.
    """
    shell = focus.get("EntityShellCompany", "").strip().lower()
    if shell in ("true", "yes", "1"):
        return "predecessor", {}
    if subsequent_shell_transition(listing, f.end):
        return "predecessor", {}
    exchange = focus.get("SecurityExchangeName", "").strip().upper()
    if exchange in ("NONE", "N/A", "NA", "NO EXCHANGE", "NOT APPLICABLE"):
        return "pre-listing", {}
    registered = [
        (filed, acc)
        for form, filed, _, acc, _ in listing.other_forms
        if form.startswith(("8-A12B", "8-A12G", "10-12B", "10-12G"))
    ]
    withdrawn = [
        filed
        for form, filed, _, _, _ in listing.other_forms
        if form in ("25", "25-NSE", "15-12B", "15-12G")
    ]
    prior, prior_acc = max((r for r in registered if r[0] <= f.end), default=("", ""))
    cancelled = max((d for d in withdrawn if d <= f.end), default="")
    named_exchange = exchange.startswith(
        ("NYSE", "NASDAQ", "AMEX", "CBOE", "BATS", "IEX", "NEW YORK STOCK EXCHANGE", "AMERICAN STOCK EXCHANGE")
    )
    if prior <= cancelled and (cancelled or any(d > f.end for d, _ in registered)):
        # A later exchange registration might be an additional security class rather
        # than an IPO. A cover reporting an exchange as of filing day cannot date
        # the listing at the earlier quarter end. Hold without claiming known IPO.
        return "unproven", {}
    if shell not in ("false", "no", "0"):
        return "unproven", {}  # missing DEI cannot certify a non-shell
    proof = {"shellCompany": False}
    if focus.get("coverSource"):
        proof["coverSource"] = focus["coverSource"]
    if named_exchange:
        return None, {**proof, "exchange": exchange}
    if prior > cancelled:
        return None, {**proof, "registration": prior, "registrationAccession": prior_acc}
    # Historic taxonomies did not always tag the cover exchange. Require a positive
    # filed public-float amount dated at or before this quarter and attributable to
    # an actual listed 10-K; an after-the-fact share count says nothing about an IPO.
    annuals = {r.accession: r for r in listing.rows if r.form == "10-K"}
    floats = [
        r for r in facts
        if r.tag == src.PUBLIC_FLOAT
        and r.form == "10-K"
        and not r.member
        and r.start == r.end
        and 0 <= src.days(r.end, f.end) <= 380
        and r.value > 0
        and r.accession in annuals
        and annuals[r.accession].filed == r.filed
        and r.filed <= src.plus(f.end, 380)
    ]
    if not floats:
        return "unproven", {}
    latest = max(floats, key=lambda r: (r.end, r.filed))
    return None, {
        **proof,
        "publicFloat": latest.value,
        "floatDate": latest.end,
        "floatAccession": latest.accession,
    }


def historical_covered(listing, a, b):
    # An unexamined later submissions shard can hide a reverse merger or change
    # in shell-company status (8-K item 5.06). Inspect through the latest filing
    # before assigning an old accounting period to the current issuer.
    return listing.valid and listing.last >= b[1] and listing.covered(a[1], listing.last)


def historical_list_reason(listing, a, b):
    """Do not queue a period outside the complete available SEC manifest."""
    if historical_covered(listing, a, b):
        return None
    if not listing.valid or listing.missing_pages(a[1], max(b[1], listing.last)):
        return "filing-list-pending"
    return "unproven"


def historical_neighbours(listing, a, b):
    """Both bracketing fiscal anchors must have actual listed filings, not dates inferred from stored rows."""
    for row in (a, b):
        form = "10-K" if row[3] == 4 else "10-Q"
        neighbours = [r for r in listing.rows if r.end == row[1]]
        if any(r.form.startswith(("10-QT", "10-KT")) for r in neighbours):
            return "calendar-change"
        if not any(r.form == form for r in neighbours):
            return "unproven"
    return None


def historical_period(doc, cf, listing, a, b, fy, fq, prev, end, f, multi, read):
    """One genuinely missing historical fiscal quarter; no comparative-only reconstruction."""
    if reason := historical_list_reason(listing, a, b):
        return None, reason
    if reason := historical_neighbours(listing, a, b):
        return None, reason
    if not 0 < src.days(f.end, f.filed) <= 110:
        return None, "year-recast"
    if subsequent_shell_transition(listing, f.end):
        return None, "predecessor"
    original = read(f)
    if original is None:
        return None, "unproven"
    original_facts, focus, source = original
    if (
        focus.get("DocumentFiscalYearFocus") != str(fy)
        or focus.get("DocumentFiscalPeriodFocus") != ("FY" if fq == 4 else f"Q{fq}")
    ):
        return None, "calendar-change"
    reason, identity = historical_lifecycle(listing, f, focus, [*cf, *original_facts])
    if reason:
        return None, reason
    start = src.plus(prev, 1)
    # Direct original reporting wins; companyfacts from that same accession may supply
    # unambiguous missing tags. Split checks may inspect actually filed other versions,
    # but never manufacture EPS from a denominator or an annual difference.
    filed = [r for r in cf if r.accession == f.accession and r.form == f.form and r.filed == f.filed]
    local_values, _ = values_at(doc, filed, start, f, multi)
    xml_values, _ = values_at(doc, original_facts, start, f, multi)
    if any(k in local_values and local_values[k] != v for k, v in xml_values.items()):
        return None, "conflict"
    combined = [*filed, *original_facts]
    # Re-run concept conflict checks on the combined facts so an incompatible tag
    # in one representation cannot be hidden by a partial value in the other.
    values, chosen = values_at(doc, combined, start, f, multi)
    if any(k not in values or values[k] != v for k, v in (local_values | xml_values).items()):
        return None, "conflict"
    methods = {
        k: "filed-xbrl" if k in xml_values else "companyfacts"
        for k in chosen
    }
    if "revenue" not in values or "netIncome" not in values:
        extra, tags = historical_cumulative(doc, combined, prev, f, fq)
        if any(k in values and values[k] != v for k, v in extra.items()):
            return None, "conflict"
        for k in extra.keys() - values.keys():
            values[k], chosen[k], methods[k] = extra[k], tags[k], "same-filing-ytd-difference"
    if not {"revenue", "netIncome"} & values.keys():
        return None, "unproven"
    method = next(m for m in ("same-filing-ytd-difference", "filed-xbrl", "companyfacts") if m in methods.values())
    return (values, {
        "cik": f.cik, "form": f.form, "accession": f.accession, "source": source,
        "start": start, "end": end, "method": method, "fields": chosen, "fieldMethods": methods,
        "identity": identity,
    }), None


def recover(doc, cf, listing, read_original, multi=False, cik=None, *, era=None, _only=None):
    """Mutate only after evidence passes. Source skips/errors never become filing-absence confirmations."""
    counts, reasons, absent = Counter(), {}, {}
    cik = cik or (listing.rows[0].cik if listing.valid and listing.rows else None)
    originals = {}

    def read(f):
        if f.end >= RECENT_FROM and not src.PRIMARY.fullmatch(f.primary):
            return None
        if f.accession not in originals:
            value = read_original(f)
            try:
                if isinstance(value, src.ParsedOriginal):
                    originals[f.accession] = (value.facts, value.focus, f.document_url(value.filename))
                elif isinstance(value, src.Original):
                    originals[f.accession] = (*src.parse_xml(value.blob, f), value.url(f))
                else:
                    originals[f.accession] = (
                        (*src.parse_xml(value, f), f.url(True))
                        if value and f.end >= RECENT_FROM else None
                    )
            except (ValueError, ParseError):
                originals[f.accession] = None
        return originals[f.accession]

    processed = set()
    for a, b in holes(doc, era):
        target = f"q:{a[0]}/{b[0]}"
        if _only is not None and target not in _only:
            continue
        processed.add(target)
        expected = labels(a, b)
        if not expected:
            reasons[target] = "calendar-change"
            continue
        historical = gap_era(a, b) == "legacy"
        if historical and (reason := historical_list_reason(listing, a, b) or historical_neighbours(listing, a, b)):
            reasons[target] = reason
            continue
        filings = defaultdict(list)
        entries = listing.rows if listing.valid else cf_filings(cf, cik, a, b) if cik else []
        for f in entries:
            if a[1] < f.end < b[1]:
                filings[f.end].append(f)
        later, issuances = (
            comparative_dates(cf, listing, a[1], b[1])
            if not historical and len(filings) < len(expected)
            else ({}, {})
        )
        dates = set(filings) | set(later)
        if len(dates) != len(expected):
            if not dates and all(fq != 4 for _, fq in expected) and listing.no_quarter(a[1], b[1]):
                reasons[target] = "no-filed-period"
                absent[target] = {
                    "cik": listing.rows[0].cik,
                    "from": listing.first,
                    "through": listing.last,
                    "previous": a[0],
                    "next": b[0],
                    "previousFiledEnd": a[1],
                    "nextFiledEnd": b[1],
                    "form": "10-Q",
                    **({"coverageEvidence": "complete-submissions-v1"} if historical else {}),
                }
            else:
                reasons[target] = "unproven" if historical else "filing-list-pending"
            continue
        ends = [a[1], *sorted(dates), b[1]]
        if any(not MIN_Q <= src.days(left, right) <= MAX_Q for left, right in pairwise(ends)):
            reasons[target] = "calendar-change"
            continue
        for j, (fy, fq) in enumerate(expected, 1):
            prev, end = ends[j - 1 : j + 1]
            if end < START:
                reasons[target] = "unproven"
                continue
            if end not in filings:
                start = src.plus(prev, 1)
                values, chosen, proofs = comparative_row(doc, later[end], issuances, start, end, multi)
                if not {"netIncome", "revenue"} & values.keys():
                    reasons[target] = "filing-list-pending"
                    continue
                source = proofs["revenue"] if "revenue" in proofs else proofs["netIncome"]
                f = issuances[source["accession"]]
                receipt = {
                    "cik": f.cik,
                    "form": f.form,
                    **source,
                    "start": start,
                    "end": end,
                    "method": "companyfacts-comparative",
                    "fields": chosen,
                    "comparativeFilings": proofs,
                }
                insert_row(
                    doc,
                    "quarterly",
                    {"end": end, "values": values, "extra": {RECEIPT: receipt}},
                    {"fy": fy, "fq": fq},
                )
                counts.update({"companyfacts-comparative": 1, "quarters": 1, "cells": len(values)})
                continue
            # An actual later shell transition identifies predecessor periods even
            # when the predecessor filing also has an amendment. It does not grant
            # permission to accept that amendment or the shell's reported amounts.
            if end < RECENT_FROM and subsequent_shell_transition(listing, end):
                reasons[target] = "predecessor"
                continue
            # Never use an older 10-Q in place of an amendment or transition report.
            fs = filings[end]
            if len(fs) != 1 or fs[0].form != ("10-K" if fq == 4 else "10-Q"):
                reasons[target] = "year-recast"
                continue
            f = fs[0]
            if end < RECENT_FROM:
                result, reason = historical_period(doc, cf, listing, a, b, fy, fq, prev, end, f, multi, read)
                if reason:
                    reasons[target] = reason
                    continue
                values, receipt = result
                insert_row(
                    doc, "quarterly",
                    {"end": end, "values": values, "extra": {RECEIPT: receipt}},
                    {"fy": fy, "fq": fq},
                )
                counts.update({"quarters": 1, "cells": len(values), receipt["method"]: 1})
                continue
            if not f.primary and not any(
                (r.fy, r.fp) == (fy, "FY" if fq == 4 else f"Q{fq}")
                for r in cf
                if r.accession == f.accession and r.end == f.end
            ):
                reasons[target] = "calendar-change"
                continue
            start = src.plus(prev, 1)
            values, chosen = values_at(doc, cf, start, f, multi)
            method, sources = "companyfacts", {}
            if "revenue" not in values or "netIncome" not in values:
                extras, tags, where = comparatives(doc, cf, listing, start, f, multi)
                if not any(k in values and values[k] != v for k, v in extras.items()):
                    for k in extras.keys() - values.keys():
                        values[k], chosen[k], sources[k] = extras[k], tags[k], where[k]
            if "netIncome" not in values or "revenue" not in values:
                instance = read(f)
                if instance is not None:
                    facts, focus, source = instance
                    if focus.get("DocumentFiscalYearFocus") != str(fy) or focus.get("DocumentFiscalPeriodFocus") != (
                        "FY" if fq == 4 else f"Q{fq}"
                    ):
                        reasons[target] = "calendar-change"
                        continue
                    xml_values, xml_tags = values_at(doc, facts, start, f, multi)
                    if any(k in values and values[k] != v for k, v in xml_values.items()):
                        reasons[target] = "conflict"
                        continue
                    values.update(xml_values)
                    chosen.update(xml_tags)
                    method = "filed-xbrl"
                elif f.primary:
                    more, mtags = cumulative(cf, prev, end, fq, f.accession)
                    if any(k in values and values[k] != v for k, v in more.items()):
                        reasons[target] = "conflict"
                        continue
                    for k in more.keys() - values.keys():
                        if not fin.refuted(doc, "quarterly", end, k, more[k]):
                            values[k], chosen[k] = more[k], mtags[k]
                            method = "same-filing-ytd-difference"
            if not {"revenue", "netIncome"} & values.keys():
                reasons[target] = "filing-list-pending"
                continue
            receipt = {
                "cik": f.cik,
                "form": f.form,
                "accession": f.accession,
                "source": source if method == "filed-xbrl" else f.url(),
                "start": start,
                "end": end,
                "method": method,
                "fields": chosen,
                **({"comparativeFilings": sources} if sources else {}),
            }
            insert_row(
                doc,
                "quarterly",
                {"end": end, "values": values, "extra": {RECEIPT: receipt}},
                {"fy": fy, "fq": fq},
            )
            counts["quarters"] += 1
            counts["cells"] += len(values)
            counts[method] += 1
    if counts["quarters"]:
        # A recovered row can split an old multi-quarter gap. Re-evaluate the narrower intervals now,
        # rather than publishing stale bounds in usSecGaps and silently changing the index on the next run.
        remaining = {f"q:{a[0]}/{b[0]}" for a, b in holes(doc)}
        shrinking = {
            k
            for k in remaining - processed
            if any(a[2 : a.index("/")] <= k[2 : k.index("/")] and k.split("/")[1] <= a.split("/")[1] for a in processed)
        }
        reasons = {k: v for k, v in reasons.items() if k in remaining}
        absent = {k: v for k, v in absent.items() if k in remaining}
        if shrinking:
            extra, why, proven_absent = recover(
                doc, cf, listing, read_original, multi, cik, _only=shrinking,
                era=None if era == "legacy" else era,
            )
            counts.update(extra)
            reasons.update(why)
            absent.update(proven_absent)
    pending = wrong_scope_candidates(doc) if _only is None and era != "legacy" else []
    # Only the company's next comparable Q3 can establish which prior-year YTD was subtracted.
    for _, end, _, _ in pending:
        for f in sorted(listing.rows, key=lambda f: (f.end, f.filed), reverse=True):
            if not 245 <= src.days(end, f.end) <= 292 or f.form != "10-Q":
                continue
            instance = read(f)
            if instance:
                counts["scopeCorrections"] += protect_scope(doc, instance[0], f)
    if counts["quarters"]:
        doc["quality"]["quarters"] = len(doc["quarterly"]["end"])
    return counts, reasons, absent

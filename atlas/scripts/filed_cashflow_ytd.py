"""Fill *empty* domestic single-quarter cash flows from two as-filed cumulative facts.

An all-company USD fact in the nightly XBRL archive is not necessarily the original
version. Bind both sides to the issuer's own unamended, current-period 10-Q / 10-K.
Never subtract a comparative, a continuing-operations line or an "other" capex line.
"""

from collections import Counter, defaultdict
from datetime import timedelta
from typing import NamedTuple

import build_financials as fin
import filed_cashflow_covers as cover
from financial_basis_evidence import ACC, day, finite
from refresh_sec_eps_gaps import eligible

TAGS = {
    "operatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ),
}
# Full, ordinary 52/53-week reporting years only, not stub or transition reports.
DURATIONS = {1: (80, 120), 2: (160, 205), 3: (245, 295), 4: (350, 380)}
PROOF = "secCashflowYtd"
PENDING = "secCashflowYtdPending"


class Fact(NamedTuple):
    tag: str
    start: str
    end: str
    accn: str
    filed: str
    form: str
    fy: int
    fp: str
    value: float


def at(column, i):
    return column[i] if isinstance(column, list) and 0 <= i < len(column) else None


def duration(start, end, n):
    lo, hi = DURATIONS[n]
    return lo <= (day(end) - day(start)).days + 1 <= hi


def index(facts, cutoff):
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    lookup = defaultdict(list)
    latest = {}
    # A later accession can repeat an identical comparative. A fiscal year or
    # an fp label alone does not make that comparative the report's own period.
    for tag in ("Assets", *(tag for tags in TAGS.values() for tag in tags)):
        for r in ((gaap.get(tag) or {}).get("units") or {}).get("USD") or ():
            if (
                not isinstance(r, dict)
                or not ACC.fullmatch(str(r.get("accn")))
                or r.get("form") not in {"10-K", "10-Q", "10-K/A", "10-Q/A"}
                or not day(r.get("filed"))
                or not day(r.get("end"))
                or not r["end"] <= r["filed"] <= cutoff
                or not finite(r.get("val"))
                or any(
                    r.get(k) is not None
                    for k in ("segment", "dimensions", "parentSource")
                )
            ):
                continue
            a = r["accn"]
            latest[a] = max(latest.get(a, ""), r["end"])
            if (
                tag != "Assets"
                and type(r.get("fy")) is int
                and day(r.get("start"))
                and r["start"] < r["end"]
            ):
                lookup[tag, r["end"]].append(
                    Fact(
                        tag,
                        r["start"],
                        r["end"],
                        a,
                        r["filed"],
                        r["form"],
                        r["fy"],
                        r.get("fp"),
                        r["val"],
                    )
                )
    return lookup, latest


def own(rows, latest, end, fy, fq):
    """A unique as-filed current period, not 10-K/A or next year's comparative.
    Different values/period starts/accessions are conflicts, not a first-row tiebreak.
    """
    form, fp = ("10-K", "FY") if fq == 4 else ("10-Q", f"Q{fq}")
    return {
        r
        for r in rows
        if r.form == form
        and r.fy == fy
        and r.fp == fp
        and latest[r.accn] == end
        and duration(r.start, end, fq)
        and (day(r.filed) - day(end)).days < (365 if fq == 4 else 180)
    }


def normalized(field, raw):
    # SEC payments are outflows. Negative-tagged payments get no sign assumption:
    # this lane proves amounts, not polarity at period boundaries.
    if field == "capex" and raw < 0:
        return None
    return raw


def row_ends(section):
    return [
        at(section.get("secEnd"), i) or end
        for i, end in enumerate(section.get("end") or [])
    ]


def _locked(doc, field, i, value):
    """Do not put a discarded input back, or mix an explicitly retained/restated scope."""
    q = doc["quarterly"]
    end = q["end"][i]
    if fin.refuted(doc, "quarterly", end, field, value):
        return True
    basis = at(q.get("secFilingBasis"), i) or {}
    return bool(
        field in (basis.get("retainedFields") or ())
        or basis.get("restated")
        or field in (basis.get("q4Evidence") or {})
    )


def _proofs(doc, lookup, latest, ends, positions, i, field):
    q = doc["quarterly"]
    fy, fq, end = at(q.get("fy"), i), at(q.get("fq"), i), ends[i]
    if (
        type(fy) is not int
        or type(fq) is not int
        or fq not in DURATIONS
        or not day(end)
    ):
        return None, "invalid-fiscal-period", False
    if fq == 1:
        return None, "q1-requires-direct-fact", False
    tags = TAGS[field]
    here = {tag: lookup.get((tag, end), ()) for tag in tags}
    if not any(any(duration(r.start, end, fq) for r in rr) for rr in here.values()):
        return None, "no-same-period-consolidated-usd-ytd", False
    p = positions.get((fy, fq - 1), ())
    if len(positions[fy, fq]) != 1 or len(p) != 1:
        return None, "missing-or-ambiguous-preceding-fiscal-quarter", True
    prev = ends[p[0]]
    if not day(prev) or not duration(
        (day(prev) + timedelta(days=1)).isoformat(), end, 1
    ):
        return None, "nonconsecutive-quarter-dates", True
    matches = []
    reasons = set()
    for tag in tags:
        rows, previous = here[tag], lookup.get((tag, prev), ())
        full, sub = (
            own(rows, latest, end, fy, fq),
            own(previous, latest, prev, fy, fq - 1),
        )
        if not full:
            if any(duration(r.start, end, fq) for r in rows):
                reasons.add("current-original-unavailable")
            continue
        if len(full) != 1 or len(sub) > 1:
            return None, "ambiguous-original-facts", True
        full = next(iter(full))
        if not sub:
            reasons.add("prior-original-unavailable")
            continue
        sub = next(iter(sub))
        if (
            full.start != sub.start
            or sub.accn == full.accn
            or not sub.filed < full.filed
        ):
            reasons.add("different-fiscal-start-or-vintage")
            continue
        # The later original itself can disclose a changed prior cumulative.
        if any(
            r.accn == full.accn and r.start == sub.start and r.value != sub.value
            for r in previous
        ):
            return None, "prior-recast-in-current-original", True
        full_val, sub_val = normalized(field, full.value), normalized(field, sub.value)
        if (
            full_val is None
            or sub_val is None
            or (field == "capex" and full_val < sub_val)
        ):
            return None, "unproven-capex-sign-or-scope", True
        val = full_val - sub_val
        if not finite(val):
            return None, "nonfinite-subtraction", True
        direct_start = (day(prev) + timedelta(days=1)).isoformat()
        # A direct fact is an independent check, never average or override it.
        if any(r.start == direct_start and r.value != val for r in rows):
            return None, "conflicting-direct-quarter", True
        restated = any(
            r.start == full.start and r.value != full.value for r in rows
        ) or any(r.start == sub.start and r.value != sub.value for r in previous)
        parts = [
            at(q["values"].get(field), js[0])
            if len(js := positions.get((fy, part), ())) == 1
            else None
            for part in range(1, fq)
        ]
        all_known = all(finite(v) for v in parts)
        # Never derive Q4 from a naked annual-minus-nine even when a better-looking
        # restatement exists. Exact (not tolerance-based) agreement with stored Q1–3.
        if (fq == 4 or restated) and not all_known:
            reasons.add("stored-prior-quarters-incomplete")
            continue
        if all_known:
            first = full.start
            for n in range(1, fq):
                actual_end = ends[positions[fy, n][0]]
                if not day(actual_end) or not duration(first, actual_end, 1):
                    return None, "nonconsecutive-stored-quarters", True
                first = (day(actual_end) + timedelta(days=1)).isoformat()
        if all_known and sum(parts) != sub_val:
            reasons.add("stored-quarters-do-not-tie")
            continue
        if _locked(doc, field, i, val):
            return None, "protected-or-refuted", True
        matches.append((full, sub, val, restated))
    if not matches:
        return None, next(iter(sorted(reasons)), "no-matched-concept"), True
    # No cherry-picking aliases when two all-company cash-flow concepts disagree
    # on either operand (even if one lacks the other leg).
    pairs = {(f.value, s.value) for f, s, _, _ in matches}
    if len(pairs) != 1:
        return None, "conflicting-total-concepts", True
    full, sub, val, revised = matches[0]
    for tag in tags:
        if any(
            r.start == full.start and r.accn == full.accn and r.value != full.value
            for r in here[tag]
        ) or any(
            r.start == sub.start and r.accn == sub.accn and r.value != sub.value
            for r in lookup.get((tag, prev), ())
        ):
            return None, "conflicting-total-concepts", True
    return (
        {
            "tag": full.tag,
            "currency": "USD",
            "start": full.start,
            "end": end,
            "priorEnd": prev,
            "accn": full.accn,
            "priorAccn": sub.accn,
            "filed": full.filed,
            "priorFiled": sub.filed,
            "ytd": full.value,
            "priorYtd": sub.value,
            "value": val,
            "laterVersionDiffers": revised,
        },
        "filled",
        True,
    )


def apply(doc, key, cik, payload, cutoff, *, covers, diagnostics=None):
    """Mutates only previously-null target values and their own receipts/reasons. No I/O."""
    stats = Counter()
    if (
        not eligible(doc, key)
        or not isinstance(payload, dict)
        or str(payload.get("cik", "")).lstrip("0") != str(cik).lstrip("0")
    ):
        return stats
    q = doc.get("quarterly") or {}
    ends = row_ends(q)
    if not ends or not isinstance(q.get("values"), dict):
        return stats
    values = q["values"]
    if any(
        k in q and (not isinstance(q[k], list) or len(q[k]) != len(ends))
        for k in ("fy", "fq", "secEnd", PROOF, PENDING, "fieldSrc")
    ):
        return stats
    if any(
        f in values and (not isinstance(values[f], list) or len(values[f]) != len(ends))
        for f in TAGS
    ):
        return stats
    positions = defaultdict(list)
    for i in range(len(ends)):
        positions[at(q.get("fy"), i), at(q.get("fq"), i)].append(i)
    lookup, latest = index(payload, cutoff)
    for i in sorted(range(len(ends)), key=lambda j: ends[j]):
        for field in TAGS:
            if at(values.get(field), i) is not None:
                continue
            proof, why, actionable = _proofs(
                doc, lookup, latest, ends, positions, i, field
            )
            if proof and not cover.verified(proof, cik, at(q["fq"], i), covers):
                proof, why = None, "original-filing-cover-unverified"
            stats[field, why] += 1
            if diagnostics is not None:
                diagnostics.append((q["end"][i], field, why, proof))
            if proof:
                values.setdefault(field, [None] * len(ends))[i] = proof["value"]
                target = q.setdefault(PROOF, [None] * len(ends))
                target[i] = {**(target[i] or {}), field: {**proof, "cik": int(cik)}}
                sources = q.setdefault("fieldSrc", [None] * len(ends))
                sources[i] = {**(sources[i] or {}), field: "sec"}
            # Publish a specific reason only for an actual source YTD we rejected.
            # A corrected snapshot may turn an old reason into a fill or no candidate.
            pending = at(q.get(PENDING), i) or {}
            if not proof and actionable:
                if pending.get(field) != why:
                    q.setdefault(PENDING, [None] * len(ends))[i] = {
                        **pending,
                        field: why,
                    }
            elif field in pending:
                left = {k: v for k, v in pending.items() if k != field}
                q[PENDING][i] = left or None
    if PENDING in q and not any(q[PENDING]):
        del q[PENDING]
    return stats

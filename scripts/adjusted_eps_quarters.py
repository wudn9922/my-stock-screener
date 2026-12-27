"""A separate display series of printed, issuer-defined diluted EPS (never an accounting input)."""

from datetime import date
import math
import re

SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,14}\Z")


def day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def distance(later, earlier):
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def finite(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def col(series, field, i):
    v = series.get(field)
    return v[i] if isinstance(v, list) and 0 <= i < len(v) else None


def eligible(symbol, doc):
    if (
        not SYMBOL.fullmatch(symbol)
        or doc.get("symbol") != symbol
        or doc.get("market") != "US"
    ):
        return False
    if doc.get("currency") != "USD":
        return False
    adr = doc.get("adrRatio")
    return doc.get("foreignReporter") is False and (
        not adr
        or (
            isinstance(adr, dict)
            and adr.get("basis") == "ADR"
            and adr.get("epsFactor") == 1
            and finite(adr.get("pairs"))
            and adr["pairs"] >= 2
        )
    )


def target_for(doc, label, *, nearby=False):
    q = doc.get("quarterly") or {}
    ends = q.get("end") or []
    if not day(label):
        return None
    indices = [i for i, e in enumerate(ends) if e == label]
    if not indices and nearby:
        indices = [
            i for i, e in enumerate(ends) if day(e) and abs(distance(e, label)) <= 14
        ]
    if len(indices) != 1:
        return None
    i = indices[0]
    label = ends[i]
    v = q.get("values") or {}
    fq, fy = col(q, "fq", i), col(q, "fy", i)
    if fq not in [1, 2, 3, 4] or not isinstance(fy, int):
        return None
    witnesses, filed, ciks = set(), [], set()
    if sec_end := day(col(q, "secEnd", i)):
        witnesses.add(sec_end)
    for name in ("epsFiling", "secIncomeFiling"):
        row = col(q, name, i) or {}
        if isinstance(row, dict) and row.get("form") in (
            "10-Q",
            "10-K",
            "10-Q/A",
            "10-K/A",
        ):
            if d := day(row.get("end")):
                witnesses.add(d)
            if d := day(row.get("filed")):
                filed.append(d)
            if str(row.get("cik", "")).isdigit():
                ciks.add(int(row["cik"]))
    if (
        len(witnesses) > 1
        or len(ciks) > 1
        or any(abs(distance(d, label)) > 14 for d in witnesses)
    ):
        return None
    value = {
        k: col(v, k, i) if finite(col(v, k, i)) else None
        for k in ("netIncome", "epsDiluted")
    }
    return {
        "symbol": doc["symbol"],
        "currency": doc["currency"],
        "end": label,
        "secEnd": next(iter(witnesses), None),
        "fy": fy,
        "fq": fq,
        "anchorFiledOn": min(filed, default=None),
        "cik": next(iter(ciks), None),
        "neighbourEnds": [
            e for e in ends if e != label and day(e) and abs(distance(e, label)) <= 40
        ],
        **value,
    }


def split_factor(doc, filed, today):
    """Only exact dated events with a positive, consistent ratio; don't turn filing dates into ex-dates."""
    block = doc.get("split")
    if (
        not day(filed)
        or not isinstance(block, dict)
        or not isinstance(block.get("events"), list)
    ):
        return None
    events = {}
    for row in block["events"]:
        if not isinstance(row, (tuple, list)) or len(row) != 2 or not day(row[0]):
            return None
        d, r = row
        if d == filed:
            return None  # the filing has no ex-time; its share basis on this day is ambiguous
        if d < filed or d > today:
            continue
        if not finite(r) or r <= 0 or d in events and events[d] != r:
            return None
        events[d] = r
    proof = block.get("proven", [])
    if not isinstance(proof, list):
        return None
    for row in proof:
        if not isinstance(row, (tuple, list)) or len(row) != 2 or not day(row[0]):
            return None
        d, r = row
        if filed < d <= today:
            # A filing alone can prove that a split happened but may not date the ex-day.
            if not finite(r) or not any(
                math.isclose(v, r, rel_tol=0.002) and 0 <= distance(d, t) <= 120
                for t, v in events.items()
            ):
                return None
    if events and block.get("adjusted") is not True:
        return None
    factor = math.prod(events.values())
    return factor if finite(factor) and factor > 0 else None


def prove(target, doc, exhibits, today):
    """No income/share division, subtraction, or estimate: the only candidate is a printed EPS cell."""
    from scripts.adjusted_eps_tables import extract

    candidates, reasons = {}, []
    for ex in exhibits:
        factor = split_factor(doc, ex["filed"], today)
        hits, why = extract(ex["html"], target, ex["filed"], factor=factor)
        reasons.append(why)
        for hit in hits:
            raw = hit["printed"]
            if not finite(raw):
                continue
            key = (ex["accession"], ex["url"], raw)
            candidates.setdefault(
                key,
                {
                    "printed": raw,
                    "filed": ex["filed"],
                    "accession": ex["accession"],
                    "url": ex["url"],
                    "label": hit["label"],
                    "evidence": hit["evidence"],
                },
            )
    if not candidates:
        return None, "; ".join(sorted({r for r in reasons if r})) or "not-proven"
    sources = sorted(
        candidates.values(),
        key=lambda s: (s["filed"], s["accession"], s["url"], s["printed"]),
    )
    return project({"end": target["end"], "sources": sources}, doc, today), None


def still_proven(record, doc, target, source, factor):
    # Re-test the archived printed anchor after an amendment or subsequent split.
    # A restored/rewritten local accounting anchor must not bless an old proof forever.
    if not target:
        return False
    # A normalized month-end can acquire an exact filing date later. Preserve
    # the original exhibit, but do not carry its number into a different quarter
    # merely because the GAAP anchor remained numerically identical.
    source_end = day(source["evidence"].get("sourceEnd"))
    target_end = day(target.get("secEnd"))
    if source_end and target_end and source_end != target_end:
        return False
    matched = False
    for w in source["evidence"].get("witnesses", []):
        digits, printed = w.get("digits"), w.get("printed")
        if not isinstance(digits, int) or not 0 <= digits <= 18 or not finite(printed):
            continue
        if w.get("kind") == "gaap-diluted-eps":
            truth = target["epsDiluted"]
            scale = 1 / factor
        elif w.get("kind") == "gaap-net-income":
            truth = target["netIncome"]
            scale = w.get("scale")
            if scale not in (1, 1000, 1000000, 1000000000):
                continue
        else:
            continue
        if finite(truth):
            agrees = (
                abs(printed * scale - truth) <= 0.50001 * scale * 10**-digits + 1e-9
            )
            if not agrees:
                return False
            matched = True
    return matched


def project(record, doc, today):
    s = record["sources"]
    unique = {v["printed"] for v in s}
    factors = [split_factor(doc, v["filed"], today) for v in s]
    if len(unique) != 1:
        value, why = None, "conflicting-printed-answers"
    elif None in factors or len(set(factors)) != 1:
        value, why = None, "unverified-share-basis"
    elif not eligible(doc.get("symbol", ""), doc):
        value, why = None, "unverified-USD-security"
    elif not all(
        still_proven(record, doc, target_for(doc, record["end"]), source, factor)
        for source, factor in zip(s, factors, strict=True)
    ):
        value, why = None, "filed-GAAP-anchor-changed"
    else:
        value = round(s[0]["printed"] / factors[0], 8)
        value, why = (
            (value, None) if finite(value) else (None, "unverified-share-basis")
        )
    out = {
        **record,
        "adjusted": value,
        **{k: s[0][k] for k in ("label", "accession", "url")},
    }
    out.pop("basisStatus", None)
    if why:
        out["basisStatus"] = why
    return out


def merge_record(previous, new, doc, today):
    rows = list(previous["sources"]) if previous else []
    by = {(x["accession"], x["url"], x["printed"]): x for x in rows}
    for x in new["sources"]:
        by[(x["accession"], x["url"], x["printed"])] = x
    return project(
        {
            "end": new["end"],
            "sources": sorted(
                by.values(),
                key=lambda x: (x["filed"], x["accession"], x["url"], x["printed"]),
            ),
        },
        doc,
        today,
    )

"""Per-share presentation only: require SEC split ratios and a second co-filed share/EPS line.

No per-share figure is calculated from earnings. Convert only directly reported amounts; reject a
conversion if a split occurred between any of the three filings, or the document basis is ambiguous.
"""

from decimal import Decimal

from duplicate_filed_periods import ACC, EPS, PER_SHARE, cell, day, number

RATIO = "StockholdersEquityNoteStockSplitConversionRatio1"


def saved_events(doc, end):
    split = doc.get("split")
    if not isinstance(split, dict) or not isinstance(split.get("events"), list):
        return None
    events = split["events"]
    if any(
        not isinstance(e, list) or len(e) != 2 or not day(e[0]) or not number(e[1]) or e[1] <= 0
        for e in events
    ):
        return None
    # An independent split known solely from refiled shares has no established effective date.
    if any(split.get(k) for k in ("proven",)) or len({d for d, _ in events}) != len(events):
        return None
    return sorted((d, v) for d, v in events if d > end and v != 1)


def certified(doc, idx, end, today):
    events = saved_events(doc, end)
    if not events or (doc.get("split") or {}).get("adjusted") is not True:
        return None
    facts = ((idx.gaap.get(RATIO) or {}).get("units") or {}).get("pure", ())
    evidence = []
    for d, v in events:
        matched = [
            p
            for p in facts
            if isinstance(p, dict)
            and p.get("end") == d
            and p.get("start") in (None, d)
            and p.get("form") in ("10-Q", "10-K")
            and day(p.get("filed"))
            and d <= p["filed"] <= today
            and ACC.fullmatch(str(p.get("accn")))
            and number(p.get("val"))
            and not any(p.get(k) for k in ("dimensions", "segment", "dimh", "axis", "coreg"))
        ]
        if {p["val"] for p in matched} != {v}:
            return None
        p = min(matched, key=lambda p: (p["filed"], p["accn"]))
        evidence.append({"end": d, "ratio": v, "accn": p["accn"], "filed": p["filed"]})
    return evidence


def for_printed_pair(doc, idx, end, today):
    """Filed original/adjacent income + EPS must corroborate these saved effective ratios.
    Never override a contrary split record or translate a future/ambiguous event."""
    ev = saved_events(doc, end)
    if not ev or (doc.get("split") or {}).get("adjusted") is not True or ev[-1][0] > today:
        return None
    facts = ((idx.gaap.get(RATIO) or {}).get("units") or {}).get("pure", ())
    # Companyfacts can label a split by the record/approval date rather than the market
    # effective date (AMZN 2022-05-27 vs 2022-06-06). A unique same-ratio observation
    # within two weeks corroborates the saved event, but never permits a filing after
    # either date to be converted as though it were still on the old basis.
    corroborated = {d: set() for d, _ in ev}
    for row in facts:
        if not (
            isinstance(row, dict)
            and day(row.get("end"))
            and end < row["end"] <= today
            and day(row.get("filed"))
            and row["end"] <= row["filed"] <= today
            and row.get("form") in ("10-Q", "10-K", "10-Q/A", "10-K/A")
            and row.get("start") in (None, row["end"])
            and not any(row.get(k) for k in ("dimensions", "segment", "dimh", "axis", "coreg"))
            and row.get("val") != 1
        ):
            continue
        candidates = [d for d, v in ev if abs((day(d) - day(row["end"])).days) <= 14]
        if len(candidates) != 1 or dict(ev)[candidates[0]] != row.get("val"):
            return None
        corroborated[candidates[0]].add(row["end"])
    if any(len(dates) > 1 for dates in corroborated.values()):
        return None
    evidence = []
    for d, v in ev:
        item = {"end": d, "ratio": v, "source": "split.events"}
        if corroborated[d]:
            item["reportedEnd"] = min(corroborated[d])
            item["basisBefore"] = min(d, item["reportedEnd"])
        evidence.append(item)
    return evidence


def translated(value, field, evidence, *, raw=False):
    factor = Decimal(1)
    for r in evidence:
        factor *= Decimal(str(r["ratio"]))
    value = Decimal(str(value))
    ans = value * factor if ((field in EPS) == raw) else value / factor
    # Weighted average shares can be fractional; do not silently truncate a reported figure.
    return int(ans) if ans == ans.to_integral_value() else float(ans)


def companion(doc, idx, field, i, peer, evidence, period="quarterly"):
    """An exact independent line establishes that the saved row indeed uses that split basis."""
    q = doc[period]
    fq = 4 if period == "annual" else q["fq"][i]
    others = ("dilutedShares",) if field in EPS else ("epsDiluted",)
    for other in others:
        value = cell(q["values"], other, i)
        if not number(value) or value == 0:
            continue
        for tag in idx.tagmap[other]:
            p = idx.own(tag, peer["end"], fq, 4 if period == "annual" else 1)
            if p and p["accn"] == peer["accn"] and translated(p["val"], other, evidence) == value:
                return True
    return False


def protects(doc, field, end, receipt):
    if field not in PER_SHARE:
        return True
    events = saved_events(doc, end)
    if events == []:
        return not receipt.get("splitEvidence")
    return (
        bool(events)
        and (doc.get("split") or {}).get("adjusted") is True
        and [(p["end"], p["ratio"]) for p in receipt.get("splitEvidence", ())] == events
    )

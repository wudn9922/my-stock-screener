"""Reconcile opposite signs, not differences in EPS magnitude, in the US valuation snapshot."""
import math
from datetime import date

FRESH_DAYS = 125  # Same end-date ceiling as stockPeEvidence.ts.
MIN_QUARTER_GAP = 70
MAX_QUARTER_GAP = 115  # Also allows 52/53-week filers and end-of-month vendor aliases.
MAX_SHARE_SPREAD = 1.5
BAD_GRADES = {"B", "C", "D", "Y"}


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _at(block, name, i):
    column = block.get(name)
    return column[i] if isinstance(column, list) and i < len(column) else None


def quarters(document, through):
    """Newest disclosed rows; never fill missing EPS by skipping a quarter or dividing income by shares."""
    block = document.get("quarterly") or {}
    values = block.get("values") or {}
    rows = []
    for i, key in enumerate(block.get("end") or []):
        grade = _at(block, "epsQuality", i) or {}
        sources = _at(block, "fieldSrc", i) or {}
        filing = _at(block, "epsFiling", i) or {}
        eps = _number(_at(values, "epsDiluted", i))
        field = "epsDiluted" if eps is not None else "epsBasic"
        if eps is None:
            eps = _number(_at(values, field, i))
        end = _day(grade.get("epsDilutedEnd") or _at(block, "secEnd", i) or key)
        filed = _day(grade.get(field + "Filed") or filing.get("filed"))
        if end is None or end > through or filed and filed > through:
            continue
        year, q = _at(block, "fy", i), _at(block, "fq", i)
        rows.append({
            "end": end, "fiscal": 4 * year + q if type(year) is int and type(q) is int and 1 <= q <= 4 else None,
            "eps": eps, "field": field, "grade": grade.get(field),
            "filed": filed, "source": sources.get(field) or _at(block, "src", i),
            "release": grade.get("epsDilutedSource") == "SEC 8-K EX-99.1" and filed is not None,
            "shares": _number(_at(values, "dilutedShares", i)),
            "unproven": bool(_at(block, "shareBasisUnproven", i) or _at(block, "epsClass", i)),
        })
    return sorted(rows, key=lambda row: row["end"])


def window_total(rows):
    if len(rows) != 4 or any(row["eps"] is None or row["fiscal"] is None for row in rows):
        return None
    if any(b["fiscal"] != a["fiscal"] + 1 or not MIN_QUARTER_GAP <= (b["end"] - a["end"]).days <= MAX_QUARTER_GAP
           for a, b in zip(rows, rows[1:], strict=False)):
        return None
    return round(sum(row["eps"] for row in rows), 4)


def basis_problem(document, window, through):
    """A number of shares alone cannot prove a split or the class behind an EPS."""
    split = document.get("split") or {}
    carried = _day(split.get("carried")) if split.get("adjusted") else None
    for event in [*(split.get("events") or []), *(split.get("proven") or [])]:
        when = _day(event[0]) if isinstance(event, (tuple, list)) and event else None
        if when and window[0]["end"] <= when <= through and (carried is None or when > carried):
            return "split-basis"
    if any(row["unproven"] for row in window):
        return "share-basis"
    shares = [row["shares"] for row in window if row["shares"] is not None]
    if len(shares) < 2 or min(shares) <= 0 or max(shares) / min(shares) > MAX_SHARE_SPREAD:
        return "share-basis"
    return None


def prior_window_matches(quoted, rows):
    """A near match to the previous four quarters suggests a vendor lag, not a signed filing error."""
    prior = window_total(rows[-5:-1])
    latest = window_total(rows[-4:])
    tolerance = max(.02, .01 * abs(quoted))
    return (prior is not None and latest is not None and prior * quoted > 0
            and abs(prior - quoted) <= tolerance + 1e-9 and abs(latest - quoted) > 2 * tolerance)


def sign_evidence(document, quoted, observation, vendor_adr=False):
    """(accepted filed EPS or None, evidence) only for a fresh, four-quarter sign disagreement.

    Source quality, recent splits and unproven share units may suppress a conflicting quote but never
    establish a loss. A missing or stale quarter does not even establish a disagreement.
    """
    if not isinstance(document, dict) or document.get("market") != "US":
        return None
    quoted = _number(quoted)
    through = _day(observation)
    if not quoted or through is None:
        return None
    issues = set((document.get("quality") or {}).get("issues") or [])
    ratio = document.get("adrRatio") or {}
    foreign = bool(vendor_adr or document.get("foreignReporter") or ratio
                   or issues & {"foreign-filer", "foreign-currency"})
    usd = document.get("currency") == "USD"
    if not usd and not foreign:
        return None
    rows = quarters(document, through)
    window = rows[-4:]
    total = window_total(window)
    if total is None or total * quoted >= 0 or (through - window[-1]["end"]).days > FRESH_DAYS:
        return None
    adr_proof = (ratio.get("basis") == "ADR" and (_number(ratio.get("epsFactor")) or 0) > 0
                 and (_number(ratio.get("pairs")) or 0) >= 3)
    # A positive currency / ADR conversion cannot reverse four losses. Mixed signs need a
    # known per-ADR basis even to bracket a disagreement; never publish a foreign-currency EPS as dollars.
    all_losses = quoted > 0 and all(row["eps"] <= 0 for row in window)
    if foreign and not adr_proof and not all_losses:
        return None
    same_units = usd and (not foreign or adr_proof) and "currency-changed" not in issues
    reason = basis_problem(document, window, through)
    if reason is None and ("quarterly-ytd-suspected" in issues or any(
            row["field"] != "epsDiluted" or row["grade"] in BAD_GRADES
            or (row["source"] != "sec" and not row["release"])
            or (row["filed"] is not None and row["filed"] < row["end"])
            for row in window)):
        reason = "source-quality"
    if reason is None and ("currency-changed" in issues or not same_units and not all_losses):
        reason = "currency-basis"
    lag = same_units and prior_window_matches(quoted, rows)
    # For four directly filed losses in another currency / unit, the sign is enough, not an amount.
    status = "unavailable" if reason else "verified" if same_units else "verified-loss"
    return (total if status == "verified" else None), {
        "status": status,
        "periodEnd": window[-1]["end"].isoformat(),
        "reason": reason or ("older-window" if lag else "opposite-sign"),
        "yahooEps": quoted,
    }

"""Fail-closed sanity boundaries for public US screener indicators."""
from collections import defaultdict
import math

from report_metrics import UNIVERSE_QUALITY_FIELD as FLAG

LAST_REVIEW = "usIndicatorQualityChecked"
# User-facing percentages are already in percentage points, not fractions.
LIMITS = {"fromHi52": lambda v: v <= -99, "changePct": lambda v: abs(v) > 80,
          "r63": lambda v: v > 500,
          "atrPct": lambda v: v > 100, "range20": lambda v: v > 2000}


def anomaly_fields(values):
    return [
        name for name, crosses in LIMITS.items()
        if type(value := values.get(name)) in (int, float) and math.isfinite(value) and crosses(value)
    ]


def previous_candidates(document, fields):
    """Consume either a legacy outlier or an already marked row on the next run."""
    markets = (document or {}).get("markets")
    us = markets.get("US") if isinstance(markets, dict) else None
    if not isinstance(us, dict) or us.get("scope") != "full" or not isinstance(us.get("rows"), list):
        return set()
    candidates = set()
    for row in us.get("rows") or ():
        if not isinstance(row, list):
            continue
        # Legacy snapshots can be missing optional trailing fields.
        value = dict(zip(fields, row, strict=False))
        symbol = value.get("symbol")
        if isinstance(symbol, str) and (value.get(FLAG) or anomaly_fields(value)):
            candidates.add(symbol)
    return candidates


def steady_path(closes, sessions=63):
    """True when every daily move behind the 63-session return stays inside the day limit.

    A split or bad print shows up as one split-sized jump; a genuine run-up does not.
    """
    tail = [float(value) for value in list(closes)[-(sessions + 1):]
            if type(value) is not bool and isinstance(value, (int, float)) and math.isfinite(value)]
    if len(tail) < 2 or min(tail) <= 0:
        return False
    return not any(LIMITS["changePct"]((now / before - 1) * 100) for before, now in zip(tail, tail[1:], strict=False))


def guard(records, assign_rank, rank_field, vouched=()):
    """Keep identity/quote rows for diagnostics, but do not rank their metrics.

    `vouched` symbols passed a recent full refetch and a split-free path, so their
    63-session return alone no longer excludes them; every other limit still applies.
    """
    peers = defaultdict(list)
    anomalies = {}
    for record in records:
        metrics = record["metrics"]
        invalid = anomaly_fields({**metrics, "changePct": record["changePct"]})
        if record["symbol"] in vouched:
            invalid = [name for name in invalid if name != "r63"]
        if not invalid:
            peers[record["asOf"]].append(metrics)
            continue
        anomalies[record["symbol"]] = ",".join(invalid)
        record["changePct"] = None
        record["metrics"] = {"ma": {"20": None, "50": None, "200": None}}
    if anomalies:
        # The initial rank included the outliers. Recompute each date without them.
        for metrics in peers.values():
            assign_rank(metrics, rank_field)
    return anomalies

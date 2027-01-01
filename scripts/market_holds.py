"""Bounded, public diagnostics for data deliberately held by quality gates."""
from collections import Counter
from datetime import date, datetime, timezone
import re

SAMPLE_LIMIT = 5
SYMBOL = re.compile(r"(?:[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,6})?|[0-9]{4,6}[A-Z]?\.(?:TW|TWO))")
ARCHIVE_REASONS = frozenset({
    "verification-required", "archive-unusable", "insufficient-budget", "history-unavailable",
    "incomplete-history", "inconsistent-history", "us-source-revision",
})
CURRENCY_REASONS = {
    "awaiting a second qualifying observation at least 24h apart": "awaiting-confirmation",
    "unrecognized currency code": "invalid-currency",
    "need three annual revenue and net-income statements": "insufficient-history",
    "non-consecutive fiscal years": "insufficient-history",
    "latest complete annual statement is stale": "stale-history",
    "latest year has no cash-flow or balance-sheet anchor": "insufficient-history",
    **{f"would move latest {period} backwards": "stale-history" for period in ("annual", "quarterly")},
    **{f"latest {period} is partial": "insufficient-history" for period in ("annual", "quarterly")},
    **{f"latest {period} also has complete income in the active currency": "conflicting-currency"
       for period in ("annual", "quarterly")},
}


class AdjustmentHold(ValueError):
    """Transport/details stay private; publish only the code from ARCHIVE_REASONS."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def summary(rows, observed_at):
    """Counts include the full observation; samples are bounded and stable."""
    return {
        "observedAt": observed_at,
        "count": len(rows),
        "reasonCounts": dict(sorted(Counter(rows.values()).items())),
        "samples": [{"symbol": symbol, "reason": rows[symbol]} for symbol in sorted(rows)[:SAMPLE_LIMIT]],
    }


def archive_blocks(entries, observed_at):
    rows = {}
    for symbol, entry in entries.items():
        if entry.get("archiveAdjustmentBlocked") is not True:
            continue
        if not SYMBOL.fullmatch(symbol):
            # An unexpected key cannot be treated as an observed zero.
            return None
        code = entry.get("archiveAdjustmentBlockReason")
        rows[symbol] = code if isinstance(code, str) and code in ARCHIVE_REASONS else "verification-required"
    return {"version": 1, **summary(rows, observed_at)}


def observed_stamp(value, now):
    try:
        if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}T", value):
            return None
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None and stamp <= now else None
    except (ValueError, OverflowError):
        return None


def exact_count(value):
    return type(value) is int and 0 <= value <= 1_000_000


US_STALE_REASONS = ARCHIVE_REASONS | {
    "nonpositive-or-nonfinite-price", "nonpositive-or-nonfinite-price; alpaca:no-bar",
    "archive-adjustment-blocked", "unknown",
}


LEGACY_US_OHL = "ohl-outside-tolerance"
US_REVISION_PREFIX = "US source revision held: "
US_REVISION_DETAILS = {
    "legacy-ohl": {LEGACY_US_OHL},
    "close-mismatch": {"close-mismatch", "retained-overlap-not-identical"},
    "invalid-row": {"invalid-source-row", "invalid-archive-row", "malformed-source-row"},
    "history-gap": {"archive-session-gap", "tail-session-gap", "source-missing-retained-session", "unverified-interior-gap",
                    "archive-session-mismatch", "session-coverage-incomplete", "no-completed-new-sessions"},
    "split-evidence": {"split-in-range", "missing-split-evidence", "unexplained-price-gap"},
    "source-evidence": {"missing-source-evidence", "source-identity-mismatch", "missing-session-evidence",
                        "insufficient-overlap",
                        "malformed-source-packet", "accepted-frame-disagrees-with-yahoo-packet",
                        "source-outside-completed-sessions"},
}
US_REVISION_RECHECK = "legacyUsOhlRechecked"


def revision_detail(entry):
    error = entry.get("failReason")
    code = error.removeprefix(US_REVISION_PREFIX) if isinstance(error, str) and error.startswith(US_REVISION_PREFIX) else None
    return next((label for label, allowed in US_REVISION_DETAILS.items() if code in allowed), "unclassified")


def revision_cooling(entry, today):
    """A malformed / unknown cooldown is not evidence authorizing an early request."""
    retry = entry.get("retryAfter")
    try:
        return date.fromisoformat(retry).isoformat() == retry and retry > today
    except (TypeError, ValueError):
        return False


def retired_guard_recheck(entry, today):
    # The literal hold code was only emitted by the retired OHL guard. It does
    # not prove a price match today; it authorizes one bounded re-observation.
    return (entry.get("archiveAdjustmentBlocked") is True
            and entry.get("archiveAdjustmentBlockReason") == "us-source-revision"
            and entry.get("failReason") == US_REVISION_PREFIX + LEGACY_US_OHL
            and revision_cooling(entry, today)
            and US_REVISION_RECHECK not in entry)


def stale_us_observation(universe, now):
    """Publish only coherent aggregate fields from the pre-collection index audit."""
    markets = universe.get("markets") if isinstance(universe, dict) else None
    us = markets.get("US") if isinstance(markets, dict) else None
    part = us.get("archiveStaleUS") if isinstance(us, dict) and us.get("scope") == "full" else None
    if not isinstance(part, dict) or type(part.get("version")) is not int or part["version"] != 1:
        return None
    stamp = observed_stamp(part.get("observedAt"), now)
    numbers = {key: part.get(key) for key in ("count", "signalOnly", "unknownIndex", "scanSessions")}
    reasons = part.get("reasonCounts")
    if (stamp is None or not all(map(exact_count, numbers.values()))
            or numbers["signalOnly"] > numbers["count"] or numbers["scanSessions"] > 21
            or not isinstance(reasons, dict)
            or any(code not in US_STALE_REASONS or not exact_count(n) or not n for code, n in reasons.items())
            or sum(reasons.values()) != numbers["count"]):
        return None
    result = {"observedAt": stamp.isoformat(), "reasonCounts": reasons, **numbers}
    details = part.get("sourceRevision")
    if isinstance(details, dict):
        buckets = details.get("reasonCounts")
        waiting, due, eligible = (details.get(k) for k in ("cooldown", "due", "legacyEligible"))
        total = reasons.get("us-source-revision", 0)
        if (all(map(exact_count, (waiting, due, eligible))) and waiting + due <= total and eligible <= waiting
                and isinstance(buckets, dict)
                and all((code in US_REVISION_DETAILS or code == "unclassified") and exact_count(n) and n
                        for code, n in buckets.items())
                and sum(buckets.values()) == total and eligible <= buckets.get("legacy-ohl", 0)):
            result["sourceRevision"] = {"reasonCounts": buckets, "cooldown": waiting,
                                        "due": due, "legacyEligible": eligible}
    return result


def archive_observation(part, now):
    if not isinstance(part, dict) or type(part.get("version")) is not int or part["version"] != 1:
        return None
    stamp = observed_stamp(part.get("observedAt"), now)
    count, reasons, samples = part.get("count"), part.get("reasonCounts"), part.get("samples")
    if (stamp is None or not exact_count(count) or not isinstance(reasons, dict)
            or any(code not in ARCHIVE_REASONS or not exact_count(n) or not n for code, n in reasons.items())
            or sum(reasons.values()) != count or not isinstance(samples, list)
            or len(samples) != min(SAMPLE_LIMIT, count)):
        return None
    clean = {}
    for item in samples:
        if not isinstance(item, dict):
            return None
        symbol, code = item.get("symbol"), item.get("reason")
        if (not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol) or symbol in clean
                or not isinstance(code, str) or code not in reasons):
            return None
        clean[symbol] = code
    if any(n > reasons[code] for code, n in Counter(clean.values()).items()):
        return None
    return {"observedAt": stamp.isoformat(), "count": count, "reasonCounts": dict(sorted(reasons.items())),
            "samples": [{"symbol": s, "reason": clean[s]} for s in sorted(clean)]}


def currency_observation(index, now):
    if not isinstance(index, dict):
        return None
    stamp = observed_stamp(index.get("generatedAt"), now)
    observations = index.get("currencyObservations")
    # Legacy/missing (including a producer that omits the empty map) is unknown, not zero.
    if stamp is None or not isinstance(observations, dict):
        return None
    rows = {}
    for symbol, item in observations.items():
        if not SYMBOL.fullmatch(symbol) or not isinstance(item, dict):
            return None
        reason = item.get("reason")
        rows[symbol] = CURRENCY_REASONS.get(reason, "verification-required") if isinstance(reason, str) else "verification-required"
    return summary(rows, stamp.isoformat())


def checkpoint(item, now):
    if not isinstance(item, dict) or not exact_count(item.get("count")):
        return None
    stamp = observed_stamp(item.get("observedAt"), now)
    return {"observedAt": stamp.isoformat(), "count": item["count"]} if stamp is not None else None


def compare_observation(current, old, now):
    """Keep the last valid baseline across unavailable runs, not across time reversal."""
    last = checkpoint(old, now)
    previous = checkpoint(old.get("previous"), now) if last is not None else None
    if previous and previous["observedAt"] >= last["observedAt"]:
        previous = None
    known = {**last, "previous": previous} if last else None
    if current is None:
        return None, known
    if last and current["observedAt"] <= last["observedAt"]:
        if current["observedAt"] < last["observedAt"] or current["count"] != last["count"]:
            return None, known
    else:
        previous = last
    change = ({"previousObservedAt": previous["observedAt"], "previousCount": previous["count"],
               "delta": current["count"] - previous["count"]} if previous else None)
    return {**current, "change": change}, {
        "observedAt": current["observedAt"], "count": current["count"], "previous": previous,
    }

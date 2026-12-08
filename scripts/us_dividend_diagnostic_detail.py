"""Read-only comparison of the exact chart packet and rows used by the #588 gate."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from us_dividend_archive import same_basis
from zoneinfo import ZoneInfo

FIELDS = ("open", "high", "low", "close")
META = ("symbol", "currency", "exchangeTimezoneName", "dataGranularity")


def scalar(value):
    # Only allow short field values, never serialize source objects or error text.
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9.\^=_/-]{1,40}", value):
        return value
    return None


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, float, int, Decimal)):
        return None
    try:
        n = Decimal(str(value))
        return n if n.is_finite() and abs(n.adjusted()) <= 20 else None
    except (InvalidOperation, ValueError):
        return None


def fmt(value):
    return format(value, ".10f") if value is not None else None


def session_day(value):
    n = number(value)
    if n is None or n != n.to_integral_value():
        return None
    try:
        return datetime.fromtimestamp(int(n), ZoneInfo("America/New_York")).date().isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def describe(packet, first, last, retained, fresh, independent):
    meta = packet.get("meta") or {}
    raw = (packet.get("events") or {}).get("dividends") or {}
    old = {row[0]: row for row in retained}
    dates = sorted(old.keys() & fresh.keys())
    changed = [day for day in dates if old[day] != fresh[day]]
    result = {
        "meta": {k: scalar(meta.get(k)) for k in META},
        "first_ex": first, "max_fresh": last, "changed_until": changed[-1] if changed else None,
        "dividends": [], "undatedDividends": 0, "samples": [],
    }
    candidates = []
    for key, item in raw.items():
        if not isinstance(item, dict):
            result["undatedDividends"] += 1
            continue
        day = session_day(item.get("date"))
        # A timestamp key may locate a malformed record for diagnosis only.
        located = day or session_day(key)
        if located is None:
            result["undatedDividends"] += 1
            continue
        if not first <= located <= last:
            continue
        amount = number(item.get("amount"))
        previous = max((d for d in fresh if d < located), default=None)
        prior = old.get(previous) or independent.get(previous)
        close = number(prior[4]) if prior else None
        factor = 1 - amount / close if day and close is not None and amount is not None and 0 < amount < close else None
        result["dividends"].append({
            "datePresent": "date" in item, "dateEpoch": int(number(item["date"])) if day else None,
            "exchangeDate": day, "locatedByKey": located if not day else None,
            "amountPresent": "amount" in item, "amount": str(amount) if amount is not None else None,
            "currencyPresent": "currency" in item, "currency": scalar(item.get("currency")),
            "previousDay": previous, "previousClose": str(close) if close is not None else None,
            "previousCloseSource": ("archive" if previous in old else "independent-sip") if prior else None,
            "hypotheticalFactor": fmt(factor),
        })
        candidates.append((day, factor))
    result["dividends"].sort(key=lambda x: x["exchangeDate"] or x["locatedByKey"])
    result["dividendCountInRange"] = len(candidates)
    event, factor = candidates[0] if len(candidates) == 1 else (None, None)

    def sample(day):
        # Close ratios alone can hide a mismatch in O/H/L. Use the same absolute
        # per-field price tolerance the gate uses; no independent authorization.
        ratios, missed, expected = {}, [], (factor if day < event else Decimal(1)) if event and factor is not None else None
        residual = None
        for i, field in enumerate(FIELDS, 1):
            a, b = number(old[day][i]), number(fresh[day][i])
            ratio = b / a if a is not None and a > 0 and b is not None else None
            ratios[field] = fmt(ratio)
            if expected is not None and ratio is not None:
                residual = max(residual or 0, abs(ratio - expected))
                if not same_basis((a,) * 4, (b,) * 4, expected):
                    missed.append(field)
        return {
            "date": day, "archivedClose": str(old[day][4]), "freshClose": str(fresh[day][4]),
            "freshOverArchived": ratios, "expectedScale": fmt(expected),
            "outsideGateTolerance": missed if expected is not None else None,
            "volumeChanged": old[day][5] != fresh[day][5],
        }, residual

    if dates:
        # Show coverage, the last changed row, and the largest relative OHLC
        # discrepancy if distinct. Fill collisions with the most recent rows.
        pool = changed or dates
        ranked = sorted(pool, key=lambda d: (sample(d)[1] or 0, d), reverse=True)
        selected = list(dict.fromkeys([pool[0], pool[-1], *ranked, *reversed(dates)]))[:3]
        result["samples"] = [sample(d)[0] for d in sorted(selected)]
    return result

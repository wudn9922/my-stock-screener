"""Bounded, read-only diagnostics for rejected normalized OHLCV comparisons."""
from datetime import date
from decimal import Decimal
import math
import re

KEY = "archiveHoldDiagnostic"
REASONS = ("inconsistent-history", "incomplete-history")
SOURCES = ("archive/source", "source/period")
FIELDS = "OHLCV"
LIMIT = 10
NUMBER = re.compile(r"[0-9]{1,20}(?:\.[0-9]{1,4})?")
MAX_VALUE = 10**20


def _day(value):
    try:
        return type(value) is str and len(value) == 10 and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _value(value):
    """Input rows are already archive-normalized; a missing V is not zero."""
    if value == "" or value is None:
        return None
    if type(value) is not str or len(value) > 25 or not NUMBER.fullmatch(value):
        raise ValueError("unavailable numeric observation")
    return float(value) if "." in value else int(value)


def _safe(x):
    return x is None or (type(x) in (float, int) and 0 <= x <= MAX_VALUE
                         and math.isfinite(x) and (x == 0 or x >= 0.0001))


def _pair(a, b):
    # Percent relative to the old observation. An absent observation / zero base has no ratio.
    pct = None if a in (0, None) or b is None else float((Decimal(str(b)) - Decimal(str(a))) * 100 / Decimal(str(a)))
    return {"old": a, "new": b, "relativePct": pct}


def project(d, reason):
    """Re-project cached diagnostics before publication; never serialize arbitrary state."""
    if reason not in REASONS or not isinstance(d, dict) or d.get("comparison") not in SOURCES:
        return None
    count, missing = d.get("differentDays"), d.get("missingDays")
    if any(type(n) is not int or not 0 <= n <= 366000 for n in (count, missing)) or missing > count:
        return None
    first, last = d.get("firstDate"), d.get("lastDate")
    if count:
        if not (_day(first) and _day(last) and first <= last):
            return None
    elif first is not None or last is not None:
        return None
    dates = d.get("missingDates")
    if not isinstance(dates, list) or len(dates) != min(missing, LIMIT):
        return None
    if not all(_day(x) and first <= x <= last for x in dates) or dates != sorted(set(dates)):
        return None
    fields = d.get("firstFields")
    if not isinstance(fields, dict) or len(fields) > len(FIELDS):
        return None
    result = {}
    for key, v in fields.items():
        if key not in tuple(FIELDS) or not isinstance(v, dict) or "old" not in v or "new" not in v:
            return None
        a, b = v["old"], v["new"]
        if not _safe(a) or not _safe(b) or a == b:
            return None
        result[key] = _pair(a, b)
    if fields and (not count or first in dates):
        return None
    out = {"comparison": d["comparison"], "differentDays": count, "firstDate": first,
           "lastDate": last, "firstFields": result, "missingDays": missing, "missingDates": dates}
    if "priceDays" in d:  # optional: absent from diagnostics cached before it existed
        price = _price(d, count, missing, first, last, dates)
        if price is None:
            return None
        out.update(price)
    return out


def _price(d, count, missing, first, last, dates):
    """Days present on both sides whose O/H/L/C differ, beyond the first differing day."""
    days, day, fields = d.get("priceDays"), d.get("firstPriceDate"), d.get("firstPriceFields")
    if type(days) is not int or not 0 <= days <= count - missing or not isinstance(fields, dict):
        return None
    if not days:
        return {"priceDays": 0, "firstPriceDate": None, "firstPriceFields": {}} if day is None and not fields else None
    if not (_day(day) and first <= day <= last) or day in dates or not fields or len(fields) > 4:
        return None
    result = {}
    for key, v in fields.items():
        if key not in tuple(FIELDS[:4]) or not isinstance(v, dict) or "old" not in v or "new" not in v:
            return None
        a, b = v["old"], v["new"]
        if a is None or b is None or not _safe(a) or not _safe(b) or a == b:
            return None
        result[key] = _pair(a, b)
    return {"priceDays": days, "firstPriceDate": day, "firstPriceFields": result}


def compare(old, new, comparison, reason):
    """Compare expected rows only; extra new rows aren't retroactive differences."""
    missing = sorted(old.keys() - new.keys())
    different = sorted(set(missing) | {d for d in old.keys() & new.keys() if old[d] != new[d]})
    first = different[0] if different else None
    fields = {}
    if first is not None and first in new:
        for key, a, b in zip(FIELDS, old[first][1:], new[first][1:], strict=True):
            if a != b:
                fields[key] = {"old": _value(a), "new": _value(b)}
    # A volume-only revision differs from a price revision; locate the first price difference too.
    priced = [d for d in different if d in new and old[d][1:5] != new[d][1:5]]
    price_fields = {}
    if priced:
        for key, a, b in zip(FIELDS[:4], old[priced[0]][1:5], new[priced[0]][1:5], strict=True):
            if a != b:
                price_fields[key] = {"old": _value(a), "new": _value(b)}
    return project({"comparison": comparison, "differentDays": len(different), "firstDate": first,
                    "lastDate": different[-1] if different else None, "firstFields": fields,
                    "missingDays": len(missing), "missingDates": missing[:LIMIT],
                    "priceDays": len(priced), "firstPriceDate": priced[0] if priced else None,
                    "firstPriceFields": price_fields}, reason)

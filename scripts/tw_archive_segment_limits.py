"""Offline receipt and price envelope for a proven ordinary TPEx segment."""
from datetime import date, datetime
from decimal import Decimal
import re

try:
    from .official_tw_quotes import bar, url_candidates
except ImportError:  # Direct script execution.
    from official_tw_quotes import bar, url_candidates

# 4-decimal archive prices round at both the candidate and anchor. The single
# quantum on each input covers this without inventing a venue tick-size model.
ARCHIVE_QUANTUM = Decimal(".0001")
UP, DOWN = Decimal("1.10"), Decimal(".90")
STOCK = re.compile(r"[1-9][0-9]{3}\.TWO")
MAX_SEGMENT_SESSIONS = 10


def interval_reason(left, candidate, right, before, after):
    """Check the intersection of the two compounded, oppositely oriented ranges."""
    if not (0 < before <= MAX_SEGMENT_SESSIONS and 0 < after <= MAX_SEGMENT_SESSIONS):
        return "unproven-trading-distance"
    low = max((left - ARCHIVE_QUANTUM) * DOWN**before, (right - ARCHIVE_QUANTUM) / UP**after)
    high = min((left + ARCHIVE_QUANTUM) * UP**before, (right + ARCHIVE_QUANTUM) / DOWN**after)
    if not low - ARCHIVE_QUANTUM <= candidate <= high + ARCHIVE_QUANTUM:
        return "outside-compounded-price-envelope"
    return None


def session_window(calendar, left, right):
    days = sorted({d for d in calendar if left <= d <= right})
    if not (3 <= len(days) <= MAX_SEGMENT_SESSIONS + 2 and days[0] == left and days[-1] == right):
        return None
    return days


def _decimal(text):
    value = Decimal(str(text))
    if not value.is_finite():
        raise ValueError("Non-finite official limit evidence")
    return value


def checked_observations(symbol, previous, following, calendar, receipt, normalize):
    """Verify the proof against the original anchors and independent trading-day calendar."""
    days = session_window(calendar, previous[0], following[0])
    if not STOCK.fullmatch(symbol) or days is None or not isinstance(receipt, dict):
        raise ValueError("Unproven ordinary TPEx segment or trading calendar")
    if set(receipt) != {"symbol", "factor", "rows"} or receipt["symbol"] != symbol:
        raise ValueError("Invalid segment receipt identity")
    try:
        scale = _decimal(receipt["factor"])
        rows = receipt["rows"]
        if scale <= 0 or not isinstance(rows, list) or len(rows) != len(days):
            raise ValueError("Incomplete ordinary TPEx segment proof")
        observations = {}
        prior_close = None
        limits = None
        for i, (day, proof) in enumerate(zip(days, rows)):
            if not isinstance(proof, dict) or set(proof) != {"native", "change", "nextLimits", "sourceUrl", "sha256"}:
                raise ValueError("Invalid segment session proof")
            native, url = proof["native"], proof["sourceUrl"]
            if (not isinstance(native, list) or len(native) != 6 or native[0] != day
                    or url not in url_candidates("tpex", day) or not re.fullmatch("[a-f0-9]{64}", proof["sha256"])):
                raise ValueError("Invalid dated TPEx observation provenance")
            observed = bar(day, native[1:5], native[5])
            if observed is None or observed[5] is None:
                raise ValueError("Official segment observation was not a positive-volume trade")
            close = observed[4]
            if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", proof["change"]):
                raise ValueError("Missing ordinary TPEx change or corporate-action marker")
            change = _decimal(proof["change"])
            # The current day's change must name the same reference as the prior
            # published next-session limits. An event marker/adjusted reference,
            # missing quote, no limit, or changed opening basis fails closed.
            if i:
                reference, upper, lower = limits
                if (reference != prior_close or close - change != reference
                        or not lower <= observed[3] <= observed[2] <= upper):
                    raise ValueError("Unproven ordinary reference or exceptional TPEx session")
            raw_limits = proof["nextLimits"]
            if i < len(days) - 1:
                if not isinstance(raw_limits, list) or len(raw_limits) != 3:
                    raise ValueError("Missing next-session TPEx price limits")
                ref, upper, lower = map(_decimal, raw_limits)
                # Official bounds may already be rounded inwards. They must
                # exist on both sides of the continued close, and cannot give
                # wider authority than the ordinary 10% range.
                if not (ref == close and ref * DOWN <= lower < ref < upper <= ref * UP):
                    raise ValueError("TPEx reference changed or limits were not ordinary")
                limits = (ref, upper, lower)
            prior_close = close
            observations[day] = (normalize([day, *(value * scale for value in observed[1:5]), observed[5] / scale]), url)
        for anchor in (previous, following):
            if (not anchor[5] or Decimal(anchor[5]) <= 0
                    or observations[anchor[0]][0][4] != anchor[4]):
                raise ValueError("Segment receipt does not match a positive-volume archive anchor")
        return days, observations
    except (TypeError, ArithmeticError) as exc:
        raise ValueError("Invalid ordinary TPEx numeric proof") from exc


def check_candidate(previous, following, days, observations, new, source_url):
    """Same check in repair planning and archive publish / replay verification."""
    day = new[0]
    if day not in observations or observations[day] != (new, source_url):
        raise ValueError("Replacement differs from the same-basis official observation")
    index = days.index(day)
    return interval_reason(Decimal(previous[4]), Decimal(new[4]), Decimal(following[4]),
                           index, len(days) - 1 - index)


def valid_fetched_at(value, day):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.tzinfo is not None and stamp.date() >= date.fromisoformat(day)
    except (TypeError, ValueError):
        return False

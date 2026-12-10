"""Offline receipt and price envelope for a proven ordinary Taiwan segment."""
from datetime import date, datetime, time, timedelta, timezone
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
SYMBOL = re.compile(r"[0-9][A-Z0-9]{3,5}\.TW(?:O)?")
# Historical listed common stock needs an uninterrupted reference chain plus
# five earlier traded sessions. Products with different rules require actual
# published price bands instead of inferring ordinary limits from their prices.
# The 9xxx namespace is mixed (including legacy four-digit depositary
# receipts). Only admit 9xxx equities positively identified in the TWSE
# listed-stock ISIN register, not every ticker starting with 9:
# https://isin.twse.com.tw/isin/class_main.jsp?issuetype=1&market=1
# 9802 is a first listing; all listed 99xx below have domestic stock ISINs.
# Unknown additions deliberately require another positive classification.
TWSE_9XXX_STOCKS = frozenset("""
9802 9902 9904 9905 9906 9907 9908 9910 9911 9912 9914 9917 9918 9919 9921
9924 9925 9926 9927 9928 9929 9930 9931 9933 9934 9935 9937 9938 9939 9940
9941 9942 9943 9944 9945 9946 9955 9958
""".split())
TWSE_COMMON = re.compile(r"(?:[1-8][0-9]{3}|" + "|".join(sorted(TWSE_9XXX_STOCKS)) + r")\.TW")
TAIPEI = timezone(timedelta(hours=8))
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


def established_dates(history):
    """The last five recorded positive-volume sessions strictly before the left anchor."""
    return [row[0] for row in history if row[5] and Decimal(row[5]) > 0][-5:]


def checked_observations(symbol, previous, following, calendar, receipt, normalize, *, breaches=None):
    """At issuance verify independent calendar; at replay use its frozen receipt."""
    if not SYMBOL.fullmatch(symbol) or not isinstance(receipt, dict):
        raise ValueError("Unproven ordinary segment")
    required = {"symbol", "factor", "rows"}
    if not required <= receipt.keys() <= required | {"sessions", "establishedOn"} or receipt["symbol"] != symbol:
        raise ValueError("Invalid segment receipt identity")
    # The earliest v2 shape already records every calendar session in rows.
    frozen = receipt.get("sessions")
    if frozen is None and "sessions" not in receipt:
        try:
            frozen = [row["native"][0] for row in receipt["rows"]]
        except (TypeError, KeyError, IndexError) as exc:
            raise ValueError("Invalid legacy session proof") from exc
    if not isinstance(frozen, list) or not all(isinstance(day, str) and date.fromisoformat(day).isoformat() == day for day in frozen):
        raise ValueError("Invalid session list")
    days = session_window(calendar if calendar is not None else frozen, previous[0], following[0])
    if days is None or days != frozen:
        raise ValueError("Receipt session list does not match the trading interval")
    market = "tpex" if symbol.endswith(".TWO") else "twse"
    try:
        scale = _decimal(receipt["factor"])
        rows = receipt["rows"]
        if scale <= 0 or not isinstance(rows, list) or len(rows) != len(days):
            raise ValueError("Incomplete ordinary TPEx segment proof")
        observations = {}
        prior_close = None
        limits = None
        for i, (day, proof) in enumerate(zip(days, rows, strict=False)):
            if not isinstance(proof, dict) or set(proof) != {"native", "change", "nextLimits", "sourceUrl", "sha256"}:
                raise ValueError("Invalid segment session proof")
            native, url = proof["native"], proof["sourceUrl"]
            if (not isinstance(native, list) or len(native) != 6 or native[0] != day
                    or url not in url_candidates(market, day) or not re.fullmatch("[a-f0-9]{64}", proof["sha256"])):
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
                if reference != prior_close or close - change != reference:
                    raise ValueError("Unproven ordinary reference or exceptional TPEx session")
                if not lower <= observed[3] <= observed[2] <= upper:
                    if breaches is None:
                        raise ValueError("Official OHLC contradicts the ordinary daily limit")
                    breaches.add(day)
            raw_limits = proof["nextLimits"]
            if i < len(days) - 1:
                if raw_limits is None and market == "twse" and TWSE_COMMON.fullmatch(symbol):
                    # A five-session listing exemption cannot apply to a stock
                    # already observed trading this far before the left anchor.
                    established = receipt.get("establishedOn")
                    if not isinstance(established, list) or len(established) != 5 or established != sorted(set(established)) or established[-1] >= days[0]:
                        raise ValueError("Missing established trading history")
                    if not all(date.fromisoformat(day).isoformat() == day for day in established):
                        raise ValueError("Invalid trading history")
                    raw_limits = [close, close * UP, close * DOWN]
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
        return stamp.tzinfo is not None and stamp >= datetime.combine(date.fromisoformat(day), time(14, 30), TAIPEI)
    except (TypeError, ValueError):
        return False

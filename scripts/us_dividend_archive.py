"""Proof for appending US daily bars without dividend-adjusting the permanent archive."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache


@dataclass(frozen=True)
class CashEvent:
    symbol: str
    currency: str | None
    ex_date: str
    amount: str


def _row(row):
    if len(row) != 6 or date.fromisoformat(row[0]).isoformat() != row[0]:
        raise ValueError("invalid daily bar")
    o, h, low, c, v = (Decimal(str(x)) for x in row[1:])
    if (not all(x.is_finite() for x in (o, h, low, c, v)) or low <= 0
            or not low <= min(o, c) <= max(o, c) <= h or v < 0 or v != v.to_integral_value()):
        raise ValueError("invalid OHLCV")
    return o, h, low, c, v


def normalized_witness(day, values, normalize):
    """Reject malformed independent bars before the archive's display-precision rounding."""
    try:
        row = (day, *(values[k] for k in ("Open", "High", "Low", "Close", "Volume")))
        _row(row)
        return normalize(row)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError):
        return None


# One adjusted/unadjusted basis must be distinguishable from ordinary feed variance.
MAX_WITNESS_SESSIONS = 126  # one bounded single-symbol SIP batch (~six months)
MAX_WITNESS_DAYS = 210
SOURCE_ATTR = "verified_daily_corporate_actions"


def corroborates(expected, witness, factor=Decimal(1)):
    """Allow 5bp or one tick in price; consolidated volume must agree within 15%."""
    if expected[0] != witness[0]:
        return False
    a, b = _row(expected), _row(witness)
    if abs(a[4] - b[4]) > b[4] * Decimal(".15"):
        return False
    for seen, raw in zip(a[:4], b[:4], strict=True):
        target = raw * factor
        tick = Decimal(".01") if target >= 1 else Decimal(".0001")
        if abs(seen - target) > max(tick, target * Decimal(".0005")):
            return False
    return True


def same_basis(before, after, factor):
    # These are observations of the *same* feed across downloads, not different venues.
    return all(abs(y - x * factor) <= Decimal(".00011") + x * Decimal(".0000002")
               for x, y in zip(before[:4], after[:4], strict=True))


def verified_append(symbol, retained, source, event, independent, sessions):
    """Preserve archived rows. For pre-ex tail bars only SIP supplies raw prices."""
    if not isinstance(event, CashEvent) or event.symbol != symbol or event.currency != "USD":
        return None
    try:
        old = {r[0]: r for r in retained}
        src = {r[0]: r for r in source}
        if (not old or len(old) != len(retained) or len(src) != len(source)
                or list(src) != sorted(src) or list(old) != sorted(old) or not old.keys() <= src.keys()):
            return None
        tip = max(old)
        new = [d for d in src if d > tip]
        if list(sessions) != new or event.ex_date not in (old.keys() | set(new)):
            return None
        previous = max(d for d in old.keys() | set(new) if d < event.ex_date)
        prior_raw = old.get(previous) or independent[previous]
        if not corroborates(old[tip], independent[tip]) or prior_raw[0] != previous:
            return None
        prior_close = _row(prior_raw)[3]
        amount = Decimal(str(event.amount))
        if not amount.is_finite() or not 0 < amount < prior_close:
            return None
        factor = 1 - amount / prior_close
        changed = False
        for d, row in old.items():
            before, after = _row(row), _row(src[d])
            if before[4] != after[4] or not same_basis(before, after, factor if d < event.ex_date else 1):
                return None
            changed |= d < event.ex_date and not same_basis(before, after, 1)
        if not changed:
            return None
        appended = []
        for d in new:
            pre = d < event.ex_date
            if not corroborates(src[d], independent[d], factor if pre else Decimal(1)):
                return None
            appended.append(independent[d] if pre else src[d])
        return tuple(appended)
    except (InvalidOperation, ValueError, TypeError, IndexError, KeyError, ArithmeticError):
        return None


def proved_split(retained, fresh, splits):
    """Only an explicit split *and* compatible OHLC/share-volume basis may rewrite."""
    try:
        max_day = max(fresh)
        changed = False
        for row in retained:
            factor = Decimal(1)
            for ex, new_shares, old_shares in splits:
                if row[0] < ex <= max_day:
                    factor *= Decimal(old_shares) / Decimal(new_shares)
            before, after = _row(row), _row(fresh[row[0]])
            if not same_basis(before, after, factor):
                return False
            if abs(before[-1] / factor - after[-1]) > 1:
                return False
            changed |= factor != 1 and before[-1] > 0 and before[-1] != after[-1]
        return changed
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return False


def events_for_tail(result, symbol, first, last, *, split_after=None):
    """Only splits in (archive tip, last] conflict, not decades-old split metadata."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        events = result.get("events") or {}
        meta = result.get("meta") or {}
        def day(item):
            return datetime.fromtimestamp(item["date"], ZoneInfo("America/New_York")).date().isoformat()
        conflicting = any((split_after < day(s) if split_after else first <= day(s)) and day(s) <= last
                          for s in (events.get("splits") or {}).values())
        if conflicting:
            return [None]
        out = []
        for item in (events.get("dividends") or {}).values():
            ex = day(item)
            if first <= ex <= last:
                currency = item.get("currency")
                if (meta.get("symbol") != symbol or meta.get("currency") != "USD"
                        or meta.get("exchangeTimezoneName") != "America/New_York"
                        or meta.get("dataGranularity") != "1d"):
                    currency = None
                out.append(CashEvent(symbol, currency, ex, item.get("amount")))
        return out
    except (TypeError, ValueError, KeyError, OverflowError, OSError, AttributeError):
        return [None]


def completed_sessions(start, end):
    """Strictly after start, through end's settled close, including XNYS early closes."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from exchange_calendars import get_calendar
    end_day = end.astimezone(ZoneInfo("America/New_York")).date()
    calendar = get_calendar("XNYS", start=start - timedelta(days=8), end=end_day + timedelta(days=8))
    return [d.date().isoformat() for d in calendar.sessions_in_range(start, end_day)
            if d.date() > start and calendar.session_close(d).to_pydatetime() + timedelta(minutes=30) <= end]


@lru_cache(maxsize=64)
def _xnys_close(day):
    from datetime import timedelta
    from exchange_calendars import get_calendar
    cal = get_calendar("XNYS", start=day - timedelta(days=8), end=day + timedelta(days=8))
    return cal.session_close(day).to_pydatetime() if cal.is_session(day) else None


def today_complete(local):
    """Keep the existing 30-minute settlement margin, including on half days."""
    from datetime import time, timedelta
    try:
        close = _xnys_close(local.date())
    except ImportError:
        # Consumers without the exchange calendar keep the old conservative cutoff.
        return local.weekday() < 5 and local.time() >= time(16, 30)
    return close is not None and local >= close + timedelta(minutes=30)

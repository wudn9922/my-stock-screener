"""Proof for appending US daily bars without dividend-adjusting the permanent archive."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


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


def verified_append(symbol, retained, source, event, independent, sessions):
    """Return *only new rows*, or None. No correction receipt or rewritten old OHLCV.

    Inputs are canonical archive rows. Caller binds the event to the dollar-denominated
    ticker and the independent split-only bar feed to the same instrument. Never use
    adjclose as a replacement for raw close. Only the narrow one-new-event case is
    admissible; missing sessions or unexplained price/volume changes remain blocked.
    """
    if not isinstance(event, CashEvent) or event.symbol != symbol or event.currency != "USD":
        return None
    try:
        dates = [r[0] for r in retained]
        src = {r[0]: r for r in source}
        if (not dates or dates != sorted(set(dates)) or len(src) != len(source)
                or list(src) != sorted(src) or not set(dates) <= src.keys()):
            return None
        new = [d for d in src if d > dates[-1]]
        if (not new or list(sessions) != new or new[0] != event.ex_date
                or not {dates[-1], *new} <= independent.keys()):
            return None
        # The previous unadjusted close and every appended bar must independently agree.
        old = _row(retained[-1])
        if _row(independent[dates[-1]]) != old or independent[dates[-1]][0] != dates[-1]:
            return None
        for d in new:
            if independent[d][0] != d or _row(src[d]) != _row(independent[d]):
                return None
        amount = Decimal(str(event.amount))
        if not amount.is_finite() or not 0 < amount < old[3]:
            return None
        factor = 1 - amount / old[3]
        # Four-decimal archive rounding on both observations and a small float32 ULP.
        # Reject differences indistinguishable from rounding, and never scale volume.
        changed = False
        for row in retained:
            before, after = _row(row), _row(src[row[0]])
            if before[-1] != after[-1]:
                return None
            for x, y in zip(before[:4], after[:4], strict=True):
                tol = Decimal(".00011") + x * Decimal(".0000002")
                if abs(y - x * factor) > tol:
                    return None
                changed |= abs(y - x) > tol
        return tuple(src[d] for d in new) if changed else None
    except (InvalidOperation, ValueError, TypeError, IndexError, KeyError, ArithmeticError):
        return None


def looks_like_cash_rebase(retained, fresh):
    """A shape is grounds for a hold, never proof to release it."""
    try:
        factor = _row(fresh[retained[-1][0]])[3] / _row(retained[-1])[3]
        if not 0 < factor < 1:
            return False
        meaningful = False
        for row in retained:
            before, after = _row(row), _row(fresh[row[0]])
            if before[-1] != after[-1]:
                return False
            for x, y in zip(before[:4], after[:4], strict=True):
                tol = Decimal(".00011") + x * Decimal(".0000002")
                if abs(x * factor - y) > tol:
                    return False
                meaningful |= abs(x-y) > tol
        return meaningful
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError):
        return False


def events_for_tail(result, symbol, first, last):
    """Read cash events only from the named New York daily response, on appended dates."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if not isinstance(result, dict):
        return []
    events = result.get("events") or {}
    meta = result.get("meta") or {}
    div = events.get("dividends") or {}
    if not isinstance(div, dict) or not div:
        return []
    out = []
    try:
        for item in div.values():
            day = datetime.fromtimestamp(item["date"], ZoneInfo("America/New_York")).date().isoformat()
            if first <= day <= last:
                currency = item.get("currency")
                if (meta.get("symbol") != symbol or meta.get("currency") != "USD"
                        or meta.get("exchangeTimezoneName") != "America/New_York"
                        or meta.get("dataGranularity") != "1d" or events.get("splits")):
                    currency = None
                out.append(CashEvent(symbol, currency, day, item.get("amount")))
    except (TypeError, ValueError, KeyError, OverflowError, OSError, AttributeError):
        return [None]  # Ambiguous corporate action must never become a correction.
    return out


def completed_sessions(start, end):
    """Strictly after start, through end's actual close; includes XNYS early closes."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from exchange_calendars import get_calendar
    end_day = end.astimezone(ZoneInfo("America/New_York")).date()
    calendar = get_calendar("XNYS", start=start - timedelta(days=8), end=end_day + timedelta(days=8))
    return [d.date().isoformat() for d in calendar.sessions_in_range(start, end_day)
            if d.date() > start and calendar.session_close(d).to_pydatetime() <= end]

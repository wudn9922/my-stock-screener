"""Private, dimensionless US decision factors. Never write action data to price files."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
import logging

from breakout_alert.cash_dividend_basis import cash_factor
from breakout_alert.us_cash import NY, calendar

ATTR = "_usDecisionFactors"
LOG = logging.getLogger(__name__)


def local_day(stamp):
    return (stamp.astimezone(NY) if stamp.tzinfo else stamp).date()


@lru_cache(maxsize=8192)
def previous(day):
    try:
        return calendar().previous_session(day.isoformat()).date()
    except (ValueError, KeyError, ImportError):
        return None


def number(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and n > 0:
            return n
    except (ValueError, ArithmeticError):
        pass
    return None


def window(closes, payments):
    """Inputs from one response. Both sides ALREADY use the same split units."""
    if not closes:
        return None
    grouped = defaultdict(list)
    for day, amount in payments:
        grouped[day].append(number(amount))
    factors = {}
    for day, amounts in grouped.items():
        before = number(closes.get(previous(day)))
        factor = cash_factor(before, sum(amounts)) if before and all(amounts) else None
        factors[day.isoformat()] = str(factor) if factor else None
    return dict(start=min(closes).isoformat(), through=max(closes).isoformat(), factors=factors)


def from_frame(frame):
    """yfinance uses zero placeholders on non-event days. Explicit chart events never do."""
    if frame is None or not {"Close", "Dividends"} <= set(frame):
        return None
    if not all(isinstance(stamp, datetime) for stamp in frame.index):
        return None
    closes, payments = {}, []
    volumes = frame["Volume"] if "Volume" in frame else [1] * len(frame)
    for stamp, price, amount, volume in zip(frame.index, frame.Close, frame.Dividends, volumes, strict=True):
        day = local_day(stamp)
        # Batch reindexing can insert entirely empty rows from another listing.
        if not number(price) and not number(amount):
            continue
        if day not in closes or closes[day] is None:
            closes[day] = price if number(volume) else None
        if str(amount) not in ("0", "0.0"):
            payments.append((day, amount))
    return window(closes, payments) if payments else None


def from_chart(payload, symbol):
    """Do not treat a missing action feed as a certified empty dividend history."""
    chart = payload["chart"]
    (result,) = chart["result"]
    meta = result["meta"]
    if (
        chart.get("error")
        or meta.get("symbol") != symbol
        or meta.get("currency") != "USD"
        or meta.get("exchangeTimezoneName") != "America/New_York"
        or meta.get("dataGranularity") != "1d"
    ):
        return None
    events = result.get("events", {}).get("dividends")
    if not isinstance(events, dict) or not events:
        return None
    (quote,) = result["indicators"]["quote"]
    closes = {}
    for stamp, price, volume in zip(result["timestamp"], quote["close"], quote["volume"], strict=True):
        day = datetime.fromtimestamp(stamp, NY).date()
        if day in closes:
            return None
        closes[day] = price if number(volume) else None
    return window(
        closes, [(datetime.fromtimestamp(e["date"], NY).date(), e.get("amount")) for e in events.values()]
    )


def select(record, first, last):
    """Return only events effective by this session. Never silently bridge missing data."""
    try:
        if not record or date.fromisoformat(record["through"]) < last:
            return {}, [last]
        start = date.fromisoformat(record["start"])
        factors, pending = {}, set()
        if start > first:
            pending.add(min(last, start))
        for key, raw in record["factors"].items():
            day = date.fromisoformat(key)
            if first < day <= last:
                value = number(raw)
                if value and value < 1:
                    factors[day] = value
                else:
                    pending.add(day)
        return factors, sorted(pending)
    except (ValueError, AttributeError, TypeError, KeyError):
        return {}, [last]


def compare(symbol, factors, official):
    """An SEC discrepancy can never select, invalidate or replace a Yahoo factor."""
    for day, factor in official:
        if factor and (day not in factors or abs(factors[day] - factor) > Decimal("0.000001")):
            LOG.warning("US cash comparison differs: %s %s (Yahoo decision unchanged)", symbol, day)

"""Project Atlas trend anchors on regular-session bars, not wall-clock seconds."""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

INTERVALS = {"5m": 300, "15m": 900, "30m": 1800, "1H": 3600, "4H": 14400}


def parse_quote_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def quote_date(dt, market):
    """A trade timestamp is an instant, even when it happens to be UTC midnight."""
    return dt.astimezone(ZoneInfo("America/New_York" if market == "US" else "Asia/Taipei")).date()


def bar_date(dt, market, timeframe):
    utc = dt.astimezone(timezone.utc)
    if market == "US":
        # Accept legacy UTC-midnight day anchors; current US bars use New York.
        if timeframe != "1D" or not any((utc.hour, utc.minute, utc.second, utc.microsecond)):
            return utc.date()
    return quote_date(dt, market)


def period_index(dt, market, timeframe, *, anchor=False):
    day = bar_date(dt, market, timeframe) if anchor else quote_date(dt, market)
    zone = ZoneInfo("Asia/Taipei") if market == "TW" else timezone.utc
    if timeframe == "1M":
        index = day.year * 12 + day.month - 1
        lower = datetime(day.year, day.month, 1, tzinfo=zone)
        year, month = divmod(index + 1, 12)
        upper = datetime(year, month + 1, 1, tzinfo=zone)
    else:
        index = (day.toordinal() - 1) // 7
        lower = datetime.combine(day - timedelta(days=day.weekday()), datetime.min.time(), zone)
        upper = lower + timedelta(days=7)
    return index + (dt.timestamp() - lower.timestamp()) / (upper.timestamp() - lower.timestamp()) if anchor else index


@lru_cache(maxsize=64)
def market_bars(market, timeframe, start, end, daily_utc=False):
    # Load the existing exchange calendar lazily: static lines and offline
    # drawing tests don't need pandas, the calendar, or any external service.
    from breakout_alert.market_clock import (
        TW_CALENDAR_NAME, US_CALENDAR_NAME, get_exchange_calendar,
    )
    calendar = get_exchange_calendar(TW_CALENDAR_NAME if market == "TW" else US_CALENDAR_NAME)
    sessions = calendar.sessions_in_range(start.isoformat(), end.isoformat())
    if timeframe == "1D":
        stamps = (session.timestamp() if daily_utc else
                  calendar.session_open(session).timestamp() for session in sessions)
        return tuple(stamps), {}
    interval = INTERVALS[timeframe]
    opens_and_closes = [(int(calendar.session_open(s).timestamp()),
                        int(calendar.session_close(s).timestamp())) for s in sessions]
    bars = tuple(t for opened, closed in opens_and_closes for t in range(opened, closed, interval))
    closes = {datetime.fromtimestamp(opened, timezone.utc).date(): closed
              for opened, closed in opens_and_closes}
    return bars, closes


def project_trend(geometry, market, timeframe, quoted_at):
    """Return the level at the quote's K-bar, or None for unverified geometry."""
    quote = parse_quote_time(quoted_at)
    t0, p0, t1, p1, anchor_span = geometry
    if quote is None or quote.timestamp() < t0:
        return None
    try:
        a = datetime.fromtimestamp(t0, timezone.utc)
        b = datetime.fromtimestamp(t1, timezone.utc)
        if timeframe in {"1W", "1M"}:
            start, end = (period_index(d, market, timeframe, anchor=True) for d in (a, b))
            current = period_index(quote, market, timeframe)
        else:
            first = bar_date(a, market, "1D")
            session_day = quote_date(quote, market)
            last = max(bar_date(b, market, "1D"), session_day)
            # Bound intraday allocations; daily is still bounded by the
            # already configured exchange calendar.
            if timeframe != "1D" and (last - first).days > 366:
                return None
            utc_daily = (timeframe == "1D" and market == "US" and
                         not any((a.hour, a.minute, a.second, a.microsecond)))
            bars, closes = market_bars(market, timeframe, first - timedelta(days=7),
                               last + timedelta(days=7), utc_daily)

            def anchor_position(stamp):
                i = bisect_right(bars, stamp) - 1
                if not 0 <= i < len(bars) - 1:
                    raise ValueError("anchor outside trading calendar")
                return i + (stamp - bars[i]) / (bars[i + 1] - bars[i])

            start, end = anchor_position(t0), anchor_position(t1)
            # Legacy daily bars are date keys, not midnight market sessions.
            # A US post-market trade at 19:00 ET can be on the next UTC day.
            query = (datetime.combine(session_day, datetime.min.time(), timezone.utc).timestamp()
                     if utc_daily else quote.timestamp())
            current = bisect_right(bars, query) - 1
            if current < 0 or bar_date(datetime.fromtimestamp(bars[current], timezone.utc),
                                      market, "1D") != session_day:
                return None
            if timeframe != "1D" and (
                quote.timestamp() - bars[current] >= INTERVALS[timeframe]
                or quote.timestamp() >= closes.get(quote.astimezone(timezone.utc).date(), 0)
            ):
                return None
        # If the actual chart skipped bars or uses a different calendar/grid,
        # its stored anchor distance tells us not to guess a threshold.
        if current < start or end <= start or abs((end - start) - anchor_span) > 0.05:
            return None
        return p0 + (p1 - p0) * (current - start) / (end - start)
    except (ValueError, OSError, OverflowError, KeyError, RuntimeError):
        return None

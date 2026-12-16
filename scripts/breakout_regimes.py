"""Signal-day market breadth; unavailable observations are never carried across sessions."""
import csv
import json
from collections import defaultdict, deque
from datetime import date, timedelta
from math import fsum, isfinite
from statistics import median

from breakout_outcomes import summarize_attempts


def regime(pct):
    if isinstance(pct, bool) or not isinstance(pct, (float, int)) or not isfinite(pct) or not 0 <= pct <= 100:
        return None
    return "strong" if pct >= 60 else "medium" if pct >= 40 else "weak"


def us_history(path):
    result = {}
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                try:
                    stamp = date.fromisoformat(row["date"]).isoformat()
                    value = float(row["pct60"])
                    if stamp in result or regime(value) is None:
                        result[stamp] = None  # ambiguity, not a market reading
                    else:
                        result[stamp] = value
                except (KeyError, TypeError, ValueError):
                    continue
    except (OSError, csv.Error, UnicodeError):
        return {}
    return result


def group_outcomes(events, attempts, breadth, mature_days):
    """Reuse the public 5-day rule outcomes AND the distinct legacy as-of return cohort."""
    buckets = {name: ([], []) for name in ("strong", "medium", "weak")}
    unknown = 0
    for event, attempt in zip(events, attempts, strict=True):
        name = regime(breadth.get(event["date"].date().isoformat()))
        if name is None:
            unknown += 1
            continue
        observations, returns = buckets[name]
        observations.append(attempt)
        if event["hold"] >= mature_days:
            returns.append(event["ret"])
    result = {"unclassifiedN": unknown}
    for name, (observations, returns) in buckets.items():
        result[name] = {"comparison": summarize_attempts(observations),
                        "returnN": len(returns), "medianReturn": round(float(median(returns)) * 100, 2) if returns else None}
    return result


def tw_history(path, *, require_liquidity=False):
    try:
        market = json.loads(path.read_text(encoding="utf-8"))["markets"]["tw"]
        if market.get("scope") != "full" or (require_liquidity and not market.get("liquidity")):
            return {}
        history = market["history"]
        dates, pcts = history["dates"], history["ma60Pct"]
        if len(set(dates)) != len(dates):
            return {}
        return {date.fromisoformat(d).isoformat(): p for d, p in zip(dates, pcts, strict=True) if regime(p) is not None}
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def archive_breadth(archive, symbols, listed, wanted, closed, min_coverage, *, use_liquidity=False):
    """Read each required annual CSV once, rolling forward over witnessed TW symbol history.

    Use today's verified roster (the same survivorship limitation as the report). Older
    dates without representative coverage stay unknown. Only a lookback is read; the last
    available year is clipped before a corporate-action witness or later close can be used.
    """
    from kline_archive import LOG, symbol_rows
    import kline_integrity as ki
    from tw_archive_split_basis import apply_rows, number

    journal = archive / LOG
    if not wanted or not listed or not journal.is_file():
        return {}
    first, last = date.fromisoformat(min(wanted)), date.fromisoformat(max(wanted))
    warmup = first - timedelta(days=366)
    years = {str(y) for y in range(warmup.year, last.year + 1)}
    start_day, end_day = warmup.isoformat(), last.isoformat()
    try:
        factors = ki.tw_price_factors(journal)
        log = ki.read_log(journal)
        excluded = defaultdict(set)
        for event in log["quarantined"]:
            excluded[event["symbol"]].add(event["date"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    above, total, low = defaultdict(int), defaultdict(int), defaultdict(int)
    if use_liquidity:
        import pandas as pd
        from scripts import indicator_liquidity as liquidity
        sessions = liquidity.sessions_for('tw', warmup, last, closed)
    for symbol in symbols:
        try:
            rows = [r for r in symbol_rows(archive, symbol, years)
                    if start_day <= r[0] <= end_day and r[0] not in excluded[symbol]]
            volume_rows = rows
            rows = apply_rows(rows, factors.get(symbol))
        except (OSError, ValueError):
            continue
        states = None
        if use_liquidity:
            volumes = {pd.Timestamp(r[0]): number(r[5]) for r in volume_rows if (number(r[4]) or 0) > 0}
            states = liquidity.classify_volume(pd.Series(volumes, dtype=float).reindex(sessions), 'tw')
            for day in wanted:
                low[day] += int(states.get(pd.Timestamp(day), liquidity.UNKNOWN) == liquidity.LOW)
        closes = deque(maxlen=60)
        for row in rows:
            day, close, volume = row[0], number(row[4]), number(row[5])
            if day in closed or date.fromisoformat(day).weekday() >= 5 or close is None or close <= 0:
                continue
            # Match build_breadth._daily_flags: SMA over the symbol's valid closes,
            # but no vote on a date without positive volume.
            closes.append(close)
            if day in wanted and len(closes) == 60 and volume is not None and volume > 0:
                if states is not None and states.get(pd.Timestamp(day)) != liquidity.QUALIFIED:
                    continue
                total[day] += 1
                above[day] += int(close * 60 > fsum(closes))
    return {d: round(100 * above[d] / n, 1) for d, n in total.items() if listed > low[d] and n / (listed - low[d]) >= min_coverage}

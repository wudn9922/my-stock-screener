"""Foreign-ownership changes of every Taiwan stock, compact enough for a phone to rank.

tw-chips.json keeps 120 sessions of every chip figure (8 MB). Pages assembly derives this small file from it, so the
ranking page (atlas/src/report/foreignRanking.ts) needs no new source and is never older than the ownership file.
The ratio also jumps when shares are issued, swapped or reclassified; on such a day the exchanges' own record of what
foreign investors bought and sold (research/institutions) is ranked instead.
"""
import json
import re
from datetime import date
from itertools import pairwise

from research_store import decode

HORIZONS = (5, 21, 63)  # sessions; the same windows as r5 / r21 / r63 in universe.json
TREND_STEP = 3
STEADY_WEEKS = 13
RECENT_WEEKS = 4
LINE_WEEKS = 8
JUMP = 1.0  # percentage points a day may differ from the trades before it is not trading; ordinary days differ by under 0.5
SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?\.(TW|TWO)")


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _field(record, shapes, name):
    return decode(record[1 + shapes[record[0]].index(name)], shapes)


def foreign_trades(report):
    """{symbol: {day: net shares foreign investors bought}}, reading only that column of the 80 MB store."""
    storage = json.loads((report / "research/institutions.json").read_text(encoding="utf-8"))["storage"]["markets"]
    trades = {}
    for market in ("TW", "TWO"):
        shapes = storage[market]["shapes"]
        records = json.loads((report / "research" / storage[market]["path"]).read_text(encoding="utf-8"))
        for symbol, record in zip(sorted(storage[market]["records"]), records, strict=True):
            rows = record[1 + shapes[record[0]].index("rows")][1:]
            trades[symbol] = {_field(row, shapes, "date"): _field(row, shapes, "foreignExDealer")["net"] for row in rows}
    return trades


def _traded(series, axis, holders, trades):
    """The series with every jump that trading does not explain replaced by the trades of those days."""
    totals = [(week["date"], week["totalShares"]) for week in holders or () if week.get("totalShares")]
    if not totals or not trades:
        return series
    result, last, shift = list(series), None, 0.0
    for at in range(len(series) - 1, -1, -1):  # Backwards, so today's holding stays as published.
        if series[at] is None:
            continue
        if last is not None:
            net = [trades.get(day) for day in axis[at + 1:last + 1]]
            if all(map(_number, net)):
                issued = next((shares for day, shares in reversed(totals) if day <= axis[last]), totals[0][1])
                excess = series[last] - series[at] - 100 * sum(net) / issued
                if abs(excess) >= JUMP:
                    shift += excess
        result[at] = series[at] + shift
        last = at
    return result


def _change(series, sessions):
    """[percentage points, sessions that rose, sessions that fell] over the last `sessions`; None without a figure at the start."""
    window = series[-sessions - 1:]
    if len(window) <= sessions or window[0] is None:
        return None
    known = [round(value, 4) for value in window if value is not None]
    steps = list(pairwise(known))
    return [round(window[-1] - window[0], 2), sum(b > a for a, b in steps), sum(b < a for a, b in steps)]


def _week_ends(axis):
    """Positions of the last session of each of the latest STEADY_WEEKS + 1 weeks; the running week ends today."""
    ends = {date.fromisoformat(day).isocalendar()[:2]: at for at, day in enumerate(axis)}
    return list(ends.values())[-STEADY_WEEKS - 1:]


def _week_points(series, ends):
    """The holding at the end of each week; None unless all STEADY_WEEKS + 1 are known."""
    points = [next((series[at] for at in range(end, max(end - 5, -1), -1) if series[at] is not None), None) for end in ends]
    return None if len(points) <= STEADY_WEEKS or None in points else points


def _buying(points):
    """[percentage points over 13 weeks, that gain over the sum of all weekly moves, percentage points over the latest
    4 weeks]. The middle figure is 1 when no week fell and 0.6 when the falls took
    back a quarter of the rises."""
    gain, moved = points[-1] - points[0], sum(abs(b - a) for a, b in pairwise(points))
    return [round(gain, 2), round(gain / moved, 3) if moved > 1e-9 else 0, round(points[-1] - points[-1 - RECENT_WEEKS], 2)]


def _line(points):
    """[percentage points over the latest 8 weeks, R² of a straight line through those weeks]: 1 rises (or falls) evenly."""
    window = points[-LINE_WEEKS - 1:]
    middle, mean = LINE_WEEKS / 2, sum(window) / len(window)
    spread = sum((value - mean) ** 2 for value in window)
    slope = sum((at - middle) * (value - mean) for at, value in enumerate(window))
    fit = slope ** 2 / (spread * sum((at - middle) ** 2 for at in range(len(window)))) if spread > 1e-9 else 0
    return [round(window[-1] - window[0], 2), round(min(fit, 1), 3)]


def foreign_ranking(chips, trades):
    axes = chips["axes"]["foreign"]
    ends = {market: _week_ends(axis) for market, axis in axes.items()}
    stocks = {}
    for symbol, stock in chips["stocks"].items():
        match = SYMBOL.fullmatch(symbol)
        foreign = stock.get("foreign") if isinstance(stock, dict) else None
        if not match or not isinstance(foreign, dict):
            continue
        market = "twse" if match[1] == "TW" else "tpex"
        axis = axes[market]
        series = foreign.get("series")
        # A stock without today's figure (halted, delisted) has no change up to today to rank.
        if not isinstance(series, list) or len(series) != len(axis) or not _number(series[-1]):
            continue
        series = [value if _number(value) else None for value in series]
        traded = _traded(series, axis, stock.get("largeHolders"), trades.get(symbol))
        weeks = _week_points(traded, ends[market])
        stocks[symbol] = {
            "pct": series[-1],
            "changes": [_change(traded, sessions) for sessions in HORIZONS],
            "buying": weeks and _buying(weeks),
            "line": weeks and _line(weeks),
            "trend": series[-HORIZONS[-1] - 1:][::-TREND_STEP][::-1],
        }
    if not stocks:
        raise ValueError("no stock has a current foreign holding")
    return {"version": 1, "horizons": list(HORIZONS),
            "days": {market: {"asOf": axis[-1],
                              "from": [axis[-n - 1] if len(axis) > n else None for n in HORIZONS]}
                     for market, axis in axes.items()},
            "stocks": stocks}


def write_rankings(report):
    """Like the per-stock slices: an unreadable source loses the ranking, never the deployment."""
    source = report / "tw-chips.json"
    if not source.exists():
        return 0
    try:
        chips = json.loads(source.read_text(encoding="utf-8"))
        body = json.dumps(foreign_ranking(chips, foreign_trades(report)), allow_nan=False, separators=(",", ":"))
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        print(f"::warning::No foreign ranking: {type(error).__name__}")
        return 0
    (report / "tw-foreign-ranking.json").write_text(body, encoding="utf-8")
    return 1

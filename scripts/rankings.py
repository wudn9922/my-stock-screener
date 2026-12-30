"""Foreign-ownership changes of every Taiwan stock, compact enough for a phone to rank.

tw-chips.json keeps 120 sessions of every chip figure (8 MB). Pages assembly derives this small file from it, so the
ranking page (atlas/src/report/foreignRanking.ts) needs no new source and is never older than the ownership file.
"""
import json
import re

HORIZONS = (5, 21, 63)  # sessions; the same windows as r5 / r21 / r63 in universe.json
TREND_STEP = 3
SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?\.(TW|TWO)")


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _change(series, sessions):
    """[percentage points, sessions that rose, sessions that fell] over the last `sessions`; None without a figure at the start."""
    window = series[-sessions - 1:]
    if len(window) <= sessions or window[0] is None:
        return None
    known = [value for value in window if value is not None]
    steps = list(zip(known, known[1:]))
    return [round(window[-1] - window[0], 2), sum(b > a for a, b in steps), sum(b < a for a, b in steps)]


def foreign_ranking(chips):
    axes = chips["axes"]["foreign"]
    stocks = {}
    for symbol, stock in chips["stocks"].items():
        match = SYMBOL.fullmatch(symbol)
        foreign = stock.get("foreign") if isinstance(stock, dict) else None
        if not match or not isinstance(foreign, dict):
            continue
        axis = axes["twse" if match[1] == "TW" else "tpex"]
        series = foreign.get("series")
        # A stock without today's figure (halted, delisted) has no change up to today to rank.
        if not isinstance(series, list) or len(series) != len(axis) or not _number(series[-1]):
            continue
        series = [value if _number(value) else None for value in series]
        stocks[symbol] = {
            "pct": series[-1],
            "changes": [_change(series, sessions) for sessions in HORIZONS],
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
    try:
        chips = json.loads((report / "tw-chips.json").read_text(encoding="utf-8"))
        body = json.dumps(foreign_ranking(chips), allow_nan=False, separators=(",", ":"))
    except FileNotFoundError:
        return 0
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        print(f"::warning::No foreign ranking from tw-chips.json: {type(error).__name__}")
        return 0
    (report / "tw-foreign-ranking.json").write_text(body, encoding="utf-8")
    return 1

"""Backtest for the "own bad years" size in scripts/conservative_pe_quantitative.py (offline, no network).

At every past quarter of every stock in docs/report/financials, compute history_downside() from the data up to
that quarter only, then compare it with the actual change in trailing-four-quarter net income one year later.
Reported by market and era: how often the actual change was worse (target: near one in five to one in four),
and the pinball loss at 20% (lower is better) beside the market-wide constant alone. The "unusual" groups are the
quarters where unusual_gain() takes high non-operating income off first; "plain" is the same quarters without that step.
Rows are overlapping company-quarters, so n is not a count of independent observations. Stocks without a
current statement file (delisted ones) are absent, which makes the bad tail look milder than it was.

  python -m scripts.backtest_earnings_history [docs/report/financials]
"""
import collections
import json
import math
from multiprocessing import Pool
from pathlib import Path
import sys

from scripts import conservative_pe_quantitative as q


def rows(path):
    try:
        quarters = q.comparable_statement(json.loads(Path(path).read_text(encoding="utf-8")))["quarterly"]
        ends, values = quarters["end"], quarters["values"]
        def column(name):
            raw = values.get(name)
            return ([v if type(v) in (int, float) and math.isfinite(v) else None for v in raw]
                    if isinstance(raw, list) and len(raw) == len(ends) else None)
        days, net, revenue = [q.iso_day(v) for v in ends], column("netIncome"), column("revenue")
        pretax, operating = column("pretaxIncome"), column("operatingIncome")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    if net is None or None in days:
        return []
    ttm = q.trailing_sums(days, net)
    market = "TW" if Path(path).stem.endswith((".TW", ".TWO")) else "US"
    output = []
    for i in range(q.HISTORY_MIN + 3, len(days) - 4):
        if ttm[i] is None or ttm[i] <= 0 or ttm[i + 4] is None or not 350 < (days[i + 4] - days[i]).days < 380:
            continue
        found = q.history_downside(days[:i + 1], net[:i + 1], revenue[:i + 1] if revenue else None)
        if found:
            unusual = q.unusual_gain(days[:i + 1], net[:i + 1], pretax and pretax[:i + 1], operating and operating[:i + 1])
            size = [-min(q.HISTORY_CAP, share) for share in (q.without_unusual(found[0], unusual), found[0])]
            output.append((market, days[i].year, *size, unusual > 0, max(-1.0, ttm[i + 4] / ttm[i] - 1)))
    return output


def pinball(actual, predicted):
    return 0.2 * (actual - predicted) if actual >= predicted else 0.8 * (predicted - actual)


def main(folder):
    groups = collections.defaultdict(list)
    with Pool() as pool:
        for found in pool.imap_unordered(rows, sorted(map(str, Path(folder).glob("*.json"))), 50):
            for market, year, predicted, plain, unusual, actual in found:
                era = "to 2020" if year <= 2020 else "from 2021"
                groups[market, era].append((predicted, actual))
                if unusual:
                    groups[market, era, "unusual"].append((predicted, actual))
                    groups[market, era, "unusual, plain"].append((plain, actual))
                groups[market, f"size {min(int(-predicted * 10), 6) * 10}%+"].append((predicted, actual))
    for key in sorted(groups):
        data = groups[key]
        print(*key, f"n={len(data)}", f"worse={sum(a < p for p, a in data) / len(data):.1%}",
              f"pinball={sum(pinball(a, p) for p, a in data) / len(data):.4f}",
              f"market-only={sum(pinball(a, -q.HISTORY_MARKET) for _, a in data) / len(data):.4f}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs/report/financials")

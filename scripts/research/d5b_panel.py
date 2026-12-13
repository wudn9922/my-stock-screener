"""Daily point-in-time panel for the academic factor study."""

from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
import csv
import gzip
import math

import numpy as np
import pandas as pd

from d5_panel import bars, read

HERE = Path(__file__).parent
H = (1, 5, 20, 60, 120)
START = "2025-01-01"


def scale(day, splits):
    # Convert share units to the same basis as the split-adjusted archive.
    return math.prod(r for ex, r in splits if day < ex <= "2026-12-11")


def surprises(history, delta, need):
    last = history[-8:]
    good = [x for x in last if np.isfinite(x)]
    history.append(delta)
    if len(good) >= need and np.std(good) > 1e-12:
        return delta / np.std(good, ddof=1)
    return np.nan


def monthly(rows):
    hist = {}
    for r in sorted(rows, key=lambda r: r["month"]):
        y, m = map(int, r["month"].split("-"))
        k = 12 * y + m - 1
        if (
            not r["reported"]
            or not r.get("priorYearRevenue")
            or r["priorYearRevenue"] < 0
            or r["revenue"] is None
        ):
            continue
        hist[k] = r["revenue"] / r["priorYearRevenue"] - 1
        if all(t in hist for t in range(k - 6, k)):
            past = [hist[t] for t in range(k - 6, k)]
            if np.std(past) > 1e-12:
                yield (
                    date(y + (m == 12), m % 12 + 1, 10).isoformat(),
                    (hist[k] - np.mean(past)) / np.std(past, ddof=1),
                )


def taiwan(report, financials, names):
    rev = read(report / "tw-monthly-revenue.json")["items"]
    eps = read(report / "fundamentals/tw-finmind.json")
    issued = defaultdict(list)
    with gzip.open(HERE / "d5b_tpex.csv.gz", "rt") as f:
        for day, s, n in list(csv.reader(f))[1:]:
            issued[s].append((day, int(n)))
    for s in names:
        path = financials / (s + ".json")
        doc = read(path) if path.exists() else {}
        splits = [
            (e["date"], e["ratio"])
            for e in doc.get("twSplits", {}).get("events", [])
            if e.get("ratio")
        ]
        for day, n in issued[s]:
            yield s, day, "shares", n * scale(day, splits)
        for day, z in monthly(rev.get(s, {}).get("rows", [])):
            yield s, day, "REV", z
        if doc.get("currency") == "TWD" and doc.get("annual"):
            a = doc["annual"]
            prev = {}
            for i, (end, src) in enumerate(zip(a["end"], a["src"])):
                if src != "finmind" or not end.endswith("-12-31"):
                    continue
                y = int(end[:4])
                day = f"{y + 1}-03-31"

                def field(key, i=i, a=a):
                    values = a["values"].get(key)
                    value = values[i] if values else None
                    return float(value) if value is not None else np.nan

                assets = field("totalAssets")
                if assets > 0:
                    prev[y] = assets
                    yield s, day, "GP", field("grossProfit") / assets
                    yield s, day, "AG", 1 - assets / prev.get(y - 1, np.nan)
                yield s, day, "book", field("equity")
        history = []
        values = eps["data"].get(s.split(".")[0], [])
        for i, period in enumerate(eps["seasons"]):
            if i < 4 or i >= len(values):
                continue
            year, q = map(int, period.split("Q"))
            day = f"{year + (q == 4)}-" + ("05-15", "08-14", "11-14", "03-31")[q - 1]
            now, old = values[i], values[i - 4]
            delta = np.nan
            if now and old and now[1] is not None and old[1] is not None:
                delta = (now[1] - old[1]) / scale(day, splits)
            yield s, day, "SUE", surprises(history, delta, 6)


def usa(report, financials, names):
    mapping = defaultdict(list)
    for s, cik, *_ in read(report / "fundamentals/us-sec.json")["rows"]:
        if s in names:
            mapping[cik].append(s)
    data = pd.read_csv(
        HERE / "d5b_filings.csv.gz",
        dtype={"shares_date": str, "filed": str, "end": str},
    )
    for cik, sub in data.sort_values(["filed", "end"]).groupby("cik"):
        if len(mapping[cik]) != 1:
            continue
        s = mapping[cik][0]
        path = financials / (s + ".json")
        doc = read(path) if path.exists() else {}
        splits = doc.get("split", {}).get("events", [])
        last = ""
        history = []
        for r in sub.itertuples():
            if r.end <= last:
                continue
            last = r.end
            day = date.fromisoformat(r.filed).isoformat()
            if r.shares > 0 and doc and doc.get("currency") == "USD":
                yield (
                    s,
                    day,
                    "shares",
                    r.shares
                    * scale(date.fromisoformat(r.shares_date).isoformat(), splits),
                )
            yield s, day, "book", r.book
            if r.form == "10-K":
                yield s, day, "GP", r.gp / r.assets if r.assets > 0 else np.nan
                yield (
                    s,
                    day,
                    "AG",
                    1 - r.assets / r.prior_assets
                    if min(r.prior_assets, r.assets) > 0 and r.assets > 0
                    else np.nan,
                )
            else:
                delta = (r.eps - r.prior_eps) / scale(day, splits)
                yield s, day, "SUE", surprises(history, delta, 6)


def panel_events(events, c):
    by = defaultdict(list)
    days = c.index.to_numpy(dtype=str)
    arrays = {}
    loc = {k: i for i, k in enumerate(c.columns)}
    for s, day, key, val in events:
        by[key, loc[s]].append((day, val))
    for (key, j), seq in by.items():
        if key not in arrays:
            arrays[key] = np.full(c.shape, np.nan)
        assert seq == sorted(seq, key=lambda p: p[0])
        starts = days.searchsorted([d for d, _ in seq], side="right")
        for (d, value), i, k in zip(seq, starts, [*starts[1:], len(days)]):
            if key in ("SUE", "REV"):
                end = i + (63 if key == "SUE" else 25)
            else:
                expiry = date.fromisoformat(d) + timedelta(
                    days=180 if key == "shares" else 400
                )
                end = days.searchsorted(expiry.isoformat(), side="right")
            arrays[key][i : min(k, end), j] = value
    return {
        k: pd.DataFrame(v, index=c.index, columns=c.columns) for k, v in arrays.items()
    }


def residual_momentum(r, x):
    # Sufficient statistics from prior rows only. Require complete design
    # rows, allowing missing individual returns only via stock-specific OLS.
    valid = np.isfinite(r)
    y = np.nan_to_num(r)
    errors = np.full_like(y, np.nan)
    for i in range(252, len(y)):
        if not np.isfinite(x[i - 252 : i + 1]).all():
            continue
        xx = x[i - 252 : i]
        mask = valid[i - 252 : i]
        eligible = (mask.sum(0) >= 200) & valid[i]
        if not eligible.any():
            continue
        cross = (xx[:, :, None] * xx[:, None, :]).reshape(252, 16).T @ mask[:, eligible]
        gram = cross.T.reshape(-1, 4, 4)
        rhs = xx.T @ y[i - 252 : i, eligible]
        beta = np.linalg.solve(gram, rhs.T[:, :, None])[:, :, 0]
        errors[i, eligible] = r[i, eligible] - beta @ x[i]
    w = pd.DataFrame(errors).shift(21).rolling(231, min_periods=200)
    return (w.mean() / w.std().replace(0, np.nan)).to_numpy()


def features(b, c, v, e, tw):
    raw = c / c.shift() - 1
    jump = raw.abs() > 0.11000001 if tw else (raw > 1) | (raw < -0.5)
    clean = c.notna() & ~jump
    ok = (clean.rolling(253).sum() == 253) & (v > 0)
    cap = c * e.pop("shares")
    book = e.pop("book")
    e["BM"] = book.where(book > 0) / cap
    e["SMALL"] = -cap
    ret = raw.where(clean)

    def spread(factor):
        rank = factor.where((v > 0) & clean).rank(axis=1, pct=True).shift()
        top = rank > 2 / 3
        bottom = rank <= 1 / 3
        return (ret.where(top).mean(axis=1) - ret.where(bottom).mean(axis=1)).where(
            (top.sum(axis=1) >= 10) & (bottom.sum(axis=1) >= 10)
        )

    x = np.column_stack(
        [np.ones(len(b)), b / b.shift() - 1, spread(-cap), spread(e["BM"])]
    )
    e["RES"] = pd.DataFrame(
        residual_momentum(ret.values, x), index=c.index, columns=c.columns
    )
    e["MOM"] = c.shift(21) / c.shift(252) - 1
    rel = c.div(b, axis=0)
    e["RS"] = sum(
        w * (rel / rel.shift(k) - 1)
        for k, w in zip((63, 126, 189, 252), (0.4, 0.2, 0.2, 0.2))
    )
    keep = c.index >= START
    scores = {k: f.where(ok).loc[keep].values for k, f in e.items()}
    out = {}
    buy = (v > 0) & clean
    sell = buy.copy()
    if tw:
        buy &= raw < 0.095 - 1e-10
        sell &= raw > -0.095 + 1e-10
    for h in H:
        valid = (
            buy.shift(-1, fill_value=False)
            & sell.shift(-1 - h, fill_value=False)
            & (clean.rolling(h).sum().shift(-1 - h) == h)
        )
        out[h] = (
            (
                100
                * (c.shift(-1 - h) / c.shift(-1)).sub(
                    b.shift(-1 - h) / b.shift(-1), axis=0
                )
            )
            .where(valid)
            .loc[keep]
            .values
        )
    return dict(
        scores=scores,
        out=out,
        dates=c.index[keep].to_numpy(),
        b=b[keep].values,
        up=(b > b.rolling(200).mean())[keep].values,
        c=c[keep].values,
        buy=buy[keep].values,
        sell=sell[keep].values,
        clean=clean[keep].values,
    )


def build(archive, report, financials, market):
    b, _, _, c, v = bars(archive, market, report)
    tw = market == "TW"
    e = panel_events((taiwan if tw else usa)(report, financials, set(c.columns)), c)
    data = features(b, c, v, e, tw)
    print(
        market,
        {k: int(np.isfinite(x).sum()) for k, x in data["scores"].items()},
        flush=True,
    )
    return data

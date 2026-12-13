"""Equal-date cross-sectional estimators and a self-financing turnover test."""

import numpy as np
import pandas as pd
from scipy.stats import norm, rankdata
from composite_score import nw, ci
from d5b_panel import H

ORDER = ["RS", "MOM", "RES", "GP", "AG", "BM", "SMALL", "SUE", "REV"]


def holm(p):
    order = np.argsort(p)
    adjusted = np.empty(len(p))
    adjusted[order] = np.minimum(
        1, np.maximum.accumulate(np.asarray(p)[order] * np.arange(len(p), 0, -1))
    )
    return adjusted


def standardized(x):
    ranks = rankdata(x, axis=0)
    return (ranks - ranks.mean(axis=0)) / ranks.std(axis=0)


def regression(x, rs, y):
    z, b, t = standardized(np.column_stack((x, rs, y))).T
    ic = z @ t / len(t)
    # Frisch-Waugh-Lovell on ranks for partial IC, raw returns for FMB.
    z = z - b * (z @ b / len(b))
    t = t - b * (t @ b / len(b))
    return ic, z @ t / np.sqrt((z @ z) * (t @ t)), z @ (y - y.mean()) / (z @ z)


def split(x, ids, n):
    return np.array_split(ids[np.argsort(x[ids], kind="stable")], n)


def mean(a):
    valid = a[np.isfinite(a)]
    return valid.mean() if valid.size else np.nan


def backtest(data, key, tw, control=False, neutral=False):
    """Roll every 20 sessions. Keep blocked inventory, no proceeds from future sales."""
    scores = data["scores"]
    buyfee, sellfee = (0.001425, 0.004425) if tw else (0.0005, 0.0005)
    cash = 1.0
    invested = np.zeros(data["c"].shape[1])
    last = np.full_like(invested, np.nan)
    turnover = []
    fees = 0.0
    blocks = 0
    for i in range(1, len(data["dates"])):
        price = data["c"][i]
        valid = np.isfinite(price)
        held = invested > 0
        # Quarantine unverified price breaks. Mark to last on temporarily missing days.
        broken = held & valid & ~data["clean"][i]
        blocks += int(broken.sum())
        if not neutral:
            invested[broken] = 0
        mark = held & valid & ~broken
        invested[mark] *= price[mark] / last[mark]
        last[valid] = price[valid]
        if (i - 1) % 20 and i != len(data["dates"]) - 1:
            continue
        wealth = cash + invested.sum()
        target = np.zeros_like(invested)
        if i < len(data["dates"]) - 1:
            x = scores[key][i - 1]
            rs = scores["RS"][i - 1]
            ids = np.flatnonzero(np.isfinite(x) & np.isfinite(rs))
            if len(ids) >= 50:
                top = split(rs if control else x, ids, 10)[-1]
                target[top] = wealth / len(top)
        sale = np.where(data["sell"][i], np.maximum(invested - target, 0), 0)
        invested -= sale
        cash += sale.sum() * (1 - sellfee)
        buy = np.where(data["buy"][i], np.maximum(target - invested, 0), 0)
        if buy.sum() > 0:
            buy *= min(1, max(0, cash) / (buy.sum() * (1 + buyfee)))
        invested += buy
        cash -= buy.sum() * (1 + buyfee)
        fees += sale.sum() * sellfee + buy.sum() * buyfee
        turnover.append((buy.sum() + sale.sum()) / (2 * wealth))
    final = cash + invested.sum()
    return [
        (final - data["b"][-1] / data["b"][1]) * 100,
        np.mean(turnover[1:-1]) * 100,
        fees * 100,
        invested.sum() * 100,
        blocks,
    ]


def evaluate(data, market):
    scores = data["scores"]
    keys = [k for k in ORDER if k in scores]
    tw = market == "TW"
    cost = 0.585 if tw else 0.10
    records = []
    deciles = []
    performance = []
    for key in keys:
        print(market, key, flush=True)
        actual = backtest(data, key, tw)
        base = backtest(data, key, tw, True)
        performance.append([market, key, *actual, base[0], actual[0] - base[0]])
        for i, date in enumerate(data["dates"]):
            x = scores[key][i]
            rs = scores["RS"][i]
            ids = np.flatnonzero(np.isfinite(x) & np.isfinite(rs))
            if len(ids) < 50:
                continue
            bins = split(x, ids, 10)
            benchmark = split(rs, ids, 10)[-1]
            for h in H:
                y = data["out"][h][i]
                sample = ids[np.isfinite(y[ids])]
                if sample.size < 50:
                    continue
                if key == "RS":
                    a, b = standardized(np.column_stack((rs[sample], y[sample]))).T
                    ic, partial, slope = a @ b / len(a), np.nan, np.nan
                else:
                    ic, partial, slope = regression(x[sample], rs[sample], y[sample])
                top = mean(y[bins[-1]])
                delta = top - mean(y[benchmark])
                records.append(
                    (
                        key,
                        h,
                        date,
                        data["up"][i],
                        len(sample),
                        ic,
                        partial,
                        slope,
                        top,
                        delta,
                        top - mean(y[bins[0]]),
                    )
                )
                if h == 20:
                    for j, idx in enumerate(bins):
                        vals = y[idx]
                        vals = vals[np.isfinite(vals)]
                        if len(vals):
                            deciles.append(
                                [
                                    key,
                                    j + 1,
                                    vals.mean() - cost,
                                    np.median(vals) - cost,
                                    (vals > cost).mean() * 100,
                                ]
                            )
    d = pd.DataFrame(
        records, columns="key h date up n ic partial slope gross delta spread".split()
    )
    summary = []
    states = []
    for (key, h), g in d.groupby(["key", "h"], sort=False):
        ic, sd, ir, t = nw(g.ic, h)
        pic, pt, beta, bt = [np.nan] * 4
        if key != "RS":
            pic, _, _, pt = nw(g.partial, h)
            beta, _, _, bt = nw(g.slope, h)
        summary.append(
            [
                market,
                key,
                h,
                len(g),
                g.n.sum(),
                ic,
                sd,
                ir,
                t,
                pic,
                pt,
                beta,
                bt,
                g.gross.mean(),
                g.gross.mean() - cost,
                g.delta.mean(),
                ci(g.delta, h),
                g.spread.mean(),
                ci(g.spread, h),
            ]
        )
        if h == 20:
            for name, group in [
                ("2025", g[g.date < "2026"]),
                ("2026", g[g.date >= "2026"]),
                ("上", g[g.up]),
                ("下", g[~g.up]),
            ]:
                states.append(
                    [
                        market,
                        key,
                        name,
                        len(group),
                        group.ic.mean(),
                        group.partial.mean(),
                        group.gross.mean() - cost,
                        group.delta.mean(),
                        ci(group.delta, h),
                    ]
                )
    bins = (
        pd.DataFrame(deciles, columns=["key", "bin", "avg", "med", "win"])
        .groupby(["key", "bin"])
        .mean()
        .reset_index()
    )
    bins.insert(0, "market", market)
    return summary, states, performance, bins


def joint(data, market):
    scores = data["scores"]
    keys = [k for k in ORDER if k in scores]
    y = data["out"][20]
    slopes = []
    corr = []
    strata = []
    for i, date in enumerate(data["dates"]):
        x = np.column_stack([scores[k][i] for k in keys])
        mask = np.isfinite(x).all(axis=1) & np.isfinite(y[i])
        if mask.sum() >= 50:
            z = standardized(x[mask])
            corr.append(z.T @ z / len(z))
            ret = y[i, mask]
            slopes.append(np.linalg.lstsq(z, ret - ret.mean(), rcond=None)[0])
        cap = -scores["SMALL"][i]
        for key in ("RS", "GP"):
            val = scores[key][i]
            ids = np.flatnonzero(np.isfinite(cap) & np.isfinite(val))
            if len(ids) < 150 or not np.isfinite(y[i, ids]).any():
                continue
            for size, group in zip(("小", "中", "大"), split(cap, ids, 3)):
                q = split(val, group, 5)
                top, low = mean(y[i, q[-1]]), mean(y[i, q[0]])
                strata.append([date, key, size, len(group), top, top - low])
    rows = []
    frame = pd.DataFrame(strata, columns="date key size n top spread".split())
    cost = 0.585 if market == "TW" else 0.10
    for (key, size), g in frame.groupby(["key", "size"], sort=False):
        rows.append(
            [
                market,
                key,
                size,
                len(g),
                g.n.mean(),
                g.top.mean() - cost,
                g.spread.mean(),
                ci(g.spread, 20),
            ]
        )
    for key in ("RS", "GP"):
        p = frame[frame.key == key].pivot(index="date", columns="size", values="top")
        diff = p["小"] - p["大"]
        rows.append(
            [
                market,
                key,
                "小減大（最高組）",
                diff.count(),
                np.nan,
                np.nan,
                diff.mean(),
                ci(diff, 20),
            ]
        )
    if not slopes:
        return rows, [], pd.DataFrame()
    joint_frame = pd.DataFrame(slopes, columns=keys)
    coeff = []
    for k in keys:
        beta, _, _, t = nw(joint_frame[k], 20)
        coeff.append([market, k, len(slopes), beta, t])
    return rows, coeff, pd.DataFrame(np.mean(corr, axis=0), columns=keys, index=keys)


def adjust(df):
    subset = (df.h == 20) & (df.key != "RS")
    df.loc[subset, "p"] = 2 * norm.sf(abs(df.loc[subset, "pt"]))
    df.loc[subset, "holm"] = holm(df.loc[subset, "p"].fillna(1))

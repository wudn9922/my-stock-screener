"""Research only. All returns in percentage points."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from d5_panel import HORIZONS, WEIGHTS, panel, read


def rank_ic(x, y):
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 10:
        return np.nan
    a, b = rankdata(x[ok]), rankdata(y[ok])
    a -= a.mean()
    b -= b.mean()
    den = np.sqrt((a @ a) * (b @ b))
    return (a @ b) / den if den else np.nan


def nw(series, lag):
    x = np.asarray(series.dropna())
    u = x - x.mean()
    variance = u @ u + 2 * sum(
        (1 - k / (lag + 1)) * (u[k:] @ u[:-k]) for k in range(1, lag + 1)
    )
    return (
        x.mean(),
        x.std(ddof=1),
        x.mean() / x.std(ddof=1),
        x.sum() / np.sqrt(variance),
    )


def ci(series, h):
    # Common bootstrap indices for every comparison on the same dates.
    rng = np.random.default_rng(20261213 + h)
    x = np.asarray(series.dropna())
    n = len(x)
    if n < 2:
        return "—"
    length = min(2 * h, max(1, n // 2))
    starts = rng.integers(n, size=(2000, (n + length - 1) // length, 1))
    idx = ((starts + np.arange(length)) % n).reshape(2000, -1)[:, :n]
    lo, hi = np.quantile(x[idx].mean(axis=1), [0.025, 0.975])
    return f"[{lo:.3f}, {hi:.3f}]"


def walk(scores, outcomes):
    y = outcomes[20]
    years = y.index.str[:4].astype(int)
    test = scores["Astra"].loc[years >= 2025].copy()
    fits = []
    for year in (2025, 2026):
        train = np.flatnonzero((years >= year - 3) & (years < year))[:-21]
        train = train[scores["Astra"].iloc[train].count(axis=1).values >= 10]
        ic = {
            key: np.nanmean([rank_ic(frame.values[i], y.values[i]) for i in train])
            for key, frame in scores.items()
        }
        best = max(ic, key=ic.get)
        selected = years == year
        test.loc[y.index[selected]] = scores[best].loc[selected]
        fits.append([year, y.index[train[0]], y.index[train[-1]], *ic.values(), best])
    return test, fits


def groups(x):
    valid = np.flatnonzero(np.isfinite(x))
    order = valid[np.argsort(x[valid], kind="stable")]
    return np.array_split(order, 10)


def ledgers(report, market, names):
    result = {}
    for kind in ["ambush-v2", "daily-scan-v1"]:
        dates = {}
        for file in sorted((report / "signal-ledger").glob(f"{market}-*-{kind}.json")):
            d = read(file)
            assert d["market"] == market and d["signalType"] == kind
            dates[d["triggerDate"]] = np.flatnonzero(
                names.isin([r[0] for r in d["rows"]])
            )
        result[kind] = dates
    return result


def table(f, header, rows, final=False):
    print(
        "\n|" + header + "|", "|" + "---|" * (header.count("|") + 1), sep="\n", file=f
    )
    for row in rows:
        print(
            "|"
            + "|".join(f"{v:.4f}" if isinstance(v, float) else str(v) for v in row)
            + "|",
            file=f,
        )
    if not final:
        print(file=f)


def analyze(root, report, market, dest):
    rng = np.random.default_rng(20261213 + int(market == "US"))
    scores, outcomes, up = panel(root, report, market)
    test, fits = walk(scores, outcomes)
    scores["滾動"] = test
    dates = test.index
    cost = 0.585 if market == "TW" else 0.1
    lists = ledgers(report, market, test.columns)
    data = {h: [] for h in HORIZONS}
    dec = {h: [[] for _ in range(10)] for h in HORIZONS}
    random = {h: [] for h in HORIZONS}
    for date in dates:
        x = {k: s.loc[date].values for k, s in scores.items()}
        baskets = {k: groups(a) for k, a in x.items()}
        eligible = np.flatnonzero(np.isfinite(x["Astra"]))
        size = len(baskets["Astra"][-1])
        draws = np.stack(
            [rng.choice(eligible, size, replace=False) for _ in range(1000)]
        )
        for h, y in outcomes.items():
            ret = y.loc[date].values
            if not np.isfinite(ret[eligible]).any():
                continue
            row = {"date": date, "up": up[date], "n": np.isfinite(ret[eligible]).sum()}
            for key, parts in baskets.items():
                row[key] = np.nanmean(ret[parts[-1]])
                row[key + "IC"] = rank_ic(x[key], ret)
            for i, idx in enumerate(baskets["Astra"]):
                values = ret[idx]
                values = values[np.isfinite(values)]
                dec[h][i].append(values)
                row[i] = values.mean()
            paths = np.nanmean(ret[draws], axis=1)
            random[h].append(paths)
            row["隨機"] = paths.mean()
            for name, ledger in lists.items():
                arr = ret[ledger.get(date, [])]
                row[name] = np.nanmean(arr) if np.isfinite(arr).any() else np.nan
                row[name + "筆"] = np.isfinite(arr).sum()
            data[h].append(row)
    for h, y in outcomes.items():
        matched = scores["Astra"].loc[dates].notna() & y.loc[dates].notna()
        print(market, h, "unique", matched.any().sum(), "trades", matched.sum().sum())
    with (dest / f"d5-{market}.md").open("w") as f:
        print(
            f"# {market} 樣本外結果\n\n報酬、勝率及區間以 % 表示。差值單位為百分點。\n\n## 訓練期 20 日平均 IC",
            file=f,
        )
        table(f, "測試年|訓練首日|末訊號日|" + "|".join(WEIGHTS) + "|入選", fits)
        chart = []
        for h in HORIZONS:
            d = pd.DataFrame(data[h]).set_index("date")
            print(
                f"## {h} 日，{d.index[0]} 至 {d.index[-1]}，{len(d)} 日，{d.n.sum():,} 筆",
                file=f,
            )
            rows = []
            for label, subset in [
                ("全部", d),
                ("上方", d[d.up]),
                ("下方", d[~d.up]),
                ("2025", d.loc[:"2025-12-31"]),
                ("2026", d.loc["2026":]),
            ]:
                for name in scores:
                    r = subset[name]
                    rows.append(
                        [
                            label,
                            name,
                            len(r),
                            *nw(subset[name + "IC"], h),
                            r.mean(),
                            r.mean() - cost,
                        ]
                    )
            table(f, "區間|組合|日|IC|標準差|IR|NW t|最高組毛|淨", rows)
            rows = []
            for i, parts in enumerate(dec[h]):
                vals = np.concatenate(parts)
                weights = np.concatenate([np.full(len(a), 1 / len(a)) for a in parts])
                order = vals.argsort()
                med = vals[order][
                    np.searchsorted(weights[order].cumsum(), len(parts) / 2)
                ]
                mean = d[i].mean()
                rows.append(
                    [
                        i + 1,
                        len(vals),
                        mean,
                        mean - cost,
                        med,
                        med - cost,
                        np.average(vals > 0, weights=weights) * 100,
                        np.average(vals > cost, weights=weights) * 100,
                    ]
                )
            table(f, "Astra 組|筆|均毛|均淨|中位毛|中位淨|勝率毛|勝率淨", rows)
            diff = d[9] - d[0]
            print(f"D10 − D1 為 {diff.mean():.4f}，95% CI {ci(diff,h)}。", file=f)
            paths = np.mean(random[h], axis=0)
            print(
                "隨機最高組跨日毛均值的 2.5%、50%、97.5% 分位為 "
                + "、".join(f"{v:.4f}" for v in np.quantile(paths, [0.025, 0.5, 0.975]))
                + "。",
                file=f,
            )
            rows = []
            for name in ["RS", "等權", "價格", "滾動", "隨機", *lists]:
                other = d[name].dropna()
                diff = d.loc[other.index, "Astra"] - other
                count = int(d[name + "筆"].sum()) if name in lists else "—"
                rows.append(
                    [
                        name,
                        len(other),
                        count,
                        other.mean(),
                        other.mean() - cost,
                        diff.mean(),
                        ci(diff, h),
                    ]
                    if len(other)
                    else [name, 0, count, *["—"] * 4]
                )
            table(f, "對照|日|名單筆數|毛|淨|Astra − 對照|配對 95% CI", rows)
            rows = []
            for label, sub in [("全部", d), ("上方", d[d.up]), ("下方", d[~d.up])]:
                for name in ["Astra", "滾動", "等權", "價格"]:
                    delta = sub[name] - sub.RS
                    ic = sub[name + "IC"] - sub.RSIC
                    rows.append(
                        [label, name, delta.mean(), ci(delta, h), ic.mean(), ci(ic, h)]
                    )
            table(f, "市況|組合|最高組減 RS|95% CI|IC 減 RS|95% CI", rows, final=h == HORIZONS[-1])
            if h == 20:
                chart = [
                    d[list(range(10))].mean().values - cost,
                    d[["AstraIC", "RSIC"]].cumsum(),
                ]
    return chart


def draw(charts, dest):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 2, figsize=(10, 6), layout="constrained")
    for (market, (bars, series)), (left, right) in zip(charts.items(), axes):
        left.bar(range(1, 11), bars, color=np.where(bars > 0, "#087e78", "#c85634"))
        left.set_xticks(range(1, 11))
        left.set_title(market + "  |  20-session net excess (%) by decile")
        right.plot(pd.to_datetime(series.index), series, color=None)
        right.legend(["Astra", "RS"], frameon=False)
        right.set_title(market + "  |  Cumulative daily rank IC")
        right.xaxis.set_major_locator(plt.matplotlib.dates.MonthLocator(interval=6))
        for ax in (left, right):
            ax.axhline(0, color="#363d49", lw=0.7)
            ax.spines[["top", "right"]].set_visible(False)
            ax.grid(axis="y", alpha=0.2)
    fig.savefig(dest / "d5-results.png", dpi=150)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("generated", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    draw(
        {
            m: analyze(args.archive, args.generated / "docs/report", m, args.dest)
            for m in ["TW", "US"]
        },
        args.dest,
    )

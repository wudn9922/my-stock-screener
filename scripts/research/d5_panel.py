"""Build daily panels from immutable archive and generated worktrees."""

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
HORIZONS = (1, 5, 20)
WEIGHTS = {
    "Astra": [25, 20, 15, 15, 10, 10, 5],
    "等權": [1] * 7,
    "RS": [1, 0, 0, 0, 0, 0, 0],
    "價格": [25, 20, 0, 0, 10, 10, 5],
}


def read(path):
    return json.loads(path.read_text())


def bars(root, market, report):
    directory = root / market.lower()
    bench = "^TWII" if market == "TW" else "^GSPC"
    meta = read(report / "universe.json")
    snapshot = meta["markets"][market]
    excluded = {"6108.TW"}
    for key in ("archiveAdjustmentBlocks", "archiveBlockAge"):
        excluded.update(row["symbol"] for row in snapshot[key]["samples"])
    excluded.update(
        row[0] for row in snapshot["rows"] if row[meta["fields"].index("dataAnomaly")]
    )
    stocks = []
    for path in sorted((root / "index" / market.lower()).glob("*.json")):
        item = read(path)
        if item["kind"] == "stock":
            if item.get("archiveAdjustmentBlocked"):
                excluded.add(item["symbol"])
            stocks.append(item["symbol"])
    names = sorted(set(stocks) - excluded)

    # Same six columns and year order as kline_archive.symbol_rows.
    def rows(symbol):
        for file in sorted((directory / symbol).glob("*.csv")):
            with file.open() as f:
                reader = csv.reader(f)
                header = next(reader)
                assert header == [
                    "Date",
                    "Open",
                    "High",
                    "Low",
                    "Close",
                    "Volume",
                ]
                yield from reader

    index = pd.Series({d: float(c) for d, _, _, _, c, _ in rows(bench)})
    assert index.index.is_monotonic_increasing and index.gt(0).all()
    offsets = {d: i for i, d in enumerate(index.index)}
    raw = np.full((len(names), len(index), 5), np.nan)
    for i, symbol in enumerate(names):
        data = [r for r in rows(symbol) if r[0] in offsets]
        days = [offsets[r[0]] for r in data]
        assert len(set(days)) == len(days)
        if days:
            raw[i, days] = [[val or np.nan for val in r[1:]] for r in data]
    o, hi, lo, c, v = [
        pd.DataFrame(a.T, index=index.index, columns=names)
        for a in raw.transpose(2, 0, 1)
    ]
    valid = (lo > 0) & (lo <= c) & (lo <= o) & (hi >= c) & (hi >= o) & (v >= 0)
    print(
        market,
        index.index[[0, -1]].tolist(),
        len(stocks),
        len(names),
        "stale",
        int(c.iloc[-1].isna().sum()),
        flush=True,
    )
    return index, hi.where(valid), lo.where(valid), c.where(valid), v.where(valid)


def yoy(a, b):
    return a / b - 1 if a is not None and b and b > 0 else np.nan


def tw_events(report):
    mapping = (
        pd.read_csv(HERE / "d5_tw_industry.csv", dtype=str)
        .set_index("code")
        .industry.to_dict()
    )
    sales = read(report / "tw-monthly-revenue.json")["items"]
    fin = read(report / "fundamentals/tw-finmind.json")
    for symbol, item in sales.items():
        for r in item["rows"]:
            if r["reported"]:
                date = pd.Timestamp(r["month"] + "-10") + pd.DateOffset(months=1)
                yield symbol, date, "rev", yoy(r["revenue"], r["priorYearRevenue"])
    for code, items in fin["data"].items():
        for i, period in enumerate(fin["seasons"]):
            if i < 4 or i >= len(items):
                continue
            year, q = map(int, period.split("Q"))
            date = f"{year + (q==4)}-" + ("05-15", "08-14", "11-14", "03-31")[q - 1]
            value = (
                yoy(items[i][1], items[i - 4][1])
                if items[i] and items[i - 4]
                else np.nan
            )
            yield code, date, "eps", value
    for code, industry in mapping.items():
        yield code, "2021-03-10", "industry", industry


def us_events(report):
    mapping = pd.DataFrame(read(report / "fundamentals/us-sec.json")["rows"]).iloc[
        :, :2
    ]
    mapping.columns = ["symbol", "cik"]
    df = pd.read_csv(HERE / "d5_sec.csv.gz", dtype={"sic": str, "filed": str})
    df = df.sort_values(["cik", "filed", "period"])
    df = df[df.period == df.groupby("cik").period.cummax()]
    for r in df.merge(mapping, on="cik").itertuples():
        yield r.symbol, r.filed, "rev", r.rev
        yield r.symbol, r.filed, "eps", r.eps
        yield r.symbol, r.filed, "industry", r.sic


def asof(events, dates, columns):
    # searchsorted(right) enforces strict publication < close date even on holidays.
    days = pd.to_datetime(dates)
    for field in ("rev", "eps", "industry"):
        block = events[events.field == field].copy()
        if field == "industry":
            block["value"] = pd.factorize(block.value, use_na_sentinel=True)[0].astype(
                float
            )
            block.loc[block.value == -1, "value"] = np.nan
        block["start"] = days.searchsorted(
            pd.to_datetime(block.date, format="mixed"), side="right"
        )
        result = np.full((len(days), len(columns)), np.nan)
        groups = block.groupby("symbol", sort=False).indices
        for i, symbol in enumerate(columns):
            key = (
                symbol.split(".")[0]
                if field != "rev" and symbol.endswith((".TW", ".TWO"))
                else symbol
            )
            if key in groups:
                obs = block.iloc[groups[key]]
                starts = obs.start.to_numpy()
                assert (np.diff(starts) >= 0).all()
                for start, stop, val in zip(
                    starts, [*starts[1:], len(days)], obs.value
                ):
                    result[start:stop, i] = val
        yield pd.DataFrame(result, index=dates, columns=columns)


def pct(frame):
    return (frame.rank(axis=1) - 0.5).div(frame.count(axis=1), axis=0) * 100


def features(b, hi, lo, c, v, events, tw):
    ratio = c / c.shift()
    jump = (ratio - 1).abs() > 0.11000001 if tw else (ratio > 2) | (ratio < 0.5)
    clean = c.notna() & ~jump
    ok = (clean.rolling(253).sum() == 253) & (v > 0)
    rel = c.div(b, axis=0)
    rs = pct(
        sum(
            w * (rel / rel.shift(k) - 1)
            for k, w in zip((63, 126, 189, 252), (0.4, 0.2, 0.2, 0.2))
        ).where(ok)
    )
    m, n, p = [c.rolling(k).mean() for k in (20, 50, 200)]
    trend = ((c > m).astype(int) + (m > n) + (n > p)) * 50 / 3 + pct(
        (m / m.shift(5) - 1).where(ok)
    ) / 2
    volume = pct((v / v.rolling(20).mean()).where(ok))
    tr = np.fmax(hi, c.shift()) - np.fmin(lo, c.shift())
    # Restart Wilder smoothing after each interrupted price history.
    seed = tr.rolling(14).mean().to_numpy()
    atr_values = np.full(c.shape, np.nan)
    lengths = np.zeros(c.shape[1], dtype=int)
    for i, valid in enumerate(clean.to_numpy()):
        lengths = (lengths + 1) * valid
        atr_values[i] = np.where(
            lengths == 15,
            seed[i],
            np.where(
                lengths > 15, (13 * atr_values[i - 1] + tr.values[i]) / 14, np.nan
            ),
        )
    atr = pd.DataFrame(atr_values, index=c.index, columns=c.columns)
    risk = (
        pct((-atr / c).where(ok)) + pct((c / hi.rolling(252).max() - 1).where(ok))
    ) / 2
    rev, eps, industry = asof(events, c.index, c.columns)
    group = rs.copy()
    for i in range(len(rs)):
        sector = rs.iloc[i].groupby(industry.iloc[i])
        group.iloc[i] = sector.transform("mean").where(sector.transform("count") >= 5)
    extra = [pct(x.where(ok)) for x in (rev, eps, group)]
    for year in (2025, 2026):
        where = ok.index.str.startswith(str(year))
        print(year, "prior 3y and OOS rev eps industry coverage")
        for rows in ((ok.index >= str(year - 3)) & (ok.index < str(year)), where):
            if not ok.loc[rows].any(axis=None):
                continue
            print(
                [
                    round(x.loc[rows].count().sum() / ok.loc[rows].sum().sum() * 100, 2)
                    for x in extra
                ]
            )
    sales, earnings, groups = [x.fillna(50) for x in extra]
    parts = [rs, trend, sales, earnings, volume, risk, groups]
    scores = {
        name: sum(w * x for w, x in zip(ws, parts) if w) / sum(ws)
        for name, ws in WEIGHTS.items()
    }
    outcomes = {}
    entry = (v.shift(-1) > 0) & clean.shift(-1, fill_value=False)
    if tw:
        entry &= ratio.shift(-1) < 1.095 - 1e-10
    for h in HORIZONS:
        end = -1 - h
        valid = entry & (v.shift(end) > 0) & (clean.rolling(h).sum().shift(end) == h)
        if tw:
            valid &= ratio.shift(end) > 0.905 + 1e-10
        outcomes[h] = (c.shift(end) / c.shift(-1)).sub(
            b.shift(end) / b.shift(-1), axis=0
        ).where(valid) * 100
    return scores, outcomes


def panel(root, report, market):
    inputs = bars(root, market, report)
    events = pd.DataFrame(
        tw_events(report) if market == "TW" else us_events(report),
        columns=["symbol", "date", "field", "value"],
    )
    scores, outcomes = features(*inputs, events, market == "TW")
    b = inputs[0]
    return scores, outcomes, b > b.rolling(200).mean()

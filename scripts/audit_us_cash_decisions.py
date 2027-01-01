"""Offline only: python -m scripts.audit_us_cash_decisions PRIVATE_DIR > /tmp/ma.csv

Supply one original Yahoo v8 daily chart response per pilot ticker, named by
symbol. Include KO from 2016-01, others from 2025-01. No action data or prices
are exported. The generated baseline at 0013157f7 had no US SEC receipts.
"""

import csv
from datetime import datetime
import json
from pathlib import Path
import sys

import pandas as pd

from breakout_alert import yahoo_cash as cash
from breakout_alert.breakout_engine import (
    determine_breakout_direction,
    determine_initial_side,
    determine_price_side,
    get_persisted_side,
)
from scripts.analytical_cash_series import metric_frame, signal_frame
from scripts.collect_us_cash import pilot


def read(path, symbol):
    payload = json.loads(path.read_bytes())
    (data,) = payload["chart"]["result"]
    if data["meta"]["symbol"] != symbol:
        raise ValueError("wrong symbol")
    bars = pd.DataFrame(
        data["indicators"]["quote"][0],
        index=pd.to_datetime([datetime.fromtimestamp(t, cash.NY).date() for t in data["timestamp"]]),
    ).rename(columns=str.title)
    bars.attrs[cash.ATTR] = cash.from_chart(payload, symbol)
    return bars.dropna(subset=["Close"]).sort_index()


def check_ko(raw):
    """Fixed Futu acceptance test. The inputs must remain outside git and report output."""
    if pd.Timestamp("2026-12-31") not in raw.index:
        raise AssertionError("missing fixed KO cutoff session")
    adjusted, info = metric_frame(raw.loc[:"2026-12-31"], "KO", "US")
    if info["status"] == "除息未確認":
        raise AssertionError("incomplete KO cash fixture")
    monthly = adjusted.groupby(adjusted.index.to_period("M")).agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    )
    closes = monthly.Close.loc[:"2021-01"]
    actual = [*monthly.loc["2021-01"], *(closes.rolling(n).mean().iloc[-1] for n in (18, 29, 37, 56))]
    expected = (45.548, 45.851, 40.378, 40.412, 41.694, 40.422, 39.060, 36.820)
    if not all(abs(x - y) <= 0.001 for x, y in zip(actual, expected, strict=True)):
        raise AssertionError(f"KO January 2021 mismatch: {actual}")
    return actual


def down(close, period, active):
    """One regular close observation per session. No intraday path or notification filters."""
    averages = close.rolling(period).mean().shift()
    prior = None
    previous_tag = ()
    hits = set()
    for i in range(period, len(close)):
        day = close.index[i].date()
        start = close.index[i - period].date()
        tag = tuple(ex for ex in active if start < ex <= day)
        ma = averages.iloc[i]
        if prior is None:
            prior = determine_initial_side(close.iloc[i], ma)
        elif tag != previous_tag:
            prior = determine_initial_side(close.iloc[i - 1], ma)
        side = determine_price_side(close.iloc[i], ma)
        if determine_breakout_direction(prior, side) == "breakout_down" and i >= len(close) - 120:
            hits.add(day.isoformat())
        prior = get_persisted_side(prior, side)
        previous_tag = tag
    return hits


def audit(directory, output):
    writer = csv.writer(output)
    writer.writerow(
        [
            "代號",
            "均線",
            "狀態",
            "改前筆數",
            "改後筆數",
            "取消日期",
            "新增日期",
            "改前全部日期",
            "改後全部日期",
        ]
    )
    for issuer in pilot().values():
        symbol = issuer["symbol"]
        raw = read(directory / symbol, symbol)
        if symbol == "KO":
            check_ko(raw)
        # Dec 31 was still in progress at capture.
        raw = raw.loc["2025-01-01":"2026-12-30"]
        if len(raw) < 321 or raw.index[-1] != pd.Timestamp("2026-12-30"):
            raise ValueError(f"insufficient history for {symbol}")
        pending = set()
        stream, _ = signal_frame(raw, symbol, "us", pending=pending)
        active, _ = cash.select(raw.attrs[cash.ATTR], raw.index[0].date(), raw.index[-1].date())
        for period in (20, 60, 200):
            old, new = down(raw.Close, period, ()), down(stream.Close, period, active)
            writer.writerow(
                [
                    symbol,
                    period,
                    "除息未確認" if pending else "已核實",
                    len(old),
                    len(new),
                    *[" ".join(sorted(days)) for days in (old - new, new - old, old, new)],
                ]
            )


if __name__ == "__main__":
    audit(Path(sys.argv[1]), sys.stdout)

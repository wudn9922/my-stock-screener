"""Post-hoc, uniform RS blends and stress test for unpriced discontinuities."""

import numpy as np
from scipy.stats import rankdata
import pandas as pd

from composite_score import ci
from d5b_stats import ORDER, split, mean, backtest


def sensitivity(data, market):
    tw = market == "TW"
    cost = 0.585 if tw else 0.1
    scores = data["scores"]
    rs = scores["RS"]
    rows = []
    for key in ORDER:
        if key not in scores or key == "RS":
            continue
        x = scores[key]
        blended = np.full_like(x, np.nan)
        record = []
        for i, y in enumerate(data["out"][20]):
            ids = np.flatnonzero(np.isfinite(x[i]) & np.isfinite(rs[i]))
            if len(ids) < 50:
                continue
            blended[i, ids] = (rankdata(x[i, ids]) + rankdata(rs[i, ids])) / 2
            if np.isfinite(y[ids]).sum() < 50:
                continue
            top = split(blended[i], ids, 10)[-1]
            base = split(rs[i], ids, 10)[-1]
            record.append((mean(y[top]) - cost, mean(y[top]) - mean(y[base])))
        returns = pd.DataFrame(record, columns=["net", "diff"])
        paired = {**data, "scores": {"RS": rs, "blend": blended}}
        roll = backtest(paired, "blend", tw)[0]
        control = backtest(paired, "blend", tw, True)[0]
        neutral = backtest(paired, "blend", tw, neutral=True)[0]
        comparable = backtest(paired, "blend", tw, True, neutral=True)[0]
        standalone = backtest(data, key, tw, neutral=True)[0]
        rows.append(
            [
                market,
                key,
                len(returns),
                returns.net.mean(),
                returns["diff"].mean(),
                ci(returns["diff"], 20),
                roll,
                roll - control,
                neutral,
                neutral - comparable,
                standalone,
                comparable,
            ]
        )
    return rows


def write_sensitivity(rows, dest):
    frame = pd.DataFrame(
        rows,
        columns="market key days blend_net20 blend_diffRS20 diffCI blend_roll blend_roll_diffRS blend_neutral blend_neutral_diffRS factor_neutral rs_neutral".split(),
    )
    frame.to_csv(dest / "d5b-sensitivity.csv", index=False, float_format="%.6f")

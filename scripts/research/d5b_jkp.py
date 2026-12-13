"""Optional JKP published portfolio comparison, independent of the stock panel.
Data CC BY-NC 4.0, Jensen, Kelly and Pedersen, https://jkpfactors.com/data
"""

import argparse
import subprocess
from pathlib import Path

import pandas as pd
from composite_score import nw
from d5b_study import table

LONG = {
    "market_equity": 1,
    "gp_at": 3,
    "at_gr1": 1,
    "be_me": 3,
    "ret_12_1": 3,
    "resff3_12_1": 3,
}


def load(directory, country, kind, weight):
    suffix = "vw" if weight == "vw" else ""
    file = directory / f"{country}{kind}{suffix}.zip"
    if not file.exists():
        prefix = "portfolios/" if kind == "all_factors" else ""
        name = "_".join(f"%5B{x}%5D" for x in (country, kind, "monthly", weight))
        url = "https://data.jkpfactors.com/public/" + prefix + name + ".zip"
        subprocess.run(["curl", "-fsSL", "--retry", "2", url, "-o", file], check=True)
    df = pd.read_csv(file)
    keep = (
        (df.location == country)
        & (df.weighting == weight)
        & (df.freq == "monthly")
        & df.date.between("2006", "2026")
    )
    return df.loc[keep].set_index("date")


def stat(x):
    avg, _, _, t = nw(x * 100, 6)
    return f"{avg:.3f} ({t:.2f})"


def report(directory, dest):
    directory.mkdir(parents=True, exist_ok=True)
    with dest.open("w") as f:
        print(
            "# JKP 月頻對照，2006–2025\n\n來源為 Jensen、Kelly、Pedersen 的 [Global Factor Data](https://jkpfactors.com/data)，[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)。由原始投組另算每月平均百分點差，括號為 NW t，lag 6。三分組、美元報酬、未扣交易成本。分組斷點使用非微型股，再依斷點放入微型股。vw_cap 以 NYSE 第 80 百分位限制市值，vw 為一般市值加權。市場為同權重口徑當地市場，動能為 ret_12_1。",
            file=f,
        )
        for m in ["twn", "usa"]:
            rows = []
            for w in ["vw_cap", "vw"]:
                p = load(directory, m, "all_factors", w)
                b = load(directory, m, "mkt", w).ret
                momentum = p[(p.name == "ret_12_1") & (p.pf == 3)].ret
                for name, direction in LONG.items():
                    group = p[p.name == name].pivot(columns="pf", values="ret")
                    long = group[direction]
                    delta = long - b
                    assert delta.count() == 240 and len(delta) == 240
                    rows.append(
                        [
                            w,
                            name,
                            stat(long - group[4 - direction]),
                            stat(delta),
                            stat(delta.loc[:"2015-12-31"]),
                            stat(delta.loc["2016":]),
                            stat(long - momentum) if name != "ret_12_1" else "—",
                        ]
                    )
            table(f, m, "權重|代碼|多減空|多減市場|前十年|後十年|多減動能", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    report(args.directory, args.dest)

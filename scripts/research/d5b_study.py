"""Run from the PR checkout. Supply the three pinned source trees and an output directory."""

import argparse
from pathlib import Path
import pandas as pd

from d5b_panel import build
from d5b_sensitivity import sensitivity, write_sensitivity
from d5b_stats import evaluate, joint, adjust


def fmt(value):
    if pd.isna(value):
        return "—"
    if isinstance(value, float):
        return f"{value:.5f}"
    return str(value)


def table(f, title, header, rows):
    print(f"\n## {title}\n\n|{header}|", file=f)
    print("|" + "---|" * (header.count("|") + 1), file=f)
    for row in rows:
        assert len(row) == header.count("|") + 1
        print("|" + "|".join(map(fmt, row)) + "|", file=f)


def output(results, dest):
    dest.mkdir(exist_ok=True, parents=True)
    summary, states, performance, bins, strata, coeff, corr = zip(*results)
    df = pd.DataFrame(
        [r for rows in summary for r in rows],
        columns="market key h days n ic sd ir t partial pt slope bt gross net delta diffCI spread spreadCI".split(),
    )
    adjust(df)
    df.to_csv(dest / "d5b-horizons.csv", index=False, float_format="%.9g")
    all_bins = pd.concat(bins)
    with (dest / "d5b-tables.md").open("w") as f:
        print(
            "# D5-B ｜ 台美分市場附表\n\n[研究設計及限制](academic-factors.md) · [全期間 CSV](d5b-horizons.csv)\n\n報酬、勝率與換手用 %，差值及迴歸斜率用百分點。— 代表不適用或無法估計。",
            file=f,
        )
        for m, matrix in zip(["TW", "US"], corr):
            select = df[df.market == m]
            main = select[select.h == 20]
            table(
                f,
                m + " 20 日主檢定",
                "項目|日|股票日|IC|NW t|partial IC|NW t|p|Holm p|FMB|NW t",
                main[
                    [
                        "key",
                        "days",
                        "n",
                        "ic",
                        "t",
                        "partial",
                        "pt",
                        "p",
                        "holm",
                        "slope",
                        "bt",
                    ]
                ].values,
            )
            table(
                f,
                m + " 持有期比較",
                "項目|日數 h|日|股票日|IC|標準差|IR|NW t|控制 RS 後 IC|NW t|D10 毛|淨|減 RS|95% CI|D10−D1|95% CI",
                select[
                    [
                        "key",
                        "h",
                        "days",
                        "n",
                        "ic",
                        "sd",
                        "ir",
                        "t",
                        "partial",
                        "pt",
                        "gross",
                        "net",
                        "delta",
                        "diffCI",
                        "spread",
                        "spreadCI",
                    ]
                ].values,
            )
            table(
                f,
                m + " 20 日分解",
                "市場|項目|年或 MA200|日|IC|控制 RS 後 IC|D10 淨|減 RS|95% CI",
                [r for rows in states for r in rows if r[0] == m],
            )
            table(
                f,
                m + " 20 日組內淨超額，先逐日計算再取平均",
                "市場|項目|十分位|均值|每日中位數平均|勝率",
                all_bins[all_bins.market == m].values,
            )
            table(
                f,
                m + " 市值分層與第二次分組（20 日）",
                "市場|項目|規模|日|日均檔數|最高五分位淨|高減低或小減大|95% CI",
                [r for rows in strata for r in rows if r[0] == m],
            )
            table(
                f,
                m + " 每 20 日換倉，累積結果",
                "市場|項目|淨減指數|期中平均單邊換手|費用占初始資金|期末未售占初始資金|斷點歸零次數|同母體 RS 淨減指數|淨減 RS",
                [r for rows in performance for r in rows if r[0] == m],
            )
            table(
                f,
                m + " 全因子 Fama–MacBeth（20 日）",
                "市場|項目|日|斜率|NW t",
                [r for rows in coeff for r in rows if r[0] == m],
            )
            if not matrix.empty:
                table(
                    f,
                    m + " 同一完整樣本每日秩相關平均",
                    "因子|" + "|".join(matrix.columns),
                    matrix.reset_index().values,
                )


def run(archive, generated, base, dest):
    results = []
    extra = []
    for market in ("TW", "US"):
        data = build(
            archive, generated / "docs/report", base / "docs/report/financials", market
        )
        results.append((*evaluate(data, market), *joint(data, market)))
        extra.extend(sensitivity(data, market))
        del data
    output(results, dest)
    write_sensitivity(extra, dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("archive", "generated", "base", "dest"):
        parser.add_argument(arg, type=Path)
    run(**vars(parser.parse_args()))

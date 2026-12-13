"""Plot predeclared paired 20-day comparisons and exploratory blends."""

from ast import literal_eval
from pathlib import Path
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def plot(root):
    factors = pd.read_csv(root / "d5b-horizons.csv")
    blends = pd.read_csv(root / "d5b-sensitivity.csv")
    factors = factors[(factors.h == 20) & (factors.key != "RS")]
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.2), sharex=True)
    for m, ax in zip(("TW", "US"), axes):
        ax.axvline(0, color="#36475c", ls="--", lw=1)
        for frame, field, color, label, offset in [
            (factors, "delta", "#22659a", "Factor", 0.13),
            (blends, "blend_diffRS20", "#b44520", "50% factor + 50% RS", -0.13),
        ]:
            block = frame[frame.market == m].set_index("key")
            if field == "delta":
                names = block.index
            block = block.loc[names]
            center = block[field].values
            bounds = np.array(block.diffCI.map(literal_eval).tolist())
            ax.errorbar(
                center,
                np.arange(len(block)) + offset,
                xerr=np.abs(bounds.T - center),
                fmt="o",
                ms=4,
                linewidth=1.4,
                capsize=2,
                color=color,
                label=label,
            )
        ax.set_yticks(range(len(names)), names)
        ax.set_ylim(7.6, -0.6)
        ax.set_xlabel("20-session difference (percentage points)")
        ax.set_title("Taiwan" if m == "TW" else "United States")
        ax.grid(axis="x", alpha=0.17)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
    fig.suptitle("Top decile vs matched RS  |  Paired 95% intervals", fontsize=15)
    fig.legend(
        *axes[0].get_legend_handles_labels(), loc="lower center", ncol=2, frameon=False
    )
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(root / "d5b-comparison.png", dpi=140)


if __name__ == "__main__":
    plot(Path(sys.argv[1]))

"""Figures for the Kaiju methodology paper (main.tex). Every figure is drawn from saved data in this repository or
from a stated formula; none is illustrative. Run from the repository root:

    python docs/paper/figures.py

Pure ASCII by project convention (labels use plain hyphens; the minus sign is set by matplotlib).
"""

import glob
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "figures")
ROOT = os.path.dirname(os.path.dirname(HERE))
os.makedirs(OUT, exist_ok=True)

BLUE, ORANGE, INK, MUTED, GRID = "#257de0", "#f47230", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({
    "font.family": "serif", "font.size": 9.5, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "figure.dpi": 200, "savefig.bbox": "tight",
})


def fig_fdr_requirement():
    """How many series must sit at the empirical p floor before weighted BH can clear anything.

    The k-th ordered p must satisfy p <= q k / m. With every p at least the floor f, the first survivor needs
    k >= m f / q. Plotted for f = 1/1000 (BASELINE = 1000 baseline points), q = 0.10, with the five episodes'
    test counts and the live store's from the saved runs.
    """
    f, q = 1.0 / 1000.0, 0.10
    ms = [10 ** (x / 20.0) for x in range(40, 90)]
    ks = [m * f / q for m in ms]
    fig, ax = plt.subplots(figsize=(6.2, 3.3))
    ax.plot(ms, ks, color=BLUE, lw=2)
    eps = []
    for path in sorted(glob.glob(os.path.join(ROOT, "docs/research/five-episodes-2026-12/results/2*.json"))):
        r = json.load(open(path))
        eps.append((r["episode"], r["scan"]["tested"], r["scan"]["fdr_significant"]))
    # The published results (section 8), for a copy without the development records: the same five, as recorded.
    eps = eps or [("2001-06", 342, False), ("2008-09", 599, True), ("2011-08", 765, False), ("2020-03", 2353, False),
                  ("2022-06", 3102, False)]
    for name, m, sig in eps:
        ax.plot([m], [m * f / q], "o", ms=7, color=ORANGE if sig else BLUE, mec="white", mew=1.5, zorder=3)
        off = {"2001-06": (-46, 6), "2008-09": (-92, 6), "2011-08": (8, -12), "2020-03": (-46, 6),
               "2022-06": (8, -12)}.get(name, (6, 5))
        ax.annotate(name + (" (cleared)" if sig else ""), (m, m * f / q), textcoords="offset points",
                    xytext=off, fontsize=8, color=INK)
    live = TESTED_LIVE
    ax.plot([live], [live * f / q], "s", ms=7, color=INK, mec="white", mew=1.5, zorder=3)
    ax.annotate("live store, 2026-12-09", (live, live * f / q), textcoords="offset points", xytext=(-110, 4),
                fontsize=8, color=INK)
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("series tested, m")
    ax.set_ylabel("series needed at the p floor")
    ax.set_title("Before the scan can clear anything, about m/100 series must hit their floor at once",
                 fontsize=9.5, loc="left", color=INK)
    fig.savefig(os.path.join(OUT, "fdr_requirement.png"))
    plt.close(fig)


TESTED_LIVE = 16555   # anomaly.scan(as_of=2026-12-09) at 6450cb8, on a copy of the live store, 2026-12-10

if __name__ == "__main__":
    fig_fdr_requirement()
    print("written to", OUT)

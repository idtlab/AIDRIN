"""Plot benchmark_scaling.py results: run time and peak memory against dataset size, one line per mode.

Uses the median of repeated runs, and only single-server results (label "1" or no label).

    python examples/sample_data/pdc/plot_scaling.py ~/pdc/bench_single/results.jsonl -o ~/pdc/bench_single/scaling.png
"""

import argparse
import json
import statistics
from collections import defaultdict

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# Fixed categorical order, validated all-pairs for colour-vision deficiency on the light surface.
PLOTTED = [
    ("parquet", "Parquet file (before)", "#2a78d6", "o"),
    ("pdc_exact", "PDC, exact", "#eb6834", "D"),
    ("pdc_sampled", "PDC, 1M-row sample", "#1baf7a", "^"),
]
TABLE = ["parquet", "pdc_plain", "pdc_exact", "pdc_sampled"]
SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"


def load(path):
    runs = defaultdict(lambda: defaultdict(list))
    for line in open(path):
        rec = json.loads(line)
        if rec.get("exit") == 0 and rec.get("label") in (None, "1"):
            runs[rec["mode"]][rec["rows"]].append(rec)
    return {mode: {rows: {"seconds": statistics.median(r["seconds"] for r in recs),
                          "peak_mb": statistics.median(r["peak_mb"] for r in recs)}
                   for rows, recs in by_rows.items()}
            for mode, by_rows in runs.items()}


def panel(ax, series, key, scale, ylabel, title):
    ax.set_facecolor(SURFACE)
    xmax = max(r for pts in series.values() for r in pts) / 1e6
    for mode, label, color, marker in PLOTTED:
        pts = series.get(mode)
        if not pts:
            continue
        rows = sorted(pts)
        x = [r / 1e6 for r in rows]
        y = [pts[r][key] * scale for r in rows]
        ax.plot(x, y, color=color, linewidth=2, marker=marker, markersize=8,
                markeredgecolor=SURFACE, markeredgewidth=2, label=label, zorder=3)
        ax.annotate(f"{y[-1]:.1f}", (x[-1], y[-1]), xytext=(8, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK2)
    ax.set_title(title, loc="left", fontsize=12, color=INK, pad=10)
    ax.set_xlabel("Rows (millions)", color=MUTED, fontsize=10)
    ax.set_ylabel(ylabel, color=MUTED, fontsize=10)
    ax.set_xlim(0, xmax * 1.12)
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=9, length=0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results")
    parser.add_argument("-o", "--output", default="scaling.png")
    args = parser.parse_args(argv)

    series = load(args.results)
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5), dpi=160, facecolor=SURFACE)
    panel(left, series, "seconds", 1, "Seconds", "Run time")
    panel(right, series, "peak_mb", 1 / 1000, "Peak memory (GB)", "Peak memory")
    handles, labels = left.get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False, fontsize=10, labelcolor=INK2,
               bbox_to_anchor=(0.5, -0.01))
    fig.suptitle("AIDRIN on PDC: cost as the dataset grows (median of runs)", x=0.06, ha="left", fontsize=14, color=INK)
    fig.tight_layout(rect=(0, 0.07, 1, 0.95))
    fig.savefig(args.output, facecolor=SURFACE, bbox_inches="tight")

    # The same numbers as a table, for readers who cannot rely on the colours.
    sizes = sorted({r for pts in series.values() for r in pts})
    print(f"{'rows':>12} " + " ".join(f"{m:>20}" for m in TABLE))
    for r in sizes:
        cells = []
        for mode in TABLE:
            rec = series.get(mode, {}).get(r)
            cells.append(f"{rec['seconds']:6.2f}s {rec['peak_mb'] / 1000:6.2f} GB" if rec else f"{'-':>20}")
        print(f"{r:>12,} " + " ".join(f"{c:>20}" for c in cells))
    print(f"\nChart: {args.output}")


if __name__ == "__main__":
    main()

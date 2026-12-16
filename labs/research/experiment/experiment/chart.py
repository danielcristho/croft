"""Bar chart of the HPA against croft for the README, from the scored runs of one series, as a light and a dark PNG; needs matplotlib."""

import argparse
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from . import compare
from .apps import ROOT

ARMS = {"hpa": "HPA", "croft": "croft"}
PANELS = [
    ("First scale-up", "first_up_s", "{:.0f} s"),
    ("Time with slow responses", "slo_violation_s", "{:.0f} s"),
    ("Failed requests", "failed_fraction", "{:.0%}"),
    ("Pod time used", "replica_seconds", "{:.1f}×"),
]
RELATIVE = {"replica_seconds"}
THEMES = {
    "light": {"ground": "#ffffff", "text": "#1f2328", "hpa": "#afb8c1", "croft": "#d65600"},
    "dark": {"ground": "#0d1117", "text": "#f0f6fc", "hpa": "#656c76", "croft": "#ff6600"},
}
BAR, GAP, DPI = 0.34, 0.06, 200


# means maps each metric to the mean of every arm, where the first scale-up is the one of the arm's own scaler.
def means(prefix: str) -> dict[str, dict[str, float]]:
    runs = [compare.run_metrics(r, ROOT / r["directory"]) for r in compare.burst_records(compare.RUNS, [prefix])]
    table: dict[str, dict[str, float]] = {}
    for arm in ARMS:
        members = [{**run, "first_up_s": run[f"{arm}_first_up_s"]} for run in runs if run["scaler"] == arm]
        for _, metric, _ in PANELS:
            table.setdefault(metric, {})[arm] = statistics.mean(run[metric] for run in members)
    for metric in RELATIVE:
        table[metric] = {arm: value / table[metric]["hpa"] for arm, value in table[metric].items()}
    return table


def draw(table: dict[str, dict[str, float]], theme: dict[str, str], title: str, path: Path) -> None:
    figure, axes = plt.subplots(figsize=(8, 3.8), facecolor=theme["ground"])
    for row, (name, metric, label) in enumerate(PANELS):
        axes.text(-0.62, row, name, va="center", size=12, weight="bold", color=theme["text"])
        for side, (arm, arm_name) in zip((-1, 1), ARMS.items()):
            y, width = row + side * (BAR + GAP) / 2, table[metric][arm] / max(table[metric].values())
            axes.barh(y, width, BAR, color=theme[arm])
            value = f"{label.format(table[metric][arm])} {arm_name}"
            axes.text(width + 0.02, y, value, va="center", size=11, weight="bold" if arm == "croft" else "normal", color=theme["text"])
    axes.set(xlim=(-0.62, 1.25), ylim=(len(PANELS) - 0.5, -0.5))
    axes.axis("off")
    figure.text(0.02, 0.92, title, size=15, weight="bold", color=theme["text"])
    figure.subplots_adjust(left=0.02, right=0.98, top=0.87, bottom=0.02)
    figure.savefig(path, dpi=DPI, facecolor=theme["ground"])
    plt.close(figure)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="main-", help="run id prefix of the series")
    parser.add_argument("--out", type=Path, default=ROOT.parents[2] / "assets", help="directory for the PNG files")
    args = parser.parse_args()
    table = means(args.prefix)
    sooner = table["first_up_s"]["hpa"] / table["first_up_s"]["croft"]
    title = f"On a burst, croft scales up {sooner:.1f}× sooner than the default HPA"
    for name, theme in THEMES.items():
        path = args.out / f"hpa-vs-croft-{name}.png"
        draw(table, theme, title, path)
        print(path)


if __name__ == "__main__":
    main()

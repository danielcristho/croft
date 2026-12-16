"""Bar chart of the HPA against croft for the README, from the scored runs of one series, as a light and a dark SVG."""

import argparse
import statistics
from pathlib import Path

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
    "light": {"text": "#1f2328", "hpa": "#afb8c1", "croft": "#d65600"},
    "dark": {"text": "#f0f6fc", "hpa": "#656c76", "croft": "#ff6600"},
}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"
WIDTH, LEFT, BAR_X, BAR_MAX, BAR, PANEL, TOP = 800, 20, 270, 420, 22, 74, 76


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


def svg(table: dict[str, dict[str, float]], theme: dict[str, str], title: str) -> str:
    def text(x: float, y: float, body: str, size: int = 16, weight: int = 400) -> str:
        return f'<text x="{x:.0f}" y="{y:.0f}" fill="{theme["text"]}" font-size="{size}" font-weight="{weight}">{body}</text>'

    out = [text(LEFT, 38, title, 22, 600)]
    for row, (name, metric, label) in enumerate(PANELS):
        top = TOP + row * PANEL
        out.append(text(LEFT, top + BAR + 7, name, 16, 600))
        for i, (arm, arm_name) in enumerate(ARMS.items()):
            y, width = top + i * (BAR + 4), table[metric][arm] / max(table[metric].values()) * BAR_MAX
            weight = 600 if arm == "croft" else 400
            out.append(f'<path d="M{BAR_X} {y}h{width - 4:.0f}q4 0 4 4v{BAR - 8}q0 4 -4 4H{BAR_X}z" fill="{theme[arm]}"/>')
            value = label.format(table[metric][arm])
            out.append(text(BAR_X + width + 10, y + 17, f"{value} {arm_name}", 15, weight))
    height = TOP + len(PANELS) * PANEL
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" '
        f'role="img" aria-label="{title}" font-family="{FONT}">\n' + "\n".join(out) + "\n</svg>\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="main-", help="run id prefix of the series")
    parser.add_argument("--out", type=Path, default=ROOT.parents[2] / "assets", help="directory for the SVG files")
    args = parser.parse_args()
    table = means(args.prefix)
    sooner = table["first_up_s"]["hpa"] / table["first_up_s"]["croft"]
    title = f"On a burst, croft scales up {sooner:.1f}× sooner than the HPA"
    for name, theme in THEMES.items():
        path = args.out / f"hpa-vs-croft-{name}.svg"
        path.write_text(svg(table, theme, title))
        print(path)


if __name__ == "__main__":
    main()

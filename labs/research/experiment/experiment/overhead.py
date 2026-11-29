"""What the collector costs the containers it observes (#71): one pinned frontend at constant loads, per collector arm.

  python3 -m experiment.overhead summary <prefix>   CPU per answered request and node CPU of the runs, per arm and level

CPU comes from cAdvisor and node-exporter, not from the collector, so the arm without a collector reads the same way.
"""

import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

from . import calibrate_scaler, collectors, kube, prometheus, records, rps, scaler, web
from .apps import App
from .profiles import Profile

# Consts
OUT = records.DATA / "overhead"
RUNS = OUT / "runs.jsonl"
GAP_S = 10
# The collector's own CPU and the time it steals from the node's other tasks: everything but idle, iowait and steal.
BUSY_MODES = "idle|iowait|steal"


# schedule interleaves the arms, 1, 2, 3, 1, 2, 3, so drift over the session lands on every arm alike.
def schedule(arms: list[str], reps: int) -> list[tuple[int, str]]:
    return [(rep, arm) for rep in range(1, reps + 1) for arm in arms]


def run_id(prefix: str, app: str, arm: str, rep: int) -> str:
    return f"{prefix}-{app}-{arm}-{rep}"


# window reads the epoch seconds a level's load covered after the settle time, from its workload.csv.
def window(path: Path) -> tuple[int, int]:
    with path.open(newline="") as f:
        stamps = [int(float(r["timestamp_epoch"])) for r in csv.DictReader(f) if float(r["elapsed_s"]) >= calibrate_scaler.SETTLE_S]
    return stamps[0], stamps[-1] + 1


# container_cores is the app container's mean CPU over the last seconds, from cAdvisor's counter.
def container_cores(app: App, seconds: int) -> str:
    labels = f'namespace="{app.namespace}",pod=~"{prometheus.pod_regex(app.deployment)}",container="{app.container}"'
    return f"sum(increase(container_cpu_usage_seconds_total{{{labels}}}[{seconds}s])) / {seconds}"


# node_cores is the node's busy CPU over the last seconds; node-exporter names its target by address, so join on nodename.
def node_cores(node: str, seconds: int) -> str:
    busy = f'increase(node_cpu_seconds_total{{mode!~"{BUSY_MODES}"}}[{seconds}s])'
    return f'sum({busy} * on (instance) group_left node_uname_info{{nodename="{node}"}}) / {seconds}'


def measure(app: App, node: str, level: int, seconds: int, path: Path, limit: float) -> dict:
    rps.run(app.host, app.endpoints(), Profile("constant", seconds, rps=level), path)
    stats = calibrate_scaler.load_stats(path)
    start_s, end_s = window(path)
    span = end_s - start_s
    cores = prometheus.value(container_cores(app, span), end_s)
    result = {**stats, "window_s": span, "cpu_cores": cores, "node_cores": prometheus.value(node_cores(node, span), end_s),
              "cpu_ms_per_request": round(cores / stats["answered_rps"] * 1000, 2) if cores and stats["answered_rps"] else None}
    result["saturated"] = calibrate_scaler.saturated({**result, "metrics": {"cpu_cores": cores or 0.0}}, limit)
    return result


def run_once(app: App, node: str, arm: str, rep: int, prefix: str, levels: list[int], seconds: int, old_image: str) -> None:
    rid = run_id(prefix, app.name, arm, rep)
    directory = OUT / rid
    directory.mkdir(parents=True, exist_ok=True)
    collectors.switch(node, arm)
    collector = collectors.on_node(node)
    web.deploy(app, 1, node)
    time.sleep(calibrate_scaler.SETTLE_S)
    limit = scaler.limit_cores(app)
    started_ms = records.now_ms()
    results = {}
    for level in levels:
        results[str(level)] = r = measure(app, node, level, seconds, directory / f"{level}rps.csv", limit)
        print(f"  {rid} {level:>3} RPS: answered {r['answered_rps']}, failed {r['failed']}, "
              f"{r['cpu_ms_per_request']} ms/request, node {r['node_cores']} cores{', ' + r['saturated'] if r['saturated'] else ''}")
        time.sleep(GAP_S)
    if collectors.node_arm(collectors.node_pods(node)) != arm:
        raise SystemExit(f"{rid}: the collector on {node} changed during the run; its levels are in {directory}, unrecorded")
    records.append("overhead", {
        "run_id": rid, "app": app.name, "arm": arm, "rep": rep, "node": node, "collector": collector,
        "old_image": old_image, "limit_cores": limit, "levels": results,
        "started_ms": started_ms, "ended_ms": records.now_ms(), "directory": str(directory.relative_to(records.DATA.parent)),
    })


def read_runs(path: Path = RUNS) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line] if path.exists() else []


def recorded(path: Path = RUNS) -> set[str]:
    return {record["run_id"] for record in read_runs(path)}


# run measures every arm and repetition not yet in runs.jsonl, so a stopped series resumes, and puts the collector back.
def run(app: App, node: str, prefix: str, arms: list[str], reps: int, levels: list[int], seconds: int, old_image: str) -> None:
    missing, _ = kube.nodes_without(old_image)
    if "old" in arms and node in missing:
        raise SystemExit(f"{old_image} is missing on {node}; load it with just samples load-image {old_image}")
    done = recorded()
    todo = [(rep, arm) for rep, arm in schedule(arms, reps) if run_id(prefix, app.name, arm, rep) not in done]
    print(f"{app.name} on {node}: {len(todo)} runs, about {len(todo) * (len(levels) * (seconds + GAP_S) + 120) // 60} min")
    try:
        collectors.prepare(old_image)
        for rep, arm in todo:
            run_once(app, node, arm, rep, prefix, levels, seconds, old_image)
    finally:
        collectors.restore(node)


def spread(values: list[float]) -> dict:
    return {"n": len(values), "mean": round(statistics.mean(values), 3),
            "sd": round(statistics.stdev(values), 3) if len(values) > 1 else None,
            "min": round(min(values), 3), "max": round(max(values), 3)}


# table groups runs by app, level and arm; a saturated level is left out, since its CPU per request reads low.
def table(runs: list[dict]) -> dict[tuple[str, int, str], dict]:
    groups: dict[tuple[str, int, str], dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for record in runs:
        for level, result in record["levels"].items():
            if result["saturated"] or result["cpu_ms_per_request"] is None:
                continue
            group = groups[(record["app"], int(level), record["arm"])]
            group["cpu_ms_per_request"].append(result["cpu_ms_per_request"])
            if result["node_cores"] is not None:
                group["node_cores"].append(result["node_cores"])
    return {key: {name: spread(values) for name, values in columns.items() if values} for key, columns in groups.items()}


def summary(prefix: str, path: Path = RUNS) -> int:
    rows = table([record for record in read_runs(path) if record["run_id"].startswith(prefix)])
    print(f"  {'app':<18} {'RPS':>4} {'arm':<8} {'n':>2} {'ms/request mean ± sd [min, max]':>34} {'node cores mean ± sd':>22} {'vs none':>8}")
    for app, level, arm in sorted(rows, key=lambda k: (k[0], k[1], collectors.ARMS.index(k[2]))):
        cpu, node = rows[(app, level, arm)]["cpu_ms_per_request"], rows[(app, level, arm)].get("node_cores")
        base = rows.get((app, level, "none"), {}).get("cpu_ms_per_request")
        diff = f"{cpu['mean'] - base['mean']:+.2f}" if base and arm != "none" else "-"
        node_text = f"{node['mean']:.3f} ± {node['sd'] or 0:.3f}" if node else "-"
        print(f"  {app:<18} {level:>4} {arm:<8} {cpu['n']:>2} "
              f"{cpu['mean']:>10.2f} ± {cpu['sd'] or 0:<5.2f} [{cpu['min']:.2f}, {cpu['max']:.2f}]   {node_text:>22} {diff:>8}")
    print("\nms/request: the frontend's cAdvisor CPU per answered request; vs none: the arm's mean minus the no-collector mean."
          "\nA difference within the arms' [min, max] answers nothing; add runs before deciding (#71).")
    return 0


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["summary", prefix]:
            sys.exit(summary(prefix))
        case _:
            sys.exit(__doc__)

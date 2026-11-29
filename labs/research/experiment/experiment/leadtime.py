"""Lead time (#89): how soon after a burst starts each collector signal of the app's own Deployment crosses its threshold.

  python3 -m experiment.leadtime summary <prefix>   signals of the burst runs whose id starts with <prefix>, per arm

The method was fixed before any burst was read: thresholds come from the base load before the burst, and a signal fires
on the first 5 s sample above it. Only the static arm shows a signal unchanged by scaling; the other arms add pods that
cut the signal's own growth.
"""

import random
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from experiment import compare
from experiment.apps import APPS
from experiment.records import DATA

# Consts
WEB = DATA / "web"
# The signals compared, in the order they print; cpu_cores is what the HPA reads.
SIGNALS = ("inflight_requests", "accept_queue", "syscall_rate", "cpu_pressure_avg10", "runqueue_wait",
           "cpu_throttled_fraction", "cpu_cores")
# signals.csv drops zero samples of every other signal, so a missing sample of those reads as 0.
KEEP_ZERO = {"inflight_requests", "accept_queue"}
# A queue's base median is usually 0, where a single request would cross median + MAD; it must hold one waiting.
FLOOR = {"inflight_requests": 1.0, "accept_queue": 1.0}
MAD_K = 3
# The first samples hold counters' 15 s rate windows that reach back before the run.
SETTLE_S = 15
# The tail after the burst: the load is back at base, so a signal above its threshold there fires without a burst.
TAIL_AFTER_S = 60
BOOTSTRAP = 2000
SEED = 89


@dataclass(frozen=True)
class Windows:
    """Epoch-second windows of one run: the base before the burst, the burst, and the tail after it."""

    base: tuple[int, int]
    burst: tuple[int, int]
    tail: tuple[int, int]


@dataclass(frozen=True)
class SignalRow:
    signal: str
    threshold: float
    # Seconds from the burst's start to the first sample above the threshold; None when none crosses in the burst.
    lead_s: float | None
    # Share of the tail's samples above the threshold; None without tail samples.
    false_fire: float | None


def windows(record: dict) -> Windows:
    start_ms, end_ms = compare.burst_window(record)
    start_s, end_s = start_ms // 1000, end_ms // 1000
    run_end_s = record.get("ended_ms", end_ms) // 1000
    return Windows((record["started_ms"] // 1000 + SETTLE_S, start_s), (start_s, end_s), (end_s + TAIL_AFTER_S, run_end_s))


def inside(stamp: int, window: tuple[int, int]) -> bool:
    return window[0] <= stamp < window[1]


def series(rows: list[dict], service: str, signal: str, key: str | None = None) -> dict[int, float]:
    """One service's signal per timestamp, summed over its keys, or only the given key, such as the calibrated syscall."""
    found: dict[int, float] = defaultdict(float)
    for row in rows:
        if row["service"] == service and row["signal"] == signal and (key is None or row["key"] == key):
            found[int(float(row["unix_s"]))] += float(row["value"])
    return dict(found)


def samples(values: dict[int, float], stamps: list[int], signal: str, window: tuple[int, int]) -> list[tuple[int, float]]:
    """The window's samples in time order; a missing sample is 0 for a signal whose zeros signals.csv drops."""
    if signal in KEEP_ZERO:
        return sorted((t, v) for t, v in values.items() if inside(t, window))
    return [(t, values.get(t, 0.0)) for t in stamps if inside(t, window)]


def threshold(base: list[float], signal: str) -> float | None:
    if not base:
        return None
    median = statistics.median(base)
    mad = statistics.median(abs(v - median) for v in base)
    return max(median + MAD_K * mad, FLOOR.get(signal, 0.0))


def signal_row(values: dict[int, float], stamps: list[int], signal: str, window: Windows) -> SignalRow | None:
    limit = threshold([v for _, v in samples(values, stamps, signal, window.base)], signal)
    if limit is None:
        return None
    crossed = [t for t, v in samples(values, stamps, signal, window.burst) if v > limit]
    tail = [v for _, v in samples(values, stamps, signal, window.tail)]
    return SignalRow(
        signal=signal,
        threshold=limit,
        lead_s=float(crossed[0] - window.burst[0]) if crossed else None,
        false_fire=sum(v > limit for v in tail) / len(tail) if tail else None,
    )


def slo_lead_s(workload: list[dict], window: Windows) -> float | None:
    """Seconds from the burst's start to its first second with p95 above the SLO, from workload.csv."""
    late = [float(r["timestamp_epoch"]) for r in workload
            if inside(int(float(r["timestamp_epoch"])), window.burst) and float(r["p95_latency_ms"]) > compare.SLO_P95_MS]
    return round(min(late) - window.burst[0], 1) if late else None


def run_table(record: dict, directory: Path) -> list[SignalRow]:
    rows = compare.read_csv(directory / "signals.csv")
    stamps = sorted({int(float(row["unix_s"])) for row in rows})
    app = APPS.get(record["app"])
    service = app.deployment if app else "frontend"
    # croft scale reads the calibrated syscall alone, so syscall_rate is that syscall's rate.
    syscall = app.scaler.syscall if app and app.scaler else None
    window = windows(record)
    table = []
    for signal in SIGNALS:
        values = series(rows, service, signal, syscall if signal == "syscall_rate" else None)
        if row := signal_row(values, stamps, signal, window):
            table.append(row)
    return table


def bootstrap(values: list[float], seed: int = SEED) -> tuple[float, float, float] | None:
    """The median and its 95% percentile bootstrap interval, with a fixed seed so a rerun prints the same."""
    if not values:
        return None
    rng = random.Random(seed)
    medians = sorted(statistics.median(rng.choices(values, k=len(values))) for _ in range(BOOTSTRAP))
    return statistics.median(values), medians[int(0.025 * BOOTSTRAP)], medians[int(0.975 * BOOTSTRAP) - 1]


def interval(values: list[float]) -> str:
    found = bootstrap(values)
    return "-" if found is None else f"{found[0]:.0f} [{found[1]:.0f}, {found[2]:.0f}]"


def arm_key(record: dict) -> tuple:
    arm = compare.arm(record)
    # The static arm comes first: scaling changes no signal there.
    return (arm["app"], arm["scale"], arm["probes"], arm["scaler"] != "static", arm["scaler"], arm["concurrent"])


def summary(prefix: str, web: Path = WEB) -> int:
    groups: dict[tuple, list[tuple[dict, list[SignalRow]]]] = defaultdict(list)
    for record in compare.burst_records(web / "runs.jsonl", [prefix]):
        directory = web / record["run_id"]
        metrics = compare.run_metrics(record, directory)
        metrics["slo_lead_s"] = slo_lead_s(compare.read_csv(directory / "workload.csv"), windows(record))
        groups[arm_key(record)].append((metrics, run_table(record, directory)))
    for key in sorted(groups):
        runs = groups[key]
        app, scale, probes, _, scaler, concurrent = key
        print(f"\n{app} burst x{scale:g}, probes {probes}, {scaler}{', concurrent' if concurrent else ''} (n={len(runs)})"
              f"{'  <- the clean read' if scaler == 'static' else ''}")
        print(f"  {'signal':<24} {'lead_s median [95% CI]':>24} {'fired':>7} {'false_fire':>11}")
        for signal in SIGNALS:
            rows = [row for _, table in runs for row in table if row.signal == signal]
            if not rows:
                continue
            leads = [row.lead_s for row in rows if row.lead_s is not None]
            false = [row.false_fire for row in rows if row.false_fire is not None]
            share = f"{statistics.fmean(false):.2f}" if false else "-"
            print(f"  {signal:<24} {interval(leads):>24} {len(leads):>3}/{len(rows):<3} {share:>11}")
        for column in ("hpa_first_up_s", "croft_first_up_s", "slo_lead_s"):
            values = [metrics[column] for metrics, _ in runs if metrics.get(column) is not None]
            print(f"  {column:<24} {interval(values):>24} {len(values):>3}/{len(runs):<3}")
    print(f"\nseconds after the burst's start; threshold: base median + {MAD_K}·MAD, at least 1 for a queue; "
          f"false_fire: share of samples above it from {TAIL_AFTER_S} s after the burst to the run's end")
    return 0


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["summary", prefix]:
            sys.exit(summary(prefix))
        case _:
            sys.exit(__doc__)

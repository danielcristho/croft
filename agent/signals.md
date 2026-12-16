# Dataset, signals and results

## Row format

One JSON line per process per 2 s poll:

| Field | Holds |
|---|---|
| `unix_ms`, `tgid` | time and process |
| `process` | `comm`, `exe`, `cgroup`, `container_id`, `cwd` (working directory, names the project of a host process), `framework` (see `frameworks.json`; left out when none) |
| `workload` | `gpu-onset`, `gpu-held` or `no-gpu` |
| `usage` | process CPU, RSS, threads, context switches, I/O and network bytes per second, `runqueue_s` |
| `cgroup_usage` | `cpu_cores`, `cpu_throttled_fraction`, `memory_bytes`, `oom_kills`, PSI `*_pressure_avg10` |
| `syscalls` | list of `{name, rate_per_sec}` |
| `label` | set by labelled experiments |

A process matching several `frameworks.json` entries takes the earliest: serving and
orchestration (sglang, vllm, ollama, ray, spark) before transformers, transformers before
the ML frameworks, pandas last. transformers is seen through `tokenizers` and `safetensors`,
its own code maps nothing; spark through `cmdline`, since the JVM reads jars without mapping them.

Idle processes are written every 15 polls. Empty GPU fields are left out.
A process that held a GPU fd before the collector started reads as `gpu-held` with `ioctl_count` 0.

Pre-filter large files with `grep -F -f ids.txt` on container ids before parsing
JSON; parsing tens of gigabytes in Python takes many minutes.

## Signals for web services

The signal differs per application: `croft scale` reads the calibrated syscall of
`apps.json` (see [project.md](project.md)). The table below holds the first findings,
measured on a synthetic web app.

| Signal | Use |
|---|---|
| `sendto` rate ÷ 2.06 | request rate as the kernel sees it; correlation about 0.8 with the load generator |
| `recvfrom`, `epoll_wait` | also about one per request |
| `accept4` | not usable: ingress-nginx keeps upstream connections alive, new connections are rare |
| `network_rx_bytes_s` | tracks requests; counted per network namespace, so take the max per pod |
| `cpu_pressure_avg10 > 10` or `cpu_throttled_fraction > 0.2`, two polls | pressure rule of the lead-time notebook |
| `runqueue_s` | seconds per second the threads waited for a CPU, summed over threads (rq time, Landau et al. 2026); a 2 s window where PSI averages 10 s. Checked on one host: 4 CPU-bound processes on 1 CPU read 3.00, by quota or by pinning; one alone reads 0. On the burst4-croft bursts it fires with `sendto` and PSI (0.1–2.3 s), tracks throttling per pod (r 0.80, 1.8× higher) and climbs with the pod count, so it does not size a burst |
| request rate × CPU per request ÷ (limit × 0.7) | projected utilization, and the replicas a burst needs |

The webapp costs 45–58 ms of CPU per request; node calibration gives 38–64 ms
and speed factors 1.000 / 0.792 / 0.597 (`data/node-speed.json`).

`sendto` counts answered requests. Once a pod saturates, it shows the pod's
capacity, not the offered load, and the replica estimate comes out low. The
missing signal is the queue of connections waiting to be accepted.

A web run's `signals.csv` holds the collector's series per service, every 5 s, in
long form (`unix_s`, `service`, `signal`, `key`, `value`). The `signal` values:

| `signal` | Collector series | `key` |
|---|---|---|
| `syscall_rate` | `croft_container_syscall_rate` | syscall |
| `syscall_bytes_s`, `socket_io_s`, `connects_s` | the `_total` counters, as a rate over 15 s | syscall; direction; address:port |
| `cpu_cores`, `runqueue_wait` | `croft_container_cpu_cores`, `croft_container_runqueue_wait` | |
| `inflight_requests`, `accept_queue` | `croft_container_inflight_requests`, `croft_container_accept_queue` | |
| `cpu_pressure_avg10`, `cpu_throttled_fraction` | the container cgroup's PSI and `cpu.stat`, the max over the service's pods: a per-container ratio summed would grow with the replica count | |

Zero samples are dropped, except for `inflight_requests` and `accept_queue`: a
0 there means the collector tracks the container and nothing waits. A missing
row means no series, such as a container with no tracked connection or no
listener. `cpu_throttled_fraction` in `signals.csv` comes from the collector,
while the column of the same name in `services.csv` and `prometheus.csv` comes from
cAdvisor. Runs recorded before these four signals were added can be exported again
while Prometheus keeps them (10 days): `uv run run.py signals --prefix <prefix>`. It keeps the
file a run wrote when the new export misses the run's Deployment or holds fewer samples.

## Notebooks

`research/` holds the notebooks, which read datasets through `croft.dataset` from `python/`, and a
JupyterLab container (`docker compose up -d`, port 8890, token in `.env`).

| Notebook | Question |
|---|---|
| `lead_time.ipynb` | how far ahead of the HPA and the SLO the pressure signal rises, on steps and ramps |
| `burst_signals.ipynb` | which syscall tracks requests; reaction time per signal; open-loop bursts |

Outside the container, set the paths:

```sh
cd research
CROFT_DATASET=$PWD/data/nodes EXPERIMENT_DATA=$PWD/../labs/research/experiment/data \
  uv run jupyter nbconvert --to notebook --execute --inplace burst_signals.ipynb
```

Parsed rows are cached in `out/`, keyed by a fingerprint of the dataset files. A
new collect invalidates the cache, and the next run rereads everything.

## Results so far

| Load | Result |
|---|---|
| Ramp (Locust) | pressure signal warns 80 ± 20 s before p95 > 500 ms |
| Step 2 → 4 users | request rate reacts in about 1 s, pressure in 1–31 s, HPA in 19–34 s |
| Step to 8 or 12 users | closed-loop load hides the burst; the SLO breaks within 0–5 s |
| Open-loop burst 5 → 75 RPS, default probes | croft request rate reacts in 0–2 s; the HPA never scaled: the overloaded pod failed its probes and restarted, and the metrics API returned nothing; about 96% of burst requests failed |
| CPU heterogeneity | the same request costs 1.69× more CPU on the slowest node; the HPA averaged 67% while one replica throttled 34% |

The ramp rule (the episode in progress when the SLO breaks) was chosen after
seeing the data; say so when citing it.

### HPA against croft on hotel-reservation (`main-*`)

Burst 10 → 150 → 10 RPS (scale 1, 120 s burst), open loop, `--probes relaxed`,
frontend pinned to one node, collector `croft-collector:operands`. Five
repetitions of four arms, interleaved, on 2026-11-29/30. Scored with
`run.py compare --prefix main-`.

The HPA and croft runs of this batch were repeated on 2026-12-13 after a batch
effect in the HPA (p = 0.04). The published tables are on the website results page.

| Mean ± sd, n=5 | static, 7 pods | HPA | croft | croft-step |
|---|---|---|---|---|
| first scale-up after the burst | – | 39.0 ± 6.4 s | 11.7 ± 0.9 s | 13.2 ± 2.8 s |
| first new pod Ready | – | 41.0 ± 5.9 s | 14.0 ± 2.1 s | 16.1 ± 4.7 s |
| peak replicas | 7 | 3.6 | 7 | 7 |
| seconds of the burst with p95 > 500 ms | 0 | 94.6 ± 8.6 | 30.4 ± 1.5 | 31.6 ± 3.2 |
| failed fraction | 0.00 | 0.25 ± 0.06 | 0.09 ± 0.01 | 0.09 ± 0.03 |
| replica-seconds | 6335 | 1991 | 3281 | 3275 |

- Every croft run scaled before every HPA run, and the ranges of the four
  timing and failure rows do not overlap. `f2-hr` (n=3) gave the same picture.
- `croft-step` has the HPA's scale-up cap (4 pods or 100% per 15 s) and matches
  croft, so the cap is not what slows the HPA. The HPA added one pod per 30–45 s:
  the frontend's CPU request equals its limit, so a throttled pod reports at
  most 100%, and at a 70% target one decision grows it by at most about 1.43×.
  The burst ended before the HPA passed 4 pods.
- `hpa-burstable` tests that explanation: the same HPA with a 100m request under
  the 200m limit, so utilization can reach 200% and one decision can grow the
  Deployment about 2.86×. See the next table.
- croft also climbs in steps (issue #8): its rate counts answered requests, so
  it rose 27 → 60 → 106 → 134 → 140/s as pods came. Polling every 2 s, it still
  reached 7 pods about 40 s after its first scale-up.
- croft used 1.65× the HPA's replica-seconds and about half of static's. Both
  autoscalers fail requests until the first new pods are Ready.

Limits, to state with any claim from this table:

- The HPA runs at its defaults: a 70% target, request equal to limit, no
  `behavior`. One tuning has been run (`hpa-burstable`, below); a lower target
  and the HPA's sync period have not.
- One application, one step-shaped burst, n=5, with the frontend pinned to one
  worker of the three-node cluster.
- The collector costs about 0.11–0.15 cores per node and does not measurably
  raise the frontend's CPU per request (issue #71). It is the same in every arm.
- One run with the HPA also scaling `rate` (`ar-none-1`, n=1) spent 93 s over
  the SLO, as the HPA alone, at 6670 replica-seconds in all, more than static.

### A burstable HPA on hotel-reservation (`hb-*`)

The `hpa-burstable` arm (issue #111): the HPA with the frontend's CPU request
patched to 100m under its 200m limit, the 70% target unchanged, so the HPA aims
at 70m per pod and a throttled pod reports up to 200%. Same burst and harness as
`main-*`, five repetitions on 2026-12-04. Scored with
`run.py compare --prefix main- hb-`.

| Mean ± sd, n=5 | HPA | hpa-burstable | croft |
|---|---|---|---|
| first scale-up after the burst | 39.0 ± 6.4 s | 27.5 ± 4.8 s | 11.7 ± 0.9 s |
| first new pod Ready | 41.0 ± 5.9 s | 28.7 ± 4.7 s | 14.0 ± 2.1 s |
| peak replicas | 3.6 | 10, its `maxReplicas` | 7 |
| seconds of the burst with p95 > 500 ms | 94.6 ± 8.6 | 44.0 ± 6.6 | 30.4 ± 1.5 |
| failed fraction | 0.25 ± 0.06 | 0.16 ± 0.05 | 0.09 ± 0.01 |
| replica-seconds | 1991 | 4253 | 3281 |

- The HPA's steps grew as predicted: 1 → 3 → 6 → 8 → 10 in every run. Its first
  scale-up also came earlier, because a 70% target of a 100m request is crossed
  sooner.
- It still scaled later than croft in every run (23.4–35.4 s against
  10.4–12.8 s), and the timing, SLO and failure rows do not overlap croft's.
- It overshot to 10 replicas where 7 serve the burst, so it used 1.3× croft's
  replica-seconds for a worse result.
- `hb-*` ran four days after `main-*`; cluster state can differ between them.

Earlier, at scale 2 with three repetitions, croft scaled 5.6 s after the burst
and the HPA 28.1 s; the burst was too light to separate the SLO, and the HPA
running beside croft undid its scale-ups.

On a sudden burst, no signal rose before the load arrived: the gain is acting at
+4 to +6 s, not predicting.

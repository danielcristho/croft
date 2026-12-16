---
title: Results
description: What the lab experiments have shown so far.
sidebar:
  order: 1
---

Measured on the three-node [lab cluster](/guides/lab-cluster/) with the [burst harness](/guides/experiments/), against the HPA at a 70% CPU target. The comparison of the HPA with croft pins the scaled frontend to one worker; the CPU heterogeneity row compares all three nodes.

| Load | Result |
|---|---|
| Ramp (Locust) | the pressure signal warns 80 ± 20 s before p95 latency passes 500 ms |
| Step from 2 to 4 users | request rate reacts in about 1 s, pressure in 1–31 s, the HPA in 19–34 s |
| Step to 8 or 12 users | closed-loop load hides the burst; the SLO breaks within 0–5 s |
| Open-loop burst, 5 → 75 RPS, default probes | croft's request rate reacts in 0–2 s; the HPA never scaled: the overloaded pod failed its probes and restarted, and the metrics API returned nothing; about 96% of burst requests failed |
| CPU heterogeneity | the same request costs 1.69× more CPU on the slowest node; the HPA averaged 67% while one replica throttled 34% |

The ramp rule (the episode in progress when the SLO breaks) was chosen after seeing the data; say so when citing it.

## HPA against croft on hotel-reservation

The frontend of hotel-reservation, with every pod pinned to the same worker of the three-node cluster, CPU request and limit 200m, relaxed probes. The HPA and croft use the same sizing rule at a 70% target; they differ in where the request rate comes from. HPA and croft ran ten times each, interleaved; the other arms five times each, in a second batch right after. Values are the mean over runs with a 95% bootstrap confidence interval in brackets; a single value had no spread.

Runs 1 to 5 of the HPA and croft were repeated. A permutation test showed that the HPA's first scale-up differed between that batch and runs 6 to 10 (p = 0.04), so the first batch is kept out of the tables. It was worse for the HPA: with all 15 runs per arm, the first scale-up would be 32.8 s for the HPA and 12.2 s for croft, and the time over 500 ms 80.9 s and 29.7 s.

![Median p95 latency and ready pods of ten HPA runs and ten croft runs during a burst from 10 to 150 requests per second.](../../../../../assets/burst-response.png)

### Burst from 10 to 150 req/s for 120 s

| Mean [95% CI] | static, 7 pods | HPA | burstable HPA | croft | croft-step |
|---|---|---|---|---|---|
| runs | 5 | 10 | 5 | 10 | 5 |
| first scale-up after the burst (s) | – | 29.7 [23.7, 35.9] | 22.2 [21.0, 24.2] | 12.4 [11.3, 13.5] | 12.1 [11.2, 12.9] |
| first new pod Ready (s) | – | 31.4 [25.6, 37.8] | 23.8 [22.5, 25.5] | 13.7 [12.5, 14.9] | 13.2 [12.4, 13.9] |
| peak replicas | 7 | 4.3 [3.9, 4.7] | 10, its maximum | 7 | 7 |
| seconds of the burst with p95 > 500 ms | 0 | 74.0 [65.0, 82.6] | 46.0 [41.2, 51.4] | 29.4 [27.2, 31.5] | 29.0 [27.2, 31.0] |
| failed fraction | 0.00 | 0.19 [0.15, 0.22] | 0.12 [0.11, 0.13] | 0.07 [0.06, 0.09] | 0.09 [0.08, 0.09] |
| replica-seconds | 6335 | 2291 [2150, 2417] | 4355 [4301, 4421] | 3200 [3179, 3224] | 3281 [3275, 3293] |

- `croft-step` is croft with the HPA's scale-up cap. It reacted as fast as croft, so the cap does not hold croft back.
- `burstable HPA` lowers the CPU request to 100m under the 200m limit, so a throttled pod reports up to 200% and one decision grows the Deployment about 2.86×. It reacted earlier than the default HPA but later than croft in every run (20.9–26.1 s against 10.0–15.7 s), and it overshot to 10 pods where 7 serve the burst.
- Over the 30 autoscaled runs, the first scale-up has a Spearman correlation of 0.90 with the seconds over the SLO and 0.91 with the failed fraction. The peak replica count goes with replica-seconds (0.93), not with the SLO (−0.54).
- croft paid for its speed with 1.40× the HPA's replica-seconds and 0.51× those of the static deployment.

### Other load shapes

| Mean [95% CI], ten runs per arm | HPA | croft |
|---|---|---|
| burst × 1.5 (15 → 225 req/s): first scale-up (s) | 28.5 [23.8, 33.1] | 10.9 [10.3, 11.5] |
| burst × 1.5: seconds with p95 > 500 ms | 100.4 [90.6, 109.1] | 32.0 [28.7, 35.4] |
| burst × 1.5: failed fraction | 0.27 [0.23, 0.32] | 0.12 [0.11, 0.13] |
| burst × 1.5: replica-seconds | 2738 [2468, 3011] | 4379 [4331, 4418] |
| ramp 7.5 → 150 req/s over 600 s: first scale-up (s) | 123.0 [118.6, 126.1] | 69.3 [68.2, 70.3] |
| ramp: seconds with p95 > 500 ms | 0.2 [0.0, 0.6] | 0 |
| ramp: replica-seconds | 1630 [1617, 1644] | 2181 [2166, 2196] |

croft scaled first in every paired run of both. On the ramp neither autoscaler broke the SLO, so croft's earlier start only cost replicas.

### Two more applications

Ten runs per arm, with the same harness and a burst of 120 s.

| Mean [95% CI] | HPA | croft |
|---|---|---|
| Online Boutique (6 → 90 req/s): first scale-up (s) | 32.6 [32.3, 32.8] | 4.2 [3.9, 4.6] |
| Online Boutique: seconds with p95 > 500 ms | 59.1 [56.2, 62.0] | 18.0 [17.1, 18.9] |
| Online Boutique: failed fraction | 0.00 | 0.00 |
| Online Boutique: replica-seconds | 1925 [1829, 1994] | 4034 [3857, 4220] |
| OpenTelemetry Demo (5.5 → 82.5 req/s): first scale-up (s) | 36.0 [30.5, 41.5] | 13.9 [11.8, 15.5] |
| OpenTelemetry Demo: seconds with p95 > 500 ms | 106.4 [96.2, 115.1] | 83.5 [68.5, 99.3] |
| OpenTelemetry Demo: failed fraction | 0.63 [0.53, 0.73] | 0.42 [0.27, 0.58] |
| OpenTelemetry Demo: replica-seconds | 1889 [1781, 1985] | 4037 [3881, 4193] |

croft scaled first in every pair of runs, and used about 2.1× the HPA's replica-seconds on both.

- On Online Boutique it overshot: it peaked at 8.8 replicas on average, against 3.3 for the HPA.
- croft ran with 11.71 ms of CPU per request in eight of the Online Boutique runs and with 11.28 ms in two. Both ask for 8 replicas at the peak of the burst, and the two runs fall inside the range of the others.
- On the OpenTelemetry Demo the reaction came earlier but the service did not recover in every run. The time over 500 ms was shorter in 7 of 10 pairs and the failed fraction lower in 9 of 10. Its database runs one fixed replica and came close to its CPU limit, so this series measures the autoscaler and a backend limit together.

### Which signal follows the load

On the frontend, over the 20 HPA and croft runs (the collector runs in both):

| Signal | r with answered load | rises after the burst |
|---|---|---|
| `write` calls | 0.89 | within one 5 s sample |
| `read`, `epoll_pwait`, `futex` calls | 0.85–0.87 | within one sample |
| CPU cores | 0.90 | within one sample |
| run-queue wait | 0.79 | within one sample |
| in-flight requests, accept queue | 0.20, 0.06 | stay near zero until the pod is overloaded |

On one saturated replica the `write` rate gives 31.0 req/s and CPU use gives 32.0 req/s, both at the pod's capacity of about 32 req/s. The syscall rate does not see more of the burst than CPU use. It reaches `croft scale` every 2 s from the kernel, where CPU reaches the HPA through the metrics API, and that is where croft gains its time.

Across 45 services of hotel-reservation, Online Boutique and the OpenTelemetry Demo, 15 have a syscall rate that follows the answered load (r ≥ 0.8, at least a twofold rise): gateways, business services on the request path, and caches. memcached makes one `sendmsg` per request. Databases behind the caches and support services such as consul do not follow the load. In the 15 that do, background activity is 0.33 of the syscall rate at low load and 0.64 of CPU use. Online Boutique and the OpenTelemetry Demo have one run each here; in the OpenTelemetry Demo run the frontend stopped answering about 60 s into the burst.

The autoscaling comparison covers three applications, each scaled on one of the three nodes, so it does not show scaling across nodes of different speed. A lower HPA target and a shorter sync period have not been run. The collector costs about 0.11–0.15 cores per node and does not measurably raise the frontend's CPU per request (issue #71).

## Calibration

The lab webapp costs 45–58 ms of CPU per request. Node calibration gives 38–64 ms and speed factors 1.000, 0.792 and 0.597.

## Open questions

- The calibrated syscall counts answered requests, so a saturated pod shows its capacity, not the offered load. The missing signal is the queue of connections waiting to be accepted (issue #11).
- `runqueue_s` fires with `sendto` and PSI on bursts (0.1–2.3 s) and tracks throttling per pod, but climbs with the pod count, so it does not size a burst.
- The burst on the OpenTelemetry Demo also overloads its database, so a load that only its frontend limits is still to be tested (issue #24).

## Notebooks

| Notebook | Question |
|---|---|
| `research/lead_time.ipynb` | how far ahead of the HPA and the SLO the pressure signal rises, on steps and ramps |
| `research/burst_signals.ipynb` | which syscall tracks requests; reaction time per signal; open-loop bursts |

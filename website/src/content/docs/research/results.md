---
title: Results
description: What the lab experiments have shown so far.
sidebar:
  order: 1
---

Measured on the three-node [lab cluster](/guides/lab-cluster/) with the [burst harness](/guides/experiments/), against the HPA at a 70% CPU target.

| Load | Result |
|---|---|
| Ramp (Locust) | the pressure signal warns 80 ± 20 s before p95 latency passes 500 ms |
| Step from 2 to 4 users | request rate reacts in about 1 s, pressure in 1–31 s, the HPA in 19–34 s |
| Step to 8 or 12 users | closed-loop load hides the burst; the SLO breaks within 0–5 s |
| Open-loop burst, 5 → 75 RPS, default probes | croft's request rate reacts in 0–2 s; the HPA never scaled: the overloaded pod failed its probes and restarted, and the metrics API returned nothing; about 96% of burst requests failed |
| CPU heterogeneity | the same request costs 1.69× more CPU on the slowest node; the HPA averaged 67% while one replica throttled 34% |

The ramp rule (the episode in progress when the SLO breaks) was chosen after seeing the data; say so when citing it.

## HPA against croft on hotel-reservation

An open-loop burst from 10 to 150 RPS for 120 s, five repetitions of each arm, interleaved. `croft-step` is croft with the HPA's scale-up cap.

| Mean ± sd, n=5 | static, 7 pods | HPA | croft | croft-step |
|---|---|---|---|---|
| first scale-up after the burst | – | 39.0 ± 6.4 s | 11.7 ± 0.9 s | 13.2 ± 2.8 s |
| first new pod Ready | – | 41.0 ± 5.9 s | 14.0 ± 2.1 s | 16.1 ± 4.7 s |
| peak replicas | 7 | 3.6 | 7 | 7 |
| seconds of the burst with p95 > 500 ms | 0 | 94.6 ± 8.6 | 30.4 ± 1.5 | 31.6 ± 3.2 |
| failed fraction | 0.00 | 0.25 ± 0.06 | 0.09 ± 0.01 | 0.09 ± 0.03 |
| replica-seconds | 6335 | 1991 | 3281 | 3275 |

croft reacted earlier in every run. With the HPA's own scale-up cap it did the same, so what holds the HPA back is its signal, not its step size. The frontend's CPU request equals its limit, so a throttled pod reports at most 100%, and at a 70% target each HPA decision adds about 1.43× at most. croft paid for its speed with 1.65× the HPA's replica-seconds.

These runs compare croft with an HPA at its defaults, on one application, one burst shape and one node. A tuned HPA has not been run, and the collector's own CPU cost is still being measured (issue #71).

## Calibration

The lab webapp costs 45–58 ms of CPU per request. Node calibration gives 38–64 ms and speed factors 1.000, 0.792 and 0.597.

## Open questions

- `sendto` counts answered requests, so a saturated pod shows its capacity, not the offered load. The missing signal is the queue of connections waiting to be accepted (issue #11).
- `runqueue_s` fires with `sendto` and PSI on bursts (0.1–2.3 s) and tracks throttling per pod, but climbs with the pod count, so it does not size a burst.
- The comparison above covers hotel-reservation. Online Boutique and the OpenTelemetry Demo still need recalibrating before their series (issue #24).

## Notebooks

| Notebook | Question |
|---|---|
| `research/lead_time.ipynb` | how far ahead of the HPA and the SLO the pressure signal rises, on steps and ramps |
| `research/burst_signals.ipynb` | which syscall tracks requests; reaction time per signal; open-loop bursts |

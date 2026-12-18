<div align="center">

<img src="assets/croft-logo.svg" width="160" alt="Croft logo" />

# Croft

**Kubernetes autoscaling that reacts to eBPF kernel signals**

[![CI](https://github.com/danielcristho/croft/actions/workflows/ci.yml/badge.svg)](https://github.com/danielcristho/croft/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Artifact Hub](https://img.shields.io/endpoint?url=https://artifacthub.io/badge/repository/croft)](https://artifacthub.io/packages/search?repo=croft)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/danielcristho/croft/badge)](https://scorecard.dev/viewer/?uri=github.com/danielcristho/croft)
[![Built With Aya](https://img.shields.io/badge/Built_With_Aya-000)](https://aya-rs.dev/)
[![Built With Ratatui](https://img.shields.io/badge/Built_With_Ratatui-000?logo=ratatui&logoColor=fff)](https://ratatui.rs/)

[Docs](https://croft-docs.pages.dev) · [Getting started](#getting-started) · [Deployment](deploy/README.md) · [Experiments](labs/research/experiment/README.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md)

</div>

When traffic suddenly jumps, Kubernetes adds pods late. Its autoscaler, the HPA,
waits for CPU use to climb and for a metrics pipeline to report it. In the
meantime your users wait, and some requests fail.

Croft notices the requests themselves. It counts them in the Linux kernel with
eBPF, every 2 seconds, and adds the pods they need. Your application does not
change, but you first measure what one request costs it.

## Why croft

- **It reacts to requests, not to CPU.** The syscall rate rises with the first
  extra request; CPU use and its metrics pipeline follow seconds later.
- **Your application stays as it is.** No SDK, sidecar or exporter in your pods,
  only one calibration of what a request costs.
- **You see what each container asks of the kernel.** `croft top` shows it live,
  and the collector keeps it as a dataset you can analyse later.
- **Every claim comes with its numbers.** Each run records the collector it ran
  beside, and the results report confidence intervals and where croft did not help.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/hpa-vs-croft-dark.png">
    <img src="assets/hpa-vs-croft-light.png" width="760" alt="On a burst, croft scales up 2.4 times sooner than the default HPA. First scale-up: HPA 30 seconds, croft 12 seconds. Time with slow responses: HPA 74 seconds, croft 29 seconds. Failed requests: HPA 19%, croft 7%. Pod time used: croft 1.4 times the HPA.">
  </picture>
</p>

A burst from 10 to 150 requests per second for 120 seconds on
[Hotel Reservation](https://github.com/delimitrou/DeathStarBench), ten runs each.
A slow response is a p95 latency over 500 ms. Croft reacts sooner and runs more
pods, so it also uses more pod time.

What the chart does not show:

- **The gain is smaller against a tuned HPA.** With a CPU request of half the limit,
  the HPA first scaled after 22 s instead of 30 s. A lower target and a shorter sync
  period have not been tested.
- **Croft does not rescue every application.** On the OpenTelemetry Demo it scaled
  first in all ten pairs, yet 42% of requests still failed, against 63% with the HPA,
  and in three pairs the slow period was no shorter.
- **A slow ramp needs no help.** Both kept latency low, and croft only cost more pods.

The [full results](https://croft-docs.pages.dev/research/results/) have every series,
with confidence intervals.

> [!IMPORTANT]
> Croft is experimental and runs in a lab cluster, not in production. The results
> cover three applications, each scaled on one worker of a three-node k3s cluster
> ([setup](labs/research/experiment/SETUP.md#6-cluster)). Croft reacts to a burst;
> it does not predict one. See [Limitations](#limitations).

## See it run

`croft scale` sees the request rate jump from 5 to 24 per second, and asks for a
second pod once two polls in a row need it. This is a dry run, so it only logs the decision.

<p align="center">
  <img src="assets/croft-scale.gif" width="760" alt="Terminal recording of croft scale in a dry run. The rate rises from about 5 to 24 requests per second, the need changes from 1 to 2 replicas, and croft logs scale up from 1 to 2.">
</p>

`croft top` shows what each process asks of the kernel. Here `frontend` takes the
load and is throttled.

<p align="center">
  <img src="assets/croft-top.gif" width="760" alt="Terminal recording of croft top on a Kubernetes node: a live table of processes with their container, CPU, memory, throttling, CPU pressure and busiest syscalls, with frontend at the top.">
</p>

## How it works

A web server makes a steady number of syscalls per request, so the rate of one
syscall gives the request rate, seen from inside the node. Multiplied by the CPU
each request costs, it gives the replicas the load needs.

<p align="center">
  <img src="assets/scaling-flow.svg" width="760" alt="A burst of requests reaches a pod. The HPA reads its CPU every 15 seconds; croft reads its syscalls through eBPF every 2 seconds. Both set the number of replicas.">
</p>

Croft has two parts: a collector, which runs on every node and records what each
process does, and `croft scale`, which sets the replica count of one Deployment
from the collector's signals. It is written in Rust with [Aya](https://aya-rs.dev).

<p align="center">
  <img src="assets/architecture.svg" width="860" alt="croft architecture: inside the Linux kernel, eBPF programs and kernel files record syscall rates, bytes moved, CPU wait, connections, socket I/O, GPU use, CPU pressure and processes for your app's pods. The croft collector reads them every 2 seconds and writes a dataset, serves Prometheus and feeds croft scale, which sets the number of pods.">
</p>

## How it compares

| | HPA | croft |
|---|---|---|
| Signal | CPU or memory use from metrics-server; other metrics through an adapter | syscall rate per container, from eBPF |
| Read every | 15 s | 2 s |
| Needs from the app | a CPU request | a calibration: syscalls and CPU per request |
| Runs | in the control plane | as a DaemonSet with root, plus one `croft scale` per Deployment |

## Features

### Per-container signals from the kernel

The collector attaches to kernel tracepoints and reads `/proc` and cgroup files
beside them. Every two seconds it records each container's syscall rates, CPU,
memory, throttling, pressure and run queue wait. It needs no change to the
application, no sidecar and no instrumentation library.

### Scaling on the request rate

`croft scale` reads the syscall calibrated for an application from the collector
on each node, and asks for more replicas after two polls in a row agree. It uses
the same target and the same upper bound as the HPA it replaces, and waits 300 s
before scaling down.

### A dataset for offline analysis

Each poll appends a row per process to a JSON Lines dataset, rotated and
compressed into zstd segments. `croft stats`, `croft top` and `croft profile` read
it, and `croft collect` pulls it from every node of a cluster.

### GPU workload detection

Calls to `/dev/nvidia*` show which processes hold a GPU and when they start using
it. The libraries a process loads show its framework, from a
[catalog you can extend](collector/collector/frameworks.json).

### Limited reads

The eBPF programs read user memory in two places only: the path given to `openat`,
to spot `/dev/nvidia*`, and the address given to `connect`. They do not read
syscall buffers or environment variables. [Data sources](https://croft-docs.pages.dev/reference/data-sources/)
lists every tracepoint and file.

## Getting started

### Kubernetes

The Helm chart runs the collector on every node:

```sh
helm install croft oci://ghcr.io/danielcristho/charts/croft -n croft --create-namespace
kubectl -n croft get pods -o wide
```

Each release publishes the chart and the image with the same version; add
`--version X.Y.Z` to pin one. From a clone, `deploy/helm/croft` installs the
chart of `main`.

To scale a Deployment, add it under `scaler.targets` with `dryRun: true`, watch
the decisions in the log, then turn `dryRun` off and remove the Deployment's HPA.
The [deployment guide](deploy/README.md#111-scale-your-own-deployment) shows the
values.

With one target on a three-node cluster, the chart runs one collector per node and
one scaler:

<p align="center">
  <img src="assets/croft-install.gif" width="860" alt="Terminal recording of helm install with a values file, then kubectl listing the croft-collector DaemonSet, the croft-scaler-web Deployment and their four running pods.">
</p>

### The CLI

`croft` runs `scale`, `collect`, `top` and the other commands from your own
machine. Each release ships it for Linux x86-64:

- Download the binary and checksum

```sh
curl -LO https://github.com/danielcristho/croft/releases/latest/download/croft-linux-amd64
curl -LO https://github.com/danielcristho/croft/releases/latest/download/croft-linux-amd64.sha256
```

- Verify the checksum

```sh
echo "$(cat croft-linux-amd64.sha256)  croft-linux-amd64" | sha256sum --check
```

- Install Croft

```sh
sudo install -m 0755 croft-linux-amd64 /usr/local/bin/croft
```

- Check the version

```sh
croft --version
```

> Replace `latest/download` with `download/vX.Y.Z` for one release. Without root,
> install it to `~/.local/bin` instead. The binary needs glibc 2.34 or newer
> (Ubuntu 22.04, Debian 12, RHEL 9); on an older host, use the Docker image.

### One host with Docker

Build the image and start the collector on one host:

```sh
docker build -f deploy/docker/Dockerfile -t croft-collector .
sudo mkdir -p /var/lib/croft
just docker-up
docker exec -it croft-collector croft top
```

The [deployment guide](deploy/README.md) covers Kubernetes, systemd and each flag
the container needs.

### Scale a Deployment

`croft scale` needs two numbers measured for the application: the calls of one
syscall per request, and the CPU one request costs.

```sh
croft scale \
  --namespace hotel-res \
  --deployment frontend \
  --syscall write \
  --calls-per-request 11.8 \
  --cpu-per-request-ms 6.18
```

[`deploy/kubernetes/scaler.yaml`](deploy/kubernetes/scaler.yaml) runs it in a
cluster. [`RUNNING.md`](labs/research/experiment/RUNNING.md) shows how to measure
the two numbers.

## Limitations

- **Calibration per application.** `croft scale` needs the syscalls and the CPU
  one request costs, measured for each application.
- **It counts answered requests.** The calibrated syscall rises with requests a
  pod answers, so a saturated pod shows its capacity, not the offered load. The queue of
  connections waiting to be accepted would show it (issue #11).
- **Measured on one worker.** The comparison with the HPA pins the frontend to one
  of the three nodes, so it does not show scaling across nodes of different speed.
- **Root on every node.** The collector loads eBPF programs, so it runs as root or
  in a privileged container. [Limited reads](#limited-reads) lists what it reads.
- **One container per pod.** `croft scale` sizes replicas from the CPU request of
  the pod's first container.
- **No scale to zero.** It keeps at least one replica.

## Commands

| Command | Does |
|---|---|
| `croft run` | runs the collector on this host; needs root |
| `croft top` | shows the processes of the newest poll |
| `croft stats` | summarizes datasets |
| `croft profile` | prints a container's resource profile over a window, as JSON |
| `croft deploy` | starts the collector on Docker or Kubernetes |
| `croft collect` | pulls each node's dataset from the DaemonSet |
| `croft scale` | sets a Deployment's replicas from the request rate the collectors see |

The [command reference](https://croft-docs.pages.dev/reference/commands/) explains every
option, with examples.

## Experiments

A harness on a k3s cluster runs [DeathStarBench Hotel Reservation](https://github.com/delimitrou/DeathStarBench),
[Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo) and the
[OpenTelemetry Demo](https://github.com/open-telemetry/opentelemetry-demo) under
open-loop `burst` and `ramp` load.

- [`RUNNING.md`](labs/research/experiment/RUNNING.md): the procedure, step by step
- [`SETUP.md`](labs/research/experiment/SETUP.md): the load, autoscaling and cluster configuration

```sh
cd labs/research/experiment
uv run run.py web --app hotel-reservation --prefix burst-1 --profile burst --probes relaxed
```

## Development

For local development setup and instructions, you can read [CONTRIBUTING.md](./CONTRIBUTING.md)

```sh
just build    
just test     
just lint     
just fmt      
```

The collector is Rust on both sides of the kernel boundary: the eBPF programs use
`aya-ebpf`, and userspace loads them and reads their maps with `aya`. No C or
libbpf is involved.

The eBPF crate needs nightly Rust and `bpf-linker` built against a matching LLVM;
the [Dockerfile](deploy/docker/Dockerfile) shows the setup. Userspace-only work
does not need it.

Enable the commit hooks once per clone: `git config core.hooksPath .githooks`.

## Community

Questions, bug reports, documentation and code are all welcome. Start with a
[good first issue](https://github.com/danielcristho/croft/labels/good%20first%20issue), or
[open an issue](https://github.com/danielcristho/croft/issues) to say what you tried and what happened.

- [Contributing](CONTRIBUTING.md)
- [Code of conduct](CODE_OF_CONDUCT.md)
- [Governance](GOVERNANCE.md) and [maintainers](MAINTAINERS.md)
- [Security policy](SECURITY.md)
- [Roadmap](ROADMAP.md)

## Citing croft

If you use croft in your research, please cite it. GitHub's **Cite this repository**
button gives the same entry from [CITATION.cff](CITATION.cff).

```bibtex
@software{croft,
  author  = {Pepuho, Daniel and Agit, David Ochieng'},
  title   = {Croft: Kubernetes autoscaling that reacts to eBPF kernel signals},
  url     = {https://github.com/danielcristho/croft},
  license = {Apache-2.0}
}
```

## License

Apache 2.0. See [LICENSE](LICENSE). The eBPF program is declared `Dual MIT/GPL`,
which the kernel requires for the helpers it calls.

The collector workspace started from [aya-template](https://github.com/aya-rs/aya-template)
(MIT); [collector/README.md](collector/README.md) keeps its notice.

---
title: Commands
description: Every croft command, with its usage, arguments, options, environment variables and examples.
sidebar:
  order: 1
tableOfContents:
  minHeadingLevel: 2
  maxHeadingLevel: 3
---

```text
croft <COMMAND> [OPTIONS]
```

| Command | Does | Needs |
|---|---|---|
| [`croft run`](#croft-run) | runs the collector on this host | root |
| [`croft top`](#croft-top) | shows the processes of the newest poll | read access to the dataset |
| [`croft stats`](#croft-stats) | summarizes datasets | read access to the dataset |
| [`croft profile`](#croft-profile) | prints a container's resource profile over a window, as JSON | read access to the dataset |
| [`croft deploy`](#croft-deploy) | starts the collector on Docker or Kubernetes | `docker` or `kubectl` |
| [`croft collect`](#croft-collect) | pulls each node's dataset from the DaemonSet | `kubectl` |
| [`croft scale`](#croft-scale) | sets a Deployment's replicas from its request rate | the Kubernetes API, and a network path to the collector pods |

## Common behavior

`croft --version` prints the version, and `croft <COMMAND> --help` prints a command's options.

An option given on the command line wins over its environment variable, and the variable wins over the default.

### Environment variables

#### `RUST_LOG`

Log level of every command: `error`, `warn`, `info`, `debug` or `trace`. Logs go to standard error.

- **Default:** `info`

#### `NO_COLOR`

Any value turns colors off, in the logs and in `croft top`.

- **Default:** unset

### Exit status

| Status | Meaning |
|---|---|
| `0` | the command finished, or `croft run` was stopped with Ctrl-C or SIGTERM |
| `1` | the command failed; the reason is on standard error |
| `2` | an unknown option, or a required one is missing |
| `130`, `143` | any other command was stopped with Ctrl-C or SIGTERM |

## croft run

Runs the collector on this host. It loads the eBPF programs, polls every 2 s and appends one row per process to the dataset, until Ctrl-C or SIGTERM.

By default it records only the processes that hold a GPU. `--watch` adds the processes of the cgroups you name.

```text
croft run [OPTIONS]
```

It needs root. It creates the dataset's directory when it is missing.

### Examples

Record every Kubernetes pod on the node, and serve the metrics `croft scale` reads:

```sh
sudo croft run --watch kubepods --metrics-addr 0.0.0.0:9464
```

Keep a week of segments, at most 2 GiB:

```sh
sudo croft run --watch kubepods --retain-days 7 --retain-bytes 2147483648
```

### Options

#### `--dataset <DATASET>`

The live dataset file, in JSON Lines. Closed segments are written beside it. See [Dataset](/reference/dataset/) for the row format.

- **Default:** `/var/lib/croft/croft-dataset.jsonl`
- **Environment variable:** `DATASET_PATH`

#### `--watch <WATCH>`

Comma-separated substrings. Every process in a cgroup whose path contains one of them is recorded, whether or not it holds a GPU. `kubepods` matches every Kubernetes pod.

- **Default:** empty, only processes that hold a GPU
- **Environment variable:** `WATCH_CGROUPS`

#### `--frameworks <FRAMEWORKS>`

Path to a JSON [framework catalog](/reference/frameworks/). It replaces the built-in one.

- **Default:** the built-in catalog
- **Environment variable:** `CROFT_FRAMEWORKS`

#### `--metrics-addr <METRICS_ADDR>`

Address and port to serve the latest poll on, at `http://ADDR/metrics`, in the Prometheus text format. [Configuration](/reference/configuration/#metrics) lists the metrics. `croft scale` needs this endpoint.

- **Default:** empty, no endpoint
- **Environment variable:** `CROFT_METRICS_ADDR`

#### `--rotate-secs <ROTATE_SECS>`

Age in seconds at which the live file is closed into a segment and compressed with zstd. `0` turns it off.

- **Default:** `3600`, one hour
- **Environment variable:** `CROFT_ROTATE_SECS`

#### `--rotate-bytes <ROTATE_BYTES>`

Size in bytes at which the live file is closed, if that comes before `--rotate-secs`. `0` turns it off.

- **Default:** `1073741824`, 1 GiB
- **Environment variable:** `CROFT_ROTATE_BYTES`

#### `--retain-days <RETAIN_DAYS>`

Deletes compressed segments last written more than this many days ago. `0` keeps them.

- **Default:** `30`
- **Environment variable:** `CROFT_RETAIN_DAYS`

#### `--retain-bytes <RETAIN_BYTES>`

Deletes the oldest compressed segments while all of them together exceed this many bytes. The live file does not count. `0` keeps them.

- **Default:** `10737418240`, 10 GiB
- **Environment variable:** `CROFT_RETAIN_BYTES`

## croft top

Shows the processes of the newest poll in a dataset, with the CPU, memory, throttling and busiest syscalls of each.

On a terminal it is a live view. The header stays in place while the rows scroll. When the output is piped, it prints a plain frame every interval.

![Terminal recording of croft top on a Kubernetes node, with the frontend process at the top of the table.](../../../../../assets/croft-top.gif)

```text
croft top [OPTIONS]
```

### Examples

```sh
croft top                                          # this host's dataset
croft top --once                                   # one frame, then exit
docker exec -it croft-collector croft top          # inside the collector's container
```

### Keys

| Key | Does |
|---|---|
| `↑` `↓`, `k` `j` | move one row |
| `PgUp` `PgDn`, `b` `f`, `Space` | move one page |
| `Home` `End`, `g` `G` | go to the first or last row |
| `q`, Ctrl-C | quit |

### Columns

| Column | Shows |
|---|---|
| `TGID` | process id on the host |
| `COMM` | process name |
| `CONTAINER` | first 12 digits of the container id |
| `WORKLOAD` | `gpu-onset`, `gpu-held` or `no-gpu` |
| `CPU` | cores in use |
| `CPU 60S` | CPU over the last minute, only in the live view |
| `RSS_MIB` | resident memory, in MiB |
| `THROT%` | share of the container's CPU periods that were throttled |
| `PSI%` | CPU pressure of the container, 10 s average |
| `TOP SYSCALLS/S` | the most frequent syscalls, per second |

### Options

#### `--dataset <DATASET>`

Dataset file to follow.

- **Default:** `/var/lib/croft/croft-dataset.jsonl`
- **Environment variable:** `DATASET_PATH`

#### `--interval <INTERVAL>`

Seconds between refreshes. The collector writes every 2 s, so a shorter interval shows nothing new.

- **Default:** `2`

#### `--once`

Prints one frame and exits.

- **Default:** off

## croft stats

Summarizes one or more datasets: files, size, rows, time span, and the number of rows per node, workload and label.

```text
croft stats [PATHS]...
```

### Examples

```sh
croft stats                          # this host's dataset
croft stats research/data/nodes      # what croft collect pulled from every node
```

One segment of one node prints:

```text
files       1
size        1.2 MiB
rows        25596 (0 unreadable)
span        1.0 h, newest row 762972s ago

node
  node-a                          25596

workload
  gpu-held                        10554
  gpu-onset                         246
  no-gpu                          14796

label
  unlabelled                      25596
```

### Arguments

#### `[PATHS]...`

Files or directories, any number of them. A file can be live (`.jsonl`) or a compressed segment (`.jsonl.zst`). In a directory, croft reads the dataset files in it and those one level below, in the directory of each node.

- **Default:** `/var/lib/croft/croft-dataset.jsonl`
- **Environment variable:** `DATASET_PATH`

## croft profile

Prints what a container used over a time window, as JSON. It is meant for deciding what to request for the next run of the same job.

```text
croft profile [OPTIONS] <CONTAINER>
```

It fails when no row matches the container in the window.

### Examples

```sh
croft profile 7361b216d179 \
  --dataset research/data/nodes \
  --from-ms 1796641714000 \
  --to-ms 1796645312000
```

The output is a list with one entry per matching container, shortened here:

```json
[
  {
    "container_id": "7361b216d179…",
    "nodes": ["node-a"],
    "from_ms": 1796641714000,
    "to_ms": 1796645312000,
    "polls": 1800,
    "processes": 1801,
    "cpu_cores": { "mean": 0.0030, "p95": 0.0040, "max": 0.0046 },
    "memory_bytes": { "mean": 62304936.4, "p95": 63049728.0, "max": 63815680.0 },
    "gpu_share": 0.0,
    "throttled_fraction": { "mean": 0.0, "p95": 0.0, "max": 0.0 },
    "cpu_pressure": { "mean": 0.0, "p95": 0.0, "max": 0.0 }
  }
]
```

### Output

| Field | Meaning |
|---|---|
| `nodes` | nodes whose datasets hold the container |
| `from_ms`, `to_ms` | first and last poll found, rounded down to 2 s |
| `polls` | number of polls found |
| `processes` | number of different processes seen |
| `cpu_cores` | cores in use; the sum over processes where the cgroup was not read |
| `memory_bytes` | container memory; the sum of RSS where the cgroup was not read |
| `gpu_share` | fraction of polls in which a process held a GPU |
| `throttled_fraction` | fraction of CPU periods that were throttled, or `null` |
| `cpu_pressure` | CPU pressure, 10 s average in percent, or `null` |

### Arguments

#### `<CONTAINER>`

Container id, or a prefix of at least 4 hex digits. A prefix that matches several containers prints each of them.

- **Required**

### Options

#### `--dataset <PATHS>...`

Files or directories, read as in [`croft stats`](#paths). Put it after the container id, since it takes every value that follows it.

- **Default:** `/var/lib/croft/croft-dataset.jsonl`
- **Environment variable:** `DATASET_PATH`

#### `--from-ms <FROM_MS>`

Start of the window, as a Unix time in milliseconds. Rows at that time are kept.

- **Default:** the first row

#### `--to-ms <TO_MS>`

End of the window, as a Unix time in milliseconds. Rows at that time are kept.

- **Default:** the last row

## croft deploy

Starts the collector in a container, on this Docker host or on every node of a Kubernetes cluster.

```text
croft deploy [OPTIONS] <PLATFORM>
```

It calls `docker run`, or `kubectl apply` with the manifest in `deploy/kubernetes/collector.yaml`. On a cluster, the [Helm chart](/guides/kubernetes/) is the simpler way to install a released version.

### Examples

Read the command before running it:

```sh
croft deploy docker --watch kubepods --dry-run
```

```text
docker run -d --name croft-collector --restart unless-stopped --privileged --pid=host --cgroupns=host -v /sys/kernel/tracing:/sys/kernel/tracing:ro -v /var/lib/croft:/data -e WATCH_CGROUPS=kubepods croft-collector
```

Deploy an image of your own on Kubernetes:

```sh
croft deploy kubernetes --image registry.example/croft:v2
```

### Arguments

#### `<PLATFORM>`

Where to start the collector.

- **Required**
- **Values:** `docker`, `kubernetes`

### Options

#### `--image <IMAGE>`

Collector image. The defaults are names of local builds, so build the image first or name one the host can pull.

- **Default:** `croft-collector` on Docker, `croft-collector:dev` on Kubernetes

#### `--watch <WATCH>`

Value of `WATCH_CGROUPS` in the container, as [`croft run --watch`](#--watch-watch).

- **Default:** none on Docker, `kubepods` on Kubernetes

#### `--dry-run`

Prints the `docker run` command or the manifest, and changes nothing.

- **Default:** off

## croft collect

Copies the dataset of every collector pod to this machine, into `<OUT>/<node>/`.

It uses `kubectl exec` with your current context and finds the pods by the label `app=croft-collector`. Run it again to fetch only what was added since. A live file that is smaller than the local copy was rotated, so it is copied from the start. A segment still being compressed waits for the next run.

```text
croft collect [OPTIONS]
```

When a node fails, the others are still copied, and the command exits with status 1.

### Examples

```sh
croft collect --out research/data/nodes
croft stats research/data/nodes
```

### Options

#### `--namespace <NAMESPACE>`

Namespace of the collector DaemonSet.

- **Default:** `croft`

#### `--out <OUT>`

Directory that receives one directory per node. It is created when missing.

- **Default:** `.`, the current directory

#### `--remote <REMOTE>`

Path of the live dataset inside the collector pods. Its segments are read from the same directory.

- **Default:** `/data/croft-dataset.jsonl`

## croft scale

Sets the replicas of one Deployment from the request rate its pods receive. It runs until it is stopped.

![Terminal recording of a croft scale dry run: the rate rises from about 5 to 24 requests per second, and croft logs scale up from 1 to 2.](../../../../../assets/croft-scale.gif)

```text
croft scale [OPTIONS] --namespace <NAMESPACE> --deployment <DEPLOYMENT>
            --calls-per-request <CALLS_PER_REQUEST> --cpu-per-request-ms <CPU_PER_REQUEST_MS>
```

Each poll it reads `/metrics` from every collector pod, and computes:

```text
request rate = rate of --syscall in the Deployment's pods ÷ --calls-per-request
replicas     = request rate × CPU per request ÷ (CPU request × --target), rounded up
```

The CPU request is the one of the pod's first container. The result stays between 1 and `--max-replicas`. [Model](/research/model/) explains the rule.

:::caution
Remove the Deployment's HPA before running without `--dry-run`. Two autoscalers on one Deployment undo each other's decisions.
:::

### Requirements

- Collectors that serve `/metrics` and watch the Deployment's pods, as the Helm chart and the manifest set up.
- A CPU request on the Deployment's first container.
- The Kubernetes API. In a pod, croft uses the API server with the pod's ServiceAccount, which needs `get` and `list` on pods, `get` on deployments and `patch` on `deployments/scale`. Outside a cluster, run `kubectl proxy`.
- A network path to the collector pods' IP addresses. Pod addresses are usually not reachable from outside the cluster, so run it on a node or in a pod. When no collector answers, the rate reads 0 and nothing is scaled. `RUST_LOG=debug` shows the failed requests.

In a cluster, `deploy/kubernetes/scaler.yaml` runs it with a ServiceAccount of its own, one per Deployment.

### Examples

Watch the decisions without changing anything:

```sh
kubectl proxy --port=8001 &
croft scale \
  --namespace hotel-res \
  --deployment frontend \
  --syscall write \
  --calls-per-request 11.8 \
  --cpu-per-request-ms 6.18 \
  --dry-run
```

Print the rate and the need of every poll:

```sh
RUST_LOG=debug croft scale …
```

Limit growth to the HPA's default scale-up policy, the larger of 4 pods or 100% per 15 s:

```sh
croft scale … --max-step-up 4 --max-step-up-percent 100 --step-up-period 15
```

### Target options

#### `--namespace <NAMESPACE>`

Namespace of the Deployment to scale.

- **Required**

#### `--deployment <DEPLOYMENT>`

Name of the Deployment to scale.

- **Required**

### Calibration options

These describe the application. Measure them before the first run, as the [deployment guide](https://github.com/danielcristho/croft/blob/main/deploy/README.md#112-measure-the-three-numbers) shows.

#### `--syscall <SYSCALL>`

The syscall that is counted, as named in the dataset.

- **Default:** `sendto`

#### `--calls-per-request <CALLS_PER_REQUEST>`

How many calls of that syscall one request makes.

- **Required**

#### `--cpu-per-request-ms <CPU_PER_REQUEST_MS>`

CPU time one request costs, in milliseconds.

- **Required**

### Scaling options

#### `--target <TARGET>`

CPU utilization to aim for in each replica, as a fraction of the CPU request.

- **Default:** `0.7`

#### `--max-replicas <MAX_REPLICAS>`

The most replicas it will ask for.

- **Default:** `10`

#### `--confirm-polls <CONFIRM_POLLS>`

How many polls in a row must ask for more replicas before it scales up. A higher value ignores short spikes and reacts later.

- **Default:** `2`

#### `--interval <INTERVAL>`

Seconds between polls.

- **Default:** `2`

#### `--scale-down-window <SCALE_DOWN_WINDOW>`

Seconds of history to consider before scaling down, as the HPA's stabilization window. It lowers the replicas to the highest need seen in the whole window. The window starts over when a collector does not answer.

- **Default:** `300`

#### `--max-step-up <MAX_STEP_UP>`

Pods a scale-up may add within `--step-up-period`. `0` sets no limit, and then `--max-step-up-percent` has no effect.

- **Default:** `0`

#### `--max-step-up-percent <MAX_STEP_UP_PERCENT>`

Percent a scale-up may add within the period. The larger of this and `--max-step-up` applies.

- **Default:** `100`

#### `--step-up-period <STEP_UP_PERIOD>`

Length of the scale-up period, in seconds.

- **Default:** `15`

#### `--dry-run`

Logs the decisions without changing the replicas. A repeated decision is logged once, until the need matches the replicas again.

- **Default:** off

### Connection options

#### `--api <API>`

Address of a Kubernetes API that needs no credentials, such as the one `kubectl proxy` serves. croft sends no token to an address given here. Outside a cluster, every poll logs `Connection refused` until `kubectl proxy` runs.

- **Default:** in a pod, the API server with the pod's ServiceAccount; elsewhere `http://127.0.0.1:8001`

#### `--collectors-namespace <COLLECTORS_NAMESPACE>`

Namespace of the collector DaemonSet.

- **Default:** `croft`

#### `--collectors-selector <COLLECTORS_SELECTOR>`

Label selector of the collector pods.

- **Default:** `app=croft-collector`

#### `--metrics-port <METRICS_PORT>`

Port on which the collectors serve `/metrics`.

- **Default:** `9464`

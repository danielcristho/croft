"""Range queries for the resource and replica series a web run records next to its load."""

import csv
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import NamedTuple

from . import kube
from .apps import App

# Consts
PROMETHEUS = os.environ.get("PROM_HOST", "http://prometheus.127.0.0.1.sslip.io:30080")
STEP_S = 5
# How long the lab's Prometheus keeps samples (kube-prometheus-stack default); older runs cannot be exported again.
RETENTION_S = 10 * 24 * 3600
# rate needs at least two samples per window; cAdvisor is scraped every 10 s, so 30 s drops pods at random.
WINDOW = "1m"
# The collector is scraped every 5 s, so 15 s holds three samples and keeps the signal's timing.
SIGNAL_WINDOW = "15s"


class Signal(NamedTuple):
    """A collector series: its labels beyond the container, whether it is a counter, whether its zeros are kept, and
    how a service's pods combine."""

    metric: str
    labels: tuple[str, ...] = ()
    counter: bool = False
    # A queue at 0 is a reading, nothing waiting, which a lead-time baseline needs; other series drop zeros to stay small.
    keep_zero: bool = False
    # Rates, cores and queue lengths add up over pods; a cgroup ratio is each container's own, so its max says whether
    # any pod falls behind, where a sum would grow with the replica count.
    aggregate: str = "sum"


SIGNALS = {
    "syscall_rate": Signal("croft_container_syscall_rate", ("syscall",)),
    "syscall_bytes_s": Signal("croft_container_syscall_bytes_total", ("syscall",), counter=True),
    "socket_io_s": Signal("croft_container_socket_io_total", ("direction",), counter=True),
    "connects_s": Signal("croft_container_connects_total", ("address", "port"), counter=True),
    "cpu_cores": Signal("croft_container_cpu_cores"),
    "runqueue_wait": Signal("croft_container_runqueue_wait"),
    "inflight_requests": Signal("croft_container_inflight_requests", keep_zero=True),
    "accept_queue": Signal("croft_container_accept_queue", keep_zero=True),
    "cpu_pressure_avg10": Signal("croft_container_cpu_pressure_avg10", aggregate="max"),
    # From the container's cgroup cpu.stat; services.csv's column of the same name comes from cAdvisor.
    "cpu_throttled_fraction": Signal("croft_container_cpu_throttled_fraction", aggregate="max"),
}
SERVICE_COLUMNS = ["cpu_cores", "cpu_throttled_fraction", "memory_bytes", "restarts", "replicas", "ready_replicas"]


def queries(namespace: str, deployment: str) -> dict[str, str]:
    pods = f'namespace="{namespace}",pod=~"{deployment}-.*"'
    # The linkerd-proxy sidecar is left out, so CPU and throttling stay the application's own.
    containers = f'{pods},container!="",container!="POD",container!="linkerd-proxy"'
    return {
        "cpu_cores": f"sum(rate(container_cpu_usage_seconds_total{{{containers}}}[{WINDOW}]))",
        "memory_bytes": f"sum(container_memory_working_set_bytes{{{containers}}})",
        "network_rx_bytes_s": f"sum(rate(container_network_receive_bytes_total{{{pods}}}[{WINDOW}]))",
        "network_tx_bytes_s": f"sum(rate(container_network_transmit_bytes_total{{{pods}}}[{WINDOW}]))",
        # kube-prometheus-stack drops cfs_throttled_seconds_total; the share of throttled periods survives.
        "cpu_throttled_fraction": (
            f"sum(rate(container_cpu_cfs_throttled_periods_total{{{containers}}}[{WINDOW}]))"
            f" / sum(rate(container_cpu_cfs_periods_total{{{containers}}}[{WINDOW}]))"
        ),
        "restarts": f"sum(kube_pod_container_status_restarts_total{{{pods}}})",
        "replicas": f'kube_deployment_status_replicas{{namespace="{namespace}",deployment="{deployment}"}}',
        "ready_replicas": f'kube_deployment_status_replicas_available{{namespace="{namespace}",deployment="{deployment}"}}',
        "desired_replicas": f'kube_horizontalpodautoscaler_status_desired_replicas{{namespace="{namespace}"}}',
    }


# pod_regex matches a Deployment's own pods, <deployment>-<replica set hash>-<5 characters>, and not those of a
# Deployment whose name only starts the same, such as otel-demo's frontend-proxy. PromQL anchors the regex.
def pod_regex(deployment: str) -> str:
    return f"{deployment}-[a-z0-9]+-[a-z0-9]{{5}}"


# pod_times reads when each of a Deployment's pods was created and first Ready, in epoch ms, from kube-state-metrics.
# Unlike the API server, Prometheus still holds the pods a scale-down deleted before the run ended.
def pod_times(namespace: str, deployment: str, start_s: int, end_s: int) -> dict[str, dict[str, int]]:
    labels = f'namespace="{namespace}",pod=~"{pod_regex(deployment)}"'
    times: dict[str, dict[str, int]] = {}
    for metric, key in (("kube_pod_created", "created_ms"), ("kube_pod_status_ready_time", "ready_ms")):
        for stream in query_range(f"{metric}{{{labels}}}", start_s, end_s):
            values = [float(value) for _, value in stream["values"] if value != "NaN"]
            if values:
                times.setdefault(stream["metric"]["pod"], {})[key] = int(min(values) * 1000)
    return times


# pod_containers reads each of a Deployment's pods' node and container ids from kube-state-metrics, deleted pods too.
def pod_containers(namespace: str, deployment: str, start_s: int, end_s: int) -> dict[str, dict]:
    labels = f'namespace="{namespace}",pod=~"{pod_regex(deployment)}"'
    found: dict[str, dict] = {}
    for stream in query_range(f"kube_pod_info{{{labels}}}", start_s, end_s):
        found.setdefault(stream["metric"]["pod"], {"node": None, "container_ids": []})["node"] = stream["metric"].get("node")
    for stream in query_range(f"kube_pod_container_info{{{labels}}}", start_s, end_s):
        # The label reads containerd://<id>, as the pod status does; kube.container_id keeps the id alone.
        container_id = stream["metric"].get("container_id", "").partition("://")[2]
        if container_id:
            pod = found.setdefault(stream["metric"]["pod"], {"node": None, "container_ids": []})
            if container_id not in pod["container_ids"]:
                pod["container_ids"].append(container_id)
    return found


def query_range(query: str, start_s: int, end_s: int) -> list[dict]:
    params = urllib.parse.urlencode({"query": query, "start": start_s, "end": end_s, "step": STEP_S})
    with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/query_range?{params}", timeout=30) as response:
        return json.load(response)["data"]["result"]


def query(expression: str, time_s: int) -> list[dict]:
    params = urllib.parse.urlencode({"query": expression, "time": time_s})
    with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/query?{params}", timeout=30) as response:
        return json.load(response)["data"]["result"]


# value sums an instant query's vector at a time; None when it returns no stream.
def value(expression: str, time_s: int) -> float | None:
    result = query(expression, time_s)
    return sum(float(stream["value"][1]) for stream in result) if result else None


def series(query: str, start_s: int, end_s: int) -> dict[int, float]:
    """One value per timestamp, summed over every stream the query returns."""
    return series_by(query, (), start_s, end_s).get((), {})


def series_by(query: str, labels: tuple[str, ...], start_s: int, end_s: int) -> dict[tuple[str, ...], dict[int, float]]:
    """Values per timestamp for each combination of labels, summed over the streams sharing it; NaN samples are dropped."""
    streams: dict[tuple[str, ...], dict[int, float]] = {}
    for stream in query_range(query, start_s, end_s):
        values = streams.setdefault(tuple(stream["metric"].get(label, "") for label in labels), {})
        for timestamp, value in stream["values"]:
            if value != "NaN":
                values[int(timestamp)] = values.get(int(timestamp), 0.0) + float(value)
    return streams


def export(path: Path, namespace: str, deployment: str, start_s: int, end_s: int) -> None:
    columns = {name: series(query, start_s, end_s) for name, query in queries(namespace, deployment).items()}
    timestamps = sorted(set().union(*columns.values()))
    with path.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["unix_s", *columns])
        for timestamp in timestamps:
            writer.writerow([timestamp, *(columns[name].get(timestamp, "") for name in columns)])


# signal_query joins on container_id because a collector series names the collector's pod. Zeros are dropped unless
# keep_zero, and the linkerd-proxy sidecar stays out, as in queries.
def signal_query(namespace: str, metric: str, labels: tuple[str, ...], counter: bool, keep_zero: bool = False,
                 aggregate: str = "sum") -> str:
    source = f"rate({metric}[{SIGNAL_WINDOW}])" if counter else metric
    # A container not yet started or already gone has an empty container_id; two of them break the join.
    pods = f'kube_pod_container_info{{namespace="{namespace}",container!="linkerd-proxy",container_id!=""}}'
    ids = f'label_replace({pods}, "container_id", "$1", "container_id", ".*://(.+)")'
    joined = f"{source} * on (container_id) group_left (pod) {ids}"
    by = ", ".join(("service", *labels))
    combined = f'{aggregate} by ({by}) (label_replace({joined}, "service", "$1", "pod", "(.+)-[^-]+-[^-]+"))'
    return combined if keep_zero else f"{combined} > 0"


def signal_rows(namespace: str, start_s: int, end_s: int) -> list[tuple]:
    rows = []
    for name, signal in SIGNALS.items():
        query = signal_query(namespace, signal.metric, signal.labels, signal.counter, signal.keep_zero, signal.aggregate)
        for (service, *key), values in series_by(query, ("service", *signal.labels), start_s, end_s).items():
            rows.extend((timestamp, service, name, ":".join(key), value) for timestamp, value in values.items())
    return sorted(rows)


def write_signals(path: Path, rows: list[tuple]) -> None:
    with path.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["unix_s", "service", "signal", "key", "value"])
        writer.writerows(rows)


# export_signals records the collector's series for every service, in long form since their labels differ.
def export_signals(path: Path, namespace: str, start_s: int, end_s: int) -> None:
    write_signals(path, signal_rows(namespace, start_s, end_s))


# replace_signals exports a finished run's signals.csv again, and keeps the file the run wrote unless the new export
# covers the run's Deployment and at least as many timestamps: near Prometheus' retention it comes back partly empty.
def replace_signals(path: Path, namespace: str, deployment: str, start_s: int, end_s: int) -> bool:
    rows = signal_rows(namespace, start_s, end_s)
    old = set()
    if path.is_file():
        with path.open(newline="") as f:
            old = {row["unix_s"] for row in csv.DictReader(f)}
    if not any(row[1] == deployment for row in rows) or len({str(row[0]) for row in rows}) < len(old):
        return False
    tmp = path.with_name(path.name + ".tmp")
    write_signals(tmp, rows)
    tmp.replace(path)
    return True


# export_services records every deployment of the namespace with its role and language from apps.json, so a bottleneck
# moving off the frontend shows. A deployment apps.json does not list gets empty labels.
def export_services(path: Path, app: App, start_s: int, end_s: int) -> None:
    deployments = sorted(item["metadata"]["name"] for item in kube.get("deployments", app.namespace)["items"])
    with path.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["unix_s", "service", "role", "language", *SERVICE_COLUMNS])
        for deployment in deployments:
            service = app.services.get(deployment)
            labels = (service.role, service.language) if service else ("", "")
            found = queries(app.namespace, deployment)
            columns = {name: series(found[name], start_s, end_s) for name in SERVICE_COLUMNS}
            for timestamp in sorted(set().union(*columns.values())):
                writer.writerow([timestamp, deployment, *labels, *(columns[name].get(timestamp, "") for name in SERVICE_COLUMNS)])

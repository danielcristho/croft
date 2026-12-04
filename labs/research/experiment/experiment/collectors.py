"""The collector on one node for the overhead runs (#71): the current DaemonSet, an older image beside it, or none."""

import copy
import json
import time

from . import kube
from .scaler import COLLECTORS, NAMESPACE

# Consts
ARMS = ("current", "old", "none")
LABEL = "croft-overhead"
OLD = f"{COLLECTORS}-old"
# The old collector writes its own dataset, so its records never mix with the current collector's on the node.
OLD_DATASET = "/data/croft-dataset-old.jsonl"
SWITCH_TIMEOUT_S = 180
POLL_S = 3
# A collector just started attaches its probes and reads /proc before it costs what it costs at steady state.
SETTLE_S = 30


# affinity keeps a DaemonSet's pods on the nodes whose overhead label matches the expression.
def affinity(expression: dict) -> dict:
    return {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {
        "nodeSelectorTerms": [{"matchExpressions": [{"key": LABEL, **expression}]}]}}}


# old_daemonset copies the current DaemonSet under its own name and labels, with the old image, onto the old arm's node.
def old_daemonset(current: dict, image: str) -> dict:
    spec = copy.deepcopy(current["spec"])
    labels = {"app": OLD}
    spec["selector"] = {"matchLabels": labels}
    spec["template"]["metadata"]["labels"] = labels
    pod = spec["template"]["spec"]
    pod["affinity"] = affinity({"operator": "In", "values": ["old"]})
    container = pod["containers"][0]
    container["image"] = image
    env = [var for var in container.get("env", []) if var["name"] != "DATASET_PATH"]
    container["env"] = [*env, {"name": "DATASET_PATH", "value": OLD_DATASET}]
    return {"apiVersion": "apps/v1", "kind": "DaemonSet",
            "metadata": {"name": OLD, "namespace": NAMESPACE, "labels": labels}, "spec": spec}


# node_arm reads which arm the collector pods on a node show; None while one starts, stops or is not Ready.
def node_arm(pods: list[dict]) -> str | None:
    if not pods:
        return "none"
    if len(pods) > 1:
        return None
    pod = pods[0]
    ready = any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"].get("conditions", []))
    if pod["metadata"].get("deletionTimestamp") or not ready:
        return None
    return {COLLECTORS: "current", OLD: "old"}.get(pod["metadata"]["labels"].get("app"))


# node_pods lists the collector pods on a node. croft scale runs in the same namespace, so the label selector keeps a
# scaler pod from reading as a second collector.
def node_pods(node: str) -> list[dict]:
    return kube.get("pods", NAMESPACE, "-l", f"app in ({COLLECTORS},{OLD})", "--field-selector", f"spec.nodeName={node}")["items"]


# on_node records the collector a run ran beside: its image and the digest the node runs; None without a collector.
def on_node(node: str) -> dict | None:
    pods = node_pods(node)
    if not pods:
        return None
    status = pods[0]["status"]["containerStatuses"][0]
    return {"daemonset": pods[0]["metadata"]["labels"]["app"], "image": status["image"], "image_id": status.get("imageID")}


def rollout(name: str) -> None:
    kube.kubectl("rollout", "status", f"daemonset/{name}", "-n", NAMESPACE, "--timeout=300s")


# prepare keeps the current DaemonSet off a labelled node and deploys the old image beside it. Both roll every node once.
def prepare(old_image: str) -> None:
    current = kube.get("daemonset", NAMESPACE, COLLECTORS)
    if current["spec"]["template"]["spec"].get("affinity"):
        raise SystemExit(f"{COLLECTORS} has an affinity of its own; the overhead runs would replace it")
    patch = {"spec": {"template": {"spec": {"affinity": affinity({"operator": "DoesNotExist"})}}}}
    kube.kubectl("patch", f"daemonset/{COLLECTORS}", "-n", NAMESPACE, "--type=merge", "-p", json.dumps(patch))
    rollout(COLLECTORS)
    kube.apply(json.dumps(old_daemonset(current, old_image)))


# switch labels the node for the arm and waits until its collector pods show it, then for the collector to settle.
def switch(node: str, arm: str) -> None:
    label = f"{LABEL}-" if arm == "current" else f"{LABEL}={arm}"
    kube.kubectl("label", "node", node, label, "--overwrite")
    deadline = time.monotonic() + SWITCH_TIMEOUT_S
    while node_arm(node_pods(node)) != arm:
        if time.monotonic() > deadline:
            raise SystemExit(f"the collector on {node} did not reach the {arm} arm within {SWITCH_TIMEOUT_S} s")
        time.sleep(POLL_S)
    time.sleep(SETTLE_S)


# restore puts the node and the current DaemonSet back as prepare found them and removes the old DaemonSet.
def restore(node: str) -> None:
    kube.kubectl("label", "node", node, f"{LABEL}-")
    kube.kubectl("delete", "daemonset", OLD, "-n", NAMESPACE, "--ignore-not-found")
    if kube.get("daemonset", NAMESPACE, COLLECTORS)["spec"]["template"]["spec"].get("affinity") == affinity({"operator": "DoesNotExist"}):
        patch = [{"op": "remove", "path": "/spec/template/spec/affinity"}]
        kube.kubectl("patch", f"daemonset/{COLLECTORS}", "-n", NAMESPACE, "--type=json", "-p", json.dumps(patch))
        rollout(COLLECTORS)

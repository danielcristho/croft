"""collectors without a cluster: the old DaemonSet beside the current one, and which arm a node's pods show."""

import unittest

from experiment import collectors

CURRENT = {"metadata": {"name": "croft-collector", "resourceVersion": "7", "uid": "u"}, "spec": {
    "selector": {"matchLabels": {"app": "croft-collector"}},
    "template": {"metadata": {"labels": {"app": "croft-collector"}}, "spec": {"containers": [{
        "name": "collector", "image": "croft-collector:operands",
        "env": [{"name": "DATASET_PATH", "value": "/data/croft-dataset.jsonl"}, {"name": "RUST_LOG", "value": "info"}]}]}}}}


def pod(app: str, ready: bool = True, deleting: bool = False) -> dict:
    metadata = {"labels": {"app": app}, **({"deletionTimestamp": "2026-11-29T00:00:00Z"} if deleting else {})}
    return {"metadata": metadata, "status": {"conditions": [{"type": "Ready", "status": "True" if ready else "False"}]}}


class OldDaemonSetTest(unittest.TestCase):
    def test_runs_the_old_image_under_its_own_name_on_the_old_arms_node(self) -> None:
        old = collectors.old_daemonset(CURRENT, "croft-collector:pre52")
        self.assertEqual(old["metadata"], {"name": "croft-collector-old", "namespace": "croft", "labels": {"app": "croft-collector-old"}})
        self.assertEqual(old["spec"]["selector"], {"matchLabels": {"app": "croft-collector-old"}})
        self.assertEqual(old["spec"]["template"]["metadata"]["labels"], {"app": "croft-collector-old"})
        pod_spec = old["spec"]["template"]["spec"]
        self.assertEqual(pod_spec["containers"][0]["image"], "croft-collector:pre52")
        term = pod_spec["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"][0]
        self.assertEqual(term["matchExpressions"], [{"key": "croft-overhead", "operator": "In", "values": ["old"]}])

    def test_writes_its_own_dataset_and_leaves_the_current_daemonset_alone(self) -> None:
        old = collectors.old_daemonset(CURRENT, "croft-collector:pre52")
        env = old["spec"]["template"]["spec"]["containers"][0]["env"]
        self.assertEqual([v["value"] for v in env if v["name"] == "DATASET_PATH"], ["/data/croft-dataset-old.jsonl"])
        self.assertIn({"name": "RUST_LOG", "value": "info"}, env)
        self.assertEqual(CURRENT["spec"]["template"]["spec"]["containers"][0]["image"], "croft-collector:operands")
        self.assertNotIn("affinity", CURRENT["spec"]["template"]["spec"])


class NodeArmTest(unittest.TestCase):
    def test_reads_the_arm_of_one_ready_pod_or_of_none(self) -> None:
        self.assertEqual(collectors.node_arm([pod("croft-collector")]), "current")
        self.assertEqual(collectors.node_arm([pod("croft-collector-old")]), "old")
        self.assertEqual(collectors.node_arm([]), "none")

    def test_a_node_between_arms_shows_none_of_them(self) -> None:
        self.assertIsNone(collectors.node_arm([pod("croft-collector", deleting=True)]))
        self.assertIsNone(collectors.node_arm([pod("croft-collector-old", ready=False)]))
        self.assertIsNone(collectors.node_arm([pod("croft-collector", deleting=True), pod("croft-collector-old")]))


if __name__ == "__main__":
    unittest.main()

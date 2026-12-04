"""Probe changes per container: only the probes a container has are loosened or removed."""

import unittest

from experiment import web


class ProbePatchTest(unittest.TestCase):
    def test_relaxed_loosens_the_frontends_readiness_and_drops_nothing_else(self) -> None:
        frontend = {"name": "frontend", "readinessProbe": {"httpGet": {"path": "/", "port": 5000}}}
        self.assertEqual(web.probe_patch(frontend, "relaxed"), {"readinessProbe": {"timeoutSeconds": 10, "failureThreshold": 6}})

    def test_a_container_without_probes_gets_no_patch(self) -> None:
        # hotel's rate service, scaled beside the frontend with --also-scale rate.
        self.assertEqual(web.probe_patch({"name": "rate"}, "relaxed"), {})
        self.assertEqual(web.probe_patch({"name": "rate"}, "none"), {})

    def test_none_removes_the_probes_a_container_has(self) -> None:
        container = {"name": "frontend", "livenessProbe": {}, "readinessProbe": {}}
        self.assertEqual(web.probe_patch(container, "none"), {"livenessProbe": None, "readinessProbe": None})

    def test_default_changes_nothing(self) -> None:
        self.assertEqual(web.probe_patch({"name": "frontend", "readinessProbe": {}}, "default"), {})


if __name__ == "__main__":
    unittest.main()

"""overhead without a cluster: interleaved arms, the measured window, the CPU queries and the summary per arm."""

import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from experiment import overhead, rps
from experiment.apps import APPS


def workload(path: Path, seconds: int, rps_level: int, start: int = 1000) -> None:
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(rps.COLUMNS)
        for s in range(seconds):
            writer.writerow([start + s, s, rps_level, rps_level, rps_level, 0, rps_level, 5, 9, 0])


def level(cpu_ms: float, node: float | None = 0.5, saturated: str | None = None) -> dict:
    return {"cpu_ms_per_request": cpu_ms, "node_cores": node, "saturated": saturated}


def record(app: str, arm: str, rep: int, levels: dict) -> dict:
    return {"run_id": overhead.run_id("ov", app, arm, rep), "app": app, "arm": arm, "rep": rep, "levels": levels}


class ScheduleTest(unittest.TestCase):
    def test_interleaves_the_arms(self) -> None:
        self.assertEqual(overhead.schedule(["current", "old", "none"], 2),
                         [(1, "current"), (1, "old"), (1, "none"), (2, "current"), (2, "old"), (2, "none")])


class WindowTest(unittest.TestCase):
    def test_starts_after_the_settle_time_and_ends_past_the_last_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "10rps.csv"
            workload(path, 120, 10)
            self.assertEqual(overhead.window(path), (1020, 1120))


class QueryTest(unittest.TestCase):
    def test_container_cpu_comes_from_cadvisor_for_the_apps_own_pods(self) -> None:
        app = APPS["otel-demo"]
        query = overhead.container_cores(app, 100)
        self.assertIn("increase(container_cpu_usage_seconds_total{", query)
        self.assertIn(f'container="{app.container}"', query)
        self.assertIn(f'namespace="{app.namespace}"', query)
        self.assertTrue(query.endswith("[100s])) / 100"))

    def test_node_cpu_joins_node_exporter_on_the_nodename(self) -> None:
        query = overhead.node_cores("node-a", 100)
        self.assertIn('node_cpu_seconds_total{mode!~"idle|iowait|steal"}[100s]', query)
        self.assertIn('group_left node_uname_info{nodename="node-a"}', query)


class MeasureTest(unittest.TestCase):
    def test_cpu_per_answered_request_over_the_window(self) -> None:
        def load(host, endpoints, profile, path) -> None:
            workload(path, profile.duration_s, int(profile.rps))

        values = {"container": 0.184, "node": 1.2}
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(overhead.rps, "run", load), \
                mock.patch.object(overhead.prometheus, "value", lambda q, t: values["node" if "node_cpu" in q else "container"]):
            result = overhead.measure(APPS["otel-demo"], "node-a", 10, 120, Path(directory) / "10rps.csv", 0.3)
        self.assertEqual(result["window_s"], 100)
        self.assertEqual(result["answered_rps"], 10.0)
        self.assertEqual(result["cpu_ms_per_request"], 18.4)
        self.assertEqual(result["node_cores"], 1.2)
        # 0.184 of a 0.3 core limit is 61%, below the 85% check.
        self.assertIsNone(result["saturated"])


class TableTest(unittest.TestCase):
    def test_groups_by_app_level_and_arm_and_leaves_out_saturated_levels(self) -> None:
        runs = [
            record("otel-demo", "current", 1, {"10": level(18.0), "15": level(16.0, saturated="CPU at 90%")}),
            record("otel-demo", "current", 2, {"10": level(19.0), "15": level(17.0)}),
            record("otel-demo", "none", 1, {"10": level(8.0, node=None)}),
        ]
        rows = overhead.table(runs)
        self.assertEqual(rows[("otel-demo", 10, "current")]["cpu_ms_per_request"],
                         {"n": 2, "mean": 18.5, "sd": 0.707, "min": 18.0, "max": 19.0})
        self.assertEqual(rows[("otel-demo", 15, "current")]["cpu_ms_per_request"]["n"], 1)
        self.assertNotIn("node_cores", rows[("otel-demo", 10, "none")])

    def test_summary_prints_each_arm_against_no_collector(self) -> None:
        runs = [record("otel-demo", "current", 1, {"10": level(18.0)}), record("otel-demo", "none", 1, {"10": level(8.0)}),
                record("other", "none", 1, {"10": level(1.0)})]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runs.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in runs))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                overhead.summary("ov-otel-demo", path)
            self.assertEqual(overhead.recorded(path), {r["run_id"] for r in runs})
        lines = [line for line in out.getvalue().splitlines() if line.strip().startswith("otel-demo")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].split()[2] == "current" and lines[0].endswith("+10.00"))
        self.assertTrue(lines[1].split()[2] == "none" and lines[1].endswith("-"))


if __name__ == "__main__":
    unittest.main()

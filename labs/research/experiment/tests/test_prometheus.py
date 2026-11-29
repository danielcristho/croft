"""prometheus without a cluster: the collector gauges signals.csv records and which of them keep their zeros."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from experiment import prometheus

GAUGES = {
    "inflight_requests": "croft_container_inflight_requests",
    "accept_queue": "croft_container_accept_queue",
    "cpu_pressure_avg10": "croft_container_cpu_pressure_avg10",
    "cpu_throttled_fraction": "croft_container_cpu_throttled_fraction",
}


class SignalsTest(unittest.TestCase):
    def test_the_queue_pressure_and_throttling_gauges_are_exported(self) -> None:
        for name, metric in GAUGES.items():
            signal = prometheus.SIGNALS[name]
            self.assertEqual((signal.metric, signal.labels, signal.counter), (metric, (), False))
            query = prometheus.signal_query("hotel-res", signal.metric, signal.labels, signal.counter, aggregate=signal.aggregate)
            self.assertTrue(query.startswith(f"{signal.aggregate} by (service) (label_replace({metric} * on (container_id)"))
            self.assertNotIn("rate(", query)

    def test_the_cgroup_ratios_take_the_max_over_pods(self) -> None:
        maxed = {name for name, signal in prometheus.SIGNALS.items() if signal.aggregate == "max"}
        self.assertEqual(maxed, {"cpu_pressure_avg10", "cpu_throttled_fraction"})
        self.assertTrue(all(signal.aggregate == "sum" for name, signal in prometheus.SIGNALS.items() if name not in maxed))
        query = prometheus.signal_query("hotel-res", "croft_container_cpu_throttled_fraction", (), False, aggregate="max")
        self.assertTrue(query.startswith("max by (service)"))
        self.assertNotIn("sum by", query)

    def test_only_the_queues_keep_their_zeros(self) -> None:
        kept = {name for name, signal in prometheus.SIGNALS.items() if signal.keep_zero}
        self.assertEqual(kept, {"inflight_requests", "accept_queue"})
        self.assertTrue(prometheus.signal_query("hotel-res", "m", (), False).endswith(" > 0"))
        self.assertFalse(prometheus.signal_query("hotel-res", "m", (), False, keep_zero=True).endswith(" > 0"))

    def test_signals_csv_holds_a_zero_queue_reading(self) -> None:
        def result(query: str, start_s: int, end_s: int) -> list[dict]:
            if "croft_container_inflight_requests" not in query:
                return []
            return [{"metric": {"service": "frontend"}, "values": [[10, "0"], [15, "3"]]}]

        with tempfile.TemporaryDirectory() as directory, mock.patch.object(prometheus, "query_range", result):
            path = Path(directory) / "signals.csv"
            prometheus.export_signals(path, "hotel-res", 0, 20)
            with path.open(newline="") as f:
                rows = [(row["unix_s"], row["signal"], row["value"]) for row in csv.DictReader(f)]
        self.assertEqual(rows, [("10", "inflight_requests", "0.0"), ("15", "inflight_requests", "3.0")])


def answer_with(stamps: list[int], service: str = "frontend"):
    def result(query: str, start_s: int, end_s: int) -> list[dict]:
        if "croft_container_cpu_cores" not in query:
            return []
        return [{"metric": {"service": service}, "values": [[t, "0.5"] for t in stamps]}]
    return result


class ReplaceSignalsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "signals.csv"
        prometheus.write_signals(self.path, [(t, "frontend", "syscall_rate", "write", 1.0) for t in (10, 15, 20)])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def replace(self, answer) -> bool:
        with mock.patch.object(prometheus, "query_range", answer):
            return prometheus.replace_signals(self.path, "hotel-res", "frontend", 0, 30)

    def stamps(self) -> set[str]:
        with self.path.open(newline="") as f:
            return {row["unix_s"] for row in csv.DictReader(f)}

    def test_an_empty_export_keeps_the_file(self) -> None:
        self.assertFalse(self.replace(lambda query, start_s, end_s: []))
        self.assertEqual(self.stamps(), {"10", "15", "20"})

    def test_a_shorter_export_keeps_the_file(self) -> None:
        self.assertFalse(self.replace(answer_with([20])))
        self.assertEqual(self.stamps(), {"10", "15", "20"})

    def test_an_export_without_the_deployment_keeps_the_file(self) -> None:
        self.assertFalse(self.replace(answer_with([10, 15, 20, 25], service="search")))

    def test_a_complete_export_replaces_the_file(self) -> None:
        self.assertTrue(self.replace(answer_with([10, 15, 20, 25])))
        self.assertEqual(self.stamps(), {"10", "15", "20", "25"})
        self.assertFalse(self.path.with_name("signals.csv.tmp").exists())


if __name__ == "__main__":
    unittest.main()

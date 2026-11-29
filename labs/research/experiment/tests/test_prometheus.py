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
        for signal, metric in GAUGES.items():
            name, labels, counter, _ = prometheus.SIGNALS[signal]
            self.assertEqual((name, labels, counter), (metric, (), False))
            query = prometheus.signal_query("hotel-res", name, labels, counter)
            self.assertTrue(query.startswith(f"sum by (service) (label_replace({metric} * on (container_id)"))
            self.assertNotIn("rate(", query)

    def test_only_the_queues_keep_their_zeros(self) -> None:
        kept = {signal for signal, (*_, keep_zero) in prometheus.SIGNALS.items() if keep_zero}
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


if __name__ == "__main__":
    unittest.main()

"""Lead time without a cluster: windows, thresholds, the first crossing, false fires, the bootstrap and the summary."""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from experiment import leadtime

# Burst from 1180 to 1300, run end at 1500, so the base is 1015-1180 and the tail 1360-1500.
RECORD = {"run_id": "lt-x-burst", "app": "hotel-reservation", "load": "open-loop", "scale": 1.0, "started_ms": 1_000_000,
          "ended_ms": 1_500_000, "replicas": 10, "autoscaling": "static",
          "profile": {"name": "burst", "burst_start_s": 180, "burst_duration_s": 120}}
STAMPS = list(range(1000, 1500, 5))


def row(unix_s: int, signal: str, value: float, service: str = "frontend", key: str = "") -> dict:
    return {"unix_s": str(unix_s), "service": service, "signal": signal, "key": key, "value": str(value)}


class Windows(unittest.TestCase):
    def test_base_burst_and_tail(self) -> None:
        window = leadtime.windows(RECORD)
        self.assertEqual(window.base, (1015, 1180))
        self.assertEqual(window.burst, (1180, 1300))
        self.assertEqual(window.tail, (1360, 1500))


class Thresholds(unittest.TestCase):
    def test_a_zero_queue_median_uses_the_floor(self) -> None:
        self.assertEqual(leadtime.threshold([0, 0, 0, 1], "inflight_requests"), 1.0)

    def test_other_signals_take_median_plus_mad(self) -> None:
        # median 10, MAD 1, so 10 + 3.
        self.assertEqual(leadtime.threshold([9, 10, 10, 11, 12], "syscall_rate"), 13.0)

    def test_no_base_gives_no_threshold(self) -> None:
        self.assertIsNone(leadtime.threshold([], "syscall_rate"))


class Crossing(unittest.TestCase):
    window = leadtime.windows(RECORD)

    def test_a_queue_crossing_ten_seconds_after_the_burst(self) -> None:
        values = {t: (4.0 if 1190 <= t < 1300 else 0.0) for t in STAMPS}
        found = leadtime.signal_row(values, STAMPS, "inflight_requests", self.window)
        self.assertEqual((found.threshold, found.lead_s, found.false_fire), (1.0, 10.0, 0.0))

    def test_a_signal_that_never_crosses(self) -> None:
        values = {t: 0.0 for t in STAMPS}
        self.assertIsNone(leadtime.signal_row(values, STAMPS, "accept_queue", self.window).lead_s)

    def test_dropped_zeros_read_as_zero(self) -> None:
        # syscall_rate only has rows in the burst and in half the tail; the missing base samples are 0.
        values = {t: 50.0 for t in STAMPS if 1185 <= t < 1300 or 1430 <= t < 1500}
        found = leadtime.signal_row(values, STAMPS, "syscall_rate", self.window)
        self.assertEqual((found.threshold, found.lead_s, found.false_fire), (0.0, 5.0, 0.5))

    def test_a_queue_without_a_series_has_no_row(self) -> None:
        self.assertIsNone(leadtime.signal_row({}, STAMPS, "accept_queue", self.window))


class Bootstrap(unittest.TestCase):
    def test_median_and_interval_are_fixed_by_the_seed(self) -> None:
        values = [10.0, 20.0, 30.0, 40.0, 50.0]
        found = leadtime.bootstrap(values)
        self.assertEqual(found[0], 30.0)
        self.assertLessEqual(found[1], 30.0)
        self.assertGreaterEqual(found[2], 30.0)
        self.assertEqual(found, leadtime.bootstrap(values))

    def test_no_values(self) -> None:
        self.assertIsNone(leadtime.bootstrap([]))
        self.assertEqual(leadtime.interval([]), "-")


class Summary(unittest.TestCase):
    def test_prints_the_static_arm_with_its_signals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp)
            (web / "runs.jsonl").write_text(json.dumps(RECORD) + "\n")
            directory = web / RECORD["run_id"]
            directory.mkdir()
            rows = [row(t, "inflight_requests", 3.0 if 1185 <= t < 1300 else 0.0) for t in STAMPS]
            rows += [row(t, "syscall_rate", 100.0 if 1190 <= t < 1300 else 10.0, key="write") for t in STAMPS]
            with (directory / "signals.csv").open("w", newline="") as out:
                writer = csv.DictWriter(out, ["unix_s", "service", "signal", "key", "value"])
                writer.writeheader()
                writer.writerows(rows)
            printed = io.StringIO()
            with redirect_stdout(printed):
                self.assertEqual(leadtime.summary("lt-", web), 0)
        text = printed.getvalue()
        self.assertIn("static (n=1)  <- the clean read", text)
        self.assertRegex(text, r"inflight_requests\s+5 \[5, 5\]\s+1/1")
        self.assertRegex(text, r"syscall_rate\s+10 \[10, 10\]\s+1/1")


if __name__ == "__main__":
    unittest.main()

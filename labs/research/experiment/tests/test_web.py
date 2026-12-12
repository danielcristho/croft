"""web.prepare: the cpu_request patch, hpa-burstable kept apart from the croft arms, and the request path check."""

import io
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

from experiment import scaler, web

APP = SimpleNamespace(deployment="frontend", namespace="hotel", container="frontend")


def patches(calls: list) -> list[str]:
    return [args[-1] for args, _ in calls if args and args[0] == "patch"]


class PrepareCpuRequestTest(unittest.TestCase):
    def test_a_request_patches_only_requests_cpu(self) -> None:
        with mock.patch.object(web.kube, "kubectl") as kubectl:
            web.prepare(APP, 1, None, hpa=False, cpu_request="100m")
        sent = patches(kubectl.call_args_list)
        self.assertTrue(any('"requests": {"cpu": "100m"}' in patch for patch in sent))

    def test_no_request_sends_no_requests_patch(self) -> None:
        with mock.patch.object(web.kube, "kubectl") as kubectl:
            web.prepare(APP, 1, None, hpa=False, cpu_request=None)
        sent = patches(kubectl.call_args_list)
        self.assertFalse(any("requests" in patch for patch in sent))


class HpaBurstableArmTest(unittest.TestCase):
    def test_hpa_burstable_is_an_hpa_arm_not_a_croft_arm(self) -> None:
        self.assertIn("hpa-burstable", web.HPA_ARMS)
        self.assertNotIn("hpa-burstable", scaler.ARM_ARGS)


class CheckRequestPathTest(unittest.TestCase):
    APP = SimpleNamespace(name="hotel-reservation", host="http://hotel", path="/hotels")

    def test_a_200_passes(self) -> None:
        response = mock.MagicMock(status=200)
        response.__enter__.return_value = response
        with mock.patch.object(web.urllib.request, "urlopen", return_value=response):
            web.check_request_path(self.APP)

    def test_a_500_stops_the_run_with_the_error(self) -> None:
        error = urllib.error.HTTPError("http://hotel/hotels", 500, "error", {}, io.BytesIO(b"produced zero addresses"))
        with mock.patch.object(web.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(SystemExit) as stop:
                web.check_request_path(self.APP)
        self.assertIn("500 produced zero addresses", str(stop.exception))
        self.assertIn("just samples restart hotel-reservation", str(stop.exception))


if __name__ == "__main__":
    unittest.main()

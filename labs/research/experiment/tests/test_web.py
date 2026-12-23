"""web.prepare: the cpu_request patch, hpa-burstable kept apart from the croft arms, and the request path check."""

import io
import tempfile
import unittest
import urllib.error
from pathlib import Path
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


class HpaCleanupTest(unittest.TestCase):
    def test_active_hpas_returns_sorted_names(self) -> None:
        items = {"items": [{"metadata": {"name": "rate"}}, {"metadata": {"name": "frontend"}}]}
        with mock.patch.object(web.kube, "get", return_value=items) as get:
            self.assertEqual(web.active_hpas("hotel"), ["frontend", "rate"])
        get.assert_called_once_with("hpa", "hotel")

    def test_delete_hpas_removes_each_target_hpa(self) -> None:
        rate = SimpleNamespace(deployment="rate", namespace="hotel")
        with mock.patch.object(web.kube, "kubectl") as kubectl:
            web.delete_hpas([rate])
        kubectl.assert_called_once_with("delete", "hpa", "rate", "-n", "hotel", "--ignore-not-found")

    def test_deploy_deletes_unselected_target_hpas(self) -> None:
        frontend = SimpleNamespace(
            deployment="frontend",
            namespace="hotel",
            manifests=Path("."),
            targets={"rate": object(), "search": object()},
            static_replicas=lambda r: r,
        )
        rate = SimpleNamespace(deployment="rate", namespace="hotel", static_replicas=lambda r: r)
        search = SimpleNamespace(deployment="search", namespace="hotel", static_replicas=lambda r: r)
        by_name = {"rate": rate, "search": search}
        frontend.scaled = lambda also: [frontend, *(by_name[n] for n in also)]
        frontend.target = lambda name: by_name[name]
        with (
            mock.patch.object(web, "check_image"),
            mock.patch.object(web, "check_finished_pods"),
            mock.patch.object(web.kube, "apply"),
            mock.patch.object(web.linkerd, "set_mesh"),
            mock.patch.object(web, "prepare"),
            mock.patch.object(web, "wait_for_ingress"),
            mock.patch.object(web, "check_request_path"),
            mock.patch.object(Path, "read_text", return_value=""),
            mock.patch.object(web, "delete_hpas") as delete_hpas,
        ):
            web.deploy(frontend, None, also=("rate",))
        delete_hpas.assert_called_once_with([search])

    def test_run_profile_records_hpas_and_deletes_target_hpas_on_failure(self) -> None:
        frontend = SimpleNamespace(
            name="hotel-reservation",
            deployment="frontend",
            namespace="hotel",
            host="http://hotel",
            suffix="",
            endpoints=lambda mix: [],
            users=lambda mix: 1,
            static_replicas=lambda r: r,
        )
        rate = SimpleNamespace(
            name="hotel-reservation",
            deployment="rate",
            namespace="hotel",
            suffix="-rate",
            static_replicas=lambda r: r,
        )
        frontend.scaled = lambda also: [frontend, rate]
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(web, "ROOT", Path(tmp)),
                mock.patch.object(web.records, "DATA", Path(tmp)),
                mock.patch.object(web, "deploy"),
                mock.patch.object(web, "live_containers", return_value={}),
                mock.patch.object(web, "active_hpas", return_value=["frontend", "rate"]),
                mock.patch.object(web.rps, "run", side_effect=RuntimeError("boom")),
                mock.patch.object(web, "delete_hpas") as delete_hpas,
            ):
                with self.assertRaises(RuntimeError):
                    web.run_profile(frontend, "s1", "burst", 1.0, 0, 0, None, also=("rate",))
        delete_hpas.assert_called_once_with([rate])

    def test_run_profile_records_hpas_and_deletes_target_hpas_on_success(self) -> None:
        frontend = SimpleNamespace(
            name="hotel-reservation",
            deployment="frontend",
            namespace="hotel",
            host="http://hotel",
            suffix="",
            endpoints=lambda mix: [],
            users=lambda mix: 1,
            static_replicas=lambda r: r,
        )
        rate = SimpleNamespace(
            name="hotel-reservation",
            deployment="rate",
            namespace="hotel",
            suffix="-rate",
            static_replicas=lambda r: r,
        )
        frontend.scaled = lambda also: [frontend, rate]
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(web, "ROOT", Path(tmp)),
                mock.patch.object(web.records, "DATA", Path(tmp)),
                mock.patch.object(web.records, "append") as append,
                mock.patch.object(web, "deploy"),
                mock.patch.object(web, "live_containers", return_value={}),
                mock.patch.object(web, "active_hpas", return_value=["frontend", "rate"]),
                mock.patch.object(web.rps, "run"),
                mock.patch.object(web, "recorded_pods", return_value={}),
                mock.patch.object(web, "export_series", return_value=None),
                mock.patch.object(web.prometheus, "export"),
                mock.patch.object(web, "timeline", return_value={}),
                mock.patch.object(web.scaler, "collector", return_value=None),
                mock.patch.object(web, "delete_hpas") as delete_hpas,
            ):
                web.run_profile(frontend, "s1", "burst", 1.0, 0, 0, None, also=("rate",))
        delete_hpas.assert_called_once_with([rate])
        record = append.call_args.args[1]
        self.assertEqual(record["hpas"], ["frontend", "rate"])


if __name__ == "__main__":
    unittest.main()

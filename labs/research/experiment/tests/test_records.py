"""records without a cluster: the whole-cluster lock against the per-app locks of --concurrent runs."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from experiment import records


class Locks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        data = Path(self.directory.name)
        patches = [mock.patch.object(records, "DATA", data), mock.patch.object(records, "LOCK", data / "experiment.lock")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.held = []
        self.addCleanup(self.release)

    def release(self):
        for handle in self.held:
            handle.close()
        self.directory.cleanup()

    def hold(self, app=None):
        self.held += records.hold_lock(app)

    def test_runs_of_different_apps_share_the_cluster(self):
        self.hold("hotel-reservation")
        self.hold("otel-demo")
        self.assertEqual(len(self.held), 4)

    def test_two_runs_of_one_app_are_refused(self):
        self.hold("otel-demo")
        with self.assertRaises(SystemExit):
            self.hold("otel-demo")

    def test_a_whole_cluster_run_waits_for_concurrent_runs(self):
        self.hold("otel-demo")
        with self.assertRaises(SystemExit):
            self.hold()

    def test_concurrent_runs_wait_for_a_whole_cluster_run(self):
        self.hold()
        with self.assertRaises(SystemExit):
            self.hold("otel-demo")

    def test_a_refused_lock_holds_nothing(self):
        self.hold()
        with self.assertRaises(SystemExit):
            self.hold("otel-demo")
        self.held.pop().close()
        self.hold("otel-demo")


class GitState(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                              cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self):
        self.git("init", "-q")
        (self.repo / "code.py").write_text("x = 1\n")
        self.git("add", "code.py")
        self.git("commit", "-qm", "init")

    def test_a_clean_checkout_records_its_commit(self):
        self.commit()
        self.assertEqual(records.git_state(self.repo), {"commit": self.git("rev-parse", "HEAD"), "dirty": False})

    def test_a_changed_tracked_file_is_dirty(self):
        self.commit()
        (self.repo / "code.py").write_text("x = 2\n")
        self.assertTrue(records.git_state(self.repo)["dirty"])

    def test_an_untracked_file_is_not_dirty(self):
        self.commit()
        (self.repo / "data").write_text("")
        self.assertFalse(records.git_state(self.repo)["dirty"])

    def test_outside_a_checkout_there_is_no_state(self):
        self.assertIsNone(records.git_state(self.repo))

    def test_append_adds_the_state_to_the_record(self):
        with mock.patch.object(records, "DATA", self.repo), \
                mock.patch.object(records, "git_state", return_value={"commit": "abc", "dirty": False}):
            path = records.append("web", {"run_id": "x"})
        self.assertEqual(json.loads(path.read_text()), {"run_id": "x", "git": {"commit": "abc", "dirty": False}})


if __name__ == "__main__":
    unittest.main()

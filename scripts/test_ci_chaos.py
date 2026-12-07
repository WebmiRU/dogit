"""Offline checks for the live acceptance harness; no real cluster access."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

spec = importlib.util.spec_from_file_location("chaos", Path(__file__).with_name("test-ci-chaos.py"))
chaos = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chaos)

setup_spec = importlib.util.spec_from_file_location(
    "setup_demo", Path(__file__).with_name("setup-demo.py"))
setup_demo = importlib.util.module_from_spec(setup_spec)
setup_spec.loader.exec_module(setup_demo)


class ChaosTests(unittest.TestCase):
    def test_retry_attempt_requires_new_attempt_number(self):
        before = {"id": 111, "attempt_no": 1}
        self.assertFalse(chaos.new_retry_attempt(before, dict(before)))
        self.assertTrue(chaos.new_retry_attempt(before, {"id": 111, "attempt_no": 2}))
        with self.assertRaises(RuntimeError):
            chaos.new_retry_attempt(before, {"id": 112, "attempt_no": 2})

    def test_legacy_retry_requires_new_execution_timestamps(self):
        before = {"id": 111, "attempt_no": None,
                  "started_at": "2026-12-07T20:43:31.719157Z",
                  "finished_at": "2026-12-07T20:43:35.23708Z"}
        after = {"id": 111, "attempt_no": None,
                 "started_at": "2026-12-07T20:43:40.7125Z",
                 "finished_at": "2026-12-07T20:43:44.021108Z"}
        with self.assertRaises(RuntimeError):
            chaos.new_retry_attempt(before, after)
        self.assertFalse(chaos.new_retry_attempt(before, before, True))
        self.assertFalse(chaos.new_retry_attempt(before, {"id": 111}, True))
        self.assertTrue(chaos.new_retry_attempt(before, after, True))
        with self.assertRaises(RuntimeError):
            chaos.new_retry_attempt(before, dict(after, attempt_no=2), True)

    def test_scenario_selection_and_dispatch(self):
        self.assertEqual(chaos.selected_scenarios(False, ["retry-and-cancel"]),
                         ("retry-and-cancel",))
        self.assertEqual(chaos.selected_scenarios(False), ("burst", "retry-and-cancel", "final-release"))
        with self.assertRaises(RuntimeError):
            chaos.selected_scenarios(False, ["runner-loss"])
        for name in chaos.selected_scenarios(True):
            self.assertTrue(callable(getattr(chaos.Suite, name.replace("-", "_"))))

    def test_gate_config_preserves_demo(self):
        demo = "stages:\n  build:\n    api: {}\n  deploy:\n    target: demo-multi\n"
        config = chaos.gate_config(55, demo)
        self.assertIn("sleep 55", config)
        self.assertTrue(config.endswith(demo[len("stages:\n"):]))
        self.assertEqual(config.count("stages:"), 1)

    def test_demo_ingress_finds_existing_host_and_tls_secret(self):
        ingress = {
            "metadata": {"namespace": "dogit", "name": "demo"},
            "spec": {
                "rules": [{"host": "demo.code47.ru"}],
                "tls": [{"hosts": ["demo.code47.ru"], "secretName": "demo-tls"}],
            },
        }
        found, secret = setup_demo.find_demo_ingress([ingress])
        self.assertEqual(found, ingress)
        self.assertEqual(secret, "demo-tls")

    def test_demo_ingress_accepts_wildcard_tls_host(self):
        ingress = {
            "metadata": {"namespace": "dogit", "name": "wildcard-demo"},
            "spec": {
                "rules": [{"host": "demo.code47.ru"}],
                "tls": [{"hosts": ["*.code47.ru"], "secretName": "wildcard-tls"}],
            },
        }
        found, secret = setup_demo.find_demo_ingress([ingress])
        self.assertEqual(found, ingress)
        self.assertEqual(secret, "wildcard-tls")

    def test_demo_ingress_refuses_to_remove_other_hosts(self):
        ingress = {
            "metadata": {"namespace": "dogit", "name": "shared"},
            "spec": {"rules": [{"host": "demo.code47.ru"}, {"host": "code47.ru"}]},
        }
        with self.assertRaises(ValueError):
            setup_demo.find_demo_ingress([ingress])

    def test_terminal_requires_all_jobs_and_timestamp(self):
        snap = {"pipeline": {"finished_at": "now"}, "jobs": [{"status": "running"}]}
        self.assertFalse(chaos.terminal(snap))
        snap["jobs"][0]["status"] = "interrupted"
        self.assertTrue(chaos.terminal(snap))

    def test_live_checks_real_public_demo_host_and_both_endpoints(self):
        from types import SimpleNamespace
        suite = object.__new__(chaos.Suite)
        suite.curl = "curl.exe"
        suite.args = SimpleNamespace(demo_url="https://demo.code47.ru")
        payload = '{"version":"release-123","built_at":"2026-12-07T12:00:00Z"}'
        with patch.object(chaos, "command", return_value=payload) as curl, \
             patch.object(chaos.time, "sleep"):
            suite.live({"version": "release-123"})
        self.assertEqual(curl.call_count, 10)
        for call in curl.call_args_list:
            argv = call.args[0]
            self.assertIn("--location", argv)
            self.assertIn("--proto-redir", argv)
            self.assertNotIn("--noproxy", argv)
            self.assertFalse(any(arg.startswith("Host:") for arg in argv))
            self.assertTrue(argv[-1].startswith("https://demo.code47.ru/"))

    def test_stopped_restores_after_error(self):
        suite = object.__new__(chaos.Suite)
        with patch.object(suite, "scale_down") as down, patch.object(suite, "restore") as restore:
            with self.assertRaises(RuntimeError):
                with suite.stopped("core"):
                    raise RuntimeError("injected error")
            down.assert_called_once_with("core")
            restore.assert_called_once_with("core")

    def test_publish_fixture_preserves_main_and_rejects_existing_branch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "repo"
            remote = Path(temp) / "remote.git"
            root.mkdir()
            def git(*args, cwd=root):
                return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()
            git("init", "-b", "main")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            git("init", "--bare", str(remote))
            demo = root / chaos.DEMO
            for path, value in {
                "backend/main.go": 'const version = "dev"\n',
                "nginx/index.html": '<span id="frontend-version">dev</span>',
                "k8s/deployment.yaml": "initialDelaySeconds: 20\ninitialDelaySeconds: 20\n",
            }.items():
                file = demo / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(value)
            git("add", ".")
            git("commit", "-m", "initial")
            before = git("rev-parse", "HEAD")
            with patch.object(chaos, "ROOT", root):
                release = chaos.publish_fixture(str(remote), "test-fixture", "stages: {}\n", True)
                with self.assertRaises(RuntimeError):
                    chaos.publish_fixture(str(remote), "test-fixture")
            self.assertEqual(git("rev-parse", "HEAD"), before)
            self.assertEqual(git("status", "--porcelain"), "")
            self.assertEqual(git("rev-parse", "refs/heads/test-fixture", cwd=remote), release["sha"])
            self.assertIn(release["version"], git("show", "test-fixture:backend/main.go", cwd=remote))
            self.assertEqual(git("show", "test-fixture:k8s/deployment.yaml", cwd=remote).count("100"), 2)


if __name__ == "__main__":
    unittest.main()

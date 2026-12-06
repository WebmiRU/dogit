"""Exercise the push-only publisher against a local bare Git repository."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("demo_deploy", Path(__file__).with_name("deploy.py"))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


class PublishDemoTest(unittest.TestCase):
    def test_each_invocation_versions_and_pushes_without_changing_main(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "dogit"
            remote = Path(temp) / "sandbox.git"
            root.mkdir()
            remote.mkdir()
            git(root, "init", "-b", "main")
            git(root, "config", "user.name", "Demo test")
            git(root, "config", "user.email", "demo@example.invalid")
            git(remote, "init", "--bare")
            demo = root / deploy.PREFIX
            (demo / "backend").mkdir(parents=True)
            (demo / "nginx").mkdir()
            (demo / ".dogit-ci.yml").write_text("stages: {}\n")
            (demo / "backend/main.go").write_text('package main\nconst version = "dev"\n')
            (demo / "nginx/index.html").write_text('<span id="frontend-version">dev</span>')
            (root / "unrelated.txt").write_text("do not publish")
            git(root, "add", ".")
            git(root, "commit", "-m", "initial")
            head = git(root, "rev-parse", "HEAD")
            # Leave unrelated staged changes intact across publication.
            (root / "unrelated.txt").write_text("staged local change")
            git(root, "add", "unrelated.txt")
            staged = git(root, "diff", "--cached")
            ref = "refs/heads/" + deploy.BRANCH

            with patch.object(deploy, "ROOT", root):
                self.assertTrue(deploy.publish_demo(str(remote)))
                first = git(remote, "rev-parse", ref)
                first_source = git(remote, "show", ref + ":backend/main.go")
                self.assertTrue(deploy.publish_demo(str(remote)))
                second = git(remote, "rev-parse", ref)
                self.assertNotEqual(first, second)
                self.assertEqual(git(remote, "rev-parse", ref + "^"), first)
                self.assertEqual(git(remote, "rev-list", "--count", ref), "2")
                self.assertEqual(git(remote, "diff", "--name-only", first, second),
                                 "backend/main.go\nnginx/index.html")
                source = git(remote, "show", ref + ":backend/main.go")
                version = source.split('const version = "')[1].split('"')[0]
                self.assertNotEqual(first_source, source)
                self.assertNotEqual(version, "dev")
                self.assertIn(">" + version + "</span>", git(remote, "show", ref + ":nginx/index.html"))
                self.assertEqual(git(root, "rev-parse", "HEAD"), head)
                self.assertEqual(git(root, "diff", "--cached"), staged)
                self.assertIn('const version = "dev"', (demo / "backend/main.go").read_text())

            clone = Path(temp) / "another"
            git(Path(temp), "clone", str(root), str(clone))
            git(clone, "config", "user.name", "Demo test")
            git(clone, "config", "user.email", "demo@example.invalid")
            with patch.object(deploy, "ROOT", clone):
                self.assertTrue(deploy.publish_demo(str(remote)))
                self.assertEqual(git(remote, "rev-parse", ref + "^"), second)
                self.assertEqual(git(remote, "rev-list", "--count", ref), "3")

    def test_default_main_never_invokes_monitor(self):
        with patch.object(deploy, "git", return_value=""), \
             patch.object(deploy, "publish_demo") as publish, \
             patch.object(deploy.subprocess, "run") as process, \
             patch("sys.argv", ["deploy.py"]):
            self.assertEqual(deploy.main(), 0)
            publish.assert_called_once()
            process.assert_not_called()


if __name__ == "__main__":
    unittest.main()

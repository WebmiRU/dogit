"""Exercise the demo publisher against a local bare Git repository."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("demo_deploy", Path(__file__).with_name("deploy.py"))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


class PublishDemoTest(unittest.TestCase):
    def test_snapshot_and_fast_forward(self):
        old_root = deploy.ROOT
        try:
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
                demo.mkdir(parents=True)
                (demo / ".dogit-ci.yml").write_text("stages: {}\n")
                (root / "unrelated.txt").write_text("do not publish")
                git(root, "add", ".")
                git(root, "commit", "-m", "initial")
                deploy.ROOT = root
                ref = "refs/heads/" + deploy.BRANCH

                self.assertTrue(deploy.publish_demo(str(remote)))
                first = git(remote, "rev-parse", ref)
                self.assertEqual(git(remote, "ls-tree", "--name-only", ref), ".dogit-ci.yml")
                self.assertEqual(git(remote, "rev-list", "--count", ref), "1")
                self.assertFalse(deploy.publish_demo(str(remote)))

                (root / "unrelated.txt").write_text("changed outside demo")
                git(root, "commit", "-am", "unrelated change")
                self.assertFalse(deploy.publish_demo(str(remote)))
                self.assertEqual(git(remote, "rev-parse", ref), first)

                # A different clone does not have the remote snapshot object.
                clone = Path(temp) / "another"
                git(Path(temp), "clone", str(root), str(clone))
                git(clone, "config", "user.name", "Demo test")
                git(clone, "config", "user.email", "demo@example.invalid")
                deploy.ROOT = clone
                self.assertFalse(deploy.publish_demo(str(remote)))
                (clone / deploy.PREFIX / ".dogit-ci.yml").write_text("stages: []\n")
                git(clone, "commit", "-am", "change demo")
                head = git(clone, "rev-parse", "HEAD")
                self.assertTrue(deploy.publish_demo(str(remote)))
                self.assertEqual(git(remote, "rev-parse", ref + "^"), first)
                self.assertEqual(git(remote, "rev-parse", ref + "^{tree}"),
                                 git(clone, "rev-parse", "HEAD:" + deploy.PREFIX))
                self.assertEqual(git(clone, "rev-parse", "HEAD"), head)
                self.assertFalse(deploy.publish_demo(str(remote)))
                self.assertEqual(git(remote, "rev-list", "--count", ref), "2")
        finally:
            deploy.ROOT = old_root


if __name__ == "__main__":
    unittest.main()

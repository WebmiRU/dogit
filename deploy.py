#!/usr/bin/env python3
"""Publish the in-repository acceptance demo to the existing Dogit sandbox.

Each invocation creates a new versioned commit on the dedicated sandbox branch,
pushes it over SSH and exits. Dogit alone triggers the pipeline from that push.
Monitoring is an explicit, read-only operation (--latest or --pipeline).
"""
import argparse
import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
PREFIX = "examples/demo-multi"
BRANCH = "dogit-demo-multi"
PROJECT = "sandbox"


def git(*args, capture=False):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def versioned_source(path, marker, replacement):
    """Read the committed template, not the user's possibly modified worktree."""
    source = subprocess.check_output(
        ["git", "show", "HEAD:" + PREFIX + "/" + path], cwd=ROOT,
    )
    if source.count(marker) != 1:
        raise ValueError(f"{path}: expected exactly one demo version marker.")
    return source.replace(marker, replacement)


def publish_demo(remote):
    """Create one real versioned commit and push it, without touching local HEAD/index."""
    ref = "refs/heads/" + BRANCH
    template = git("rev-parse", "--verify", "HEAD:" + PREFIX, capture=True).strip()
    if git("cat-file", "-t", template, capture=True).strip() != "tree":
        raise ValueError("The demo path is not a Git tree.")

    remote_ref = git("ls-remote", "--heads", remote, ref, capture=True).strip()
    previous = remote_ref.split()[0] if remote_ref else ""
    if previous:
        present = subprocess.run(
            ["git", "cat-file", "-e", previous + "^{commit}"], cwd=ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
        if not present:
            git("fetch", "--no-tags", "--no-write-fetch-head", remote, ref)

    version = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    version_bytes = version.encode("ascii")
    changes = {
        "backend/main.go": versioned_source(
            "backend/main.go", b'const version = "dev"', b'const version = "' + version_bytes + b'"'),
        "nginx/index.html": versioned_source(
            "nginx/index.html", b'<span id="frontend-version">dev</span>',
            b'<span id="frontend-version">' + version_bytes + b'</span>'),
    }

    # A private index makes an ordinary Git commit from the demo tree, with
    # only these two source changes. It never stages anything in the main repo.
    with tempfile.TemporaryDirectory(prefix="dogit-demo-") as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory) / "index"))

        def index_git(*args, data=None):
            return subprocess.run(["git", *args], cwd=ROOT, env=env, input=data,
                                  stdout=subprocess.PIPE, check=True).stdout.decode("ascii").strip()

        index_git("read-tree", template)
        for path, content in changes.items():
            blob = index_git("hash-object", "-w", "--stdin", data=content)
            index_git("update-index", "--add", "--cacheinfo", "100644," + blob + "," + path)
        tree = index_git("write-tree")

    parents = ["-p", previous] if previous else []
    commit = git("commit-tree", tree, *parents, "-m",
                 "Demo release " + version, capture=True).strip()
    print("Demo version:", version, flush=True)
    print("Commit:", commit[:12], flush=True)
    # No force: concurrent remote pushes are rejected rather than overwritten.
    git("push", remote, commit + ":" + ref)
    print("Push complete. Dogit handles the pipeline automatically.", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", default=os.environ.get(
        "DOGIT_DEMO_REMOTE", "ssh://git@code47.ru:2222/sandbox.git"),
        help="Existing sandbox SSH clone URL; use the URL shown in Dogit if the SSH port differs.")
    watch = parser.add_mutually_exclusive_group()
    watch.add_argument("--pipeline", type=int, help="Watch an existing sandbox pipeline without publishing or triggering.")
    watch.add_argument("--latest", action="store_true", help="Watch latest existing demo pipeline.")
    parser.add_argument("--transport", choices=("auto", "curl", "python"), default="auto")
    parser.add_argument("--no-wait", action="store_true", help="Compatibility flag: push mode always exits without waiting.")
    args = parser.parse_args()
    if args.latest or args.pipeline is not None:
        if (args.pipeline is not None and args.pipeline <= 0) or args.no_wait:
            parser.error("Monitoring requires a positive IID (if specified) and cannot be combined with --no-wait.")
    else:
        if args.remote.startswith("-"):
            parser.error("Invalid Git remote.")
        # Only committed demo sources are published, never unrelated local work.
        if git("status", "--porcelain", "--", PREFIX, capture=True).strip():
            parser.error("Commit changes in examples/demo-multi before deploying.")
        print("Preparing the demo from the main repository...", flush=True)
        publish_demo(args.remote)
        print("Watch https://code47.ru/p/sandbox/-/pipelines", flush=True)
        return 0
    command = [sys.executable, str(ROOT / "scripts" / "run-pipeline.py"),
               "--url", "https://code47.ru", "--project", PROJECT, "--ref", BRANCH]
    if args.pipeline is not None:
        command.extend(["--pipeline", str(args.pipeline)])
    if args.latest:
        command.append("--latest")
    command.extend(["--transport", args.transport])
    if args.no_wait:
        command.append("--no-wait")
    return subprocess.run(command, cwd=ROOT).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (subprocess.CalledProcessError, OSError, ValueError) as error:
        print("Demo deployment stopped:", error, file=sys.stderr)
        sys.exit(1)

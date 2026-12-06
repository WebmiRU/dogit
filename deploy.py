#!/usr/bin/env python3
"""Publish the in-repository acceptance demo to the existing Dogit sandbox.

First/new revision: push a dedicated branch and let Dogit run its push pipeline.
Unchanged revision: trigger and monitor a new pipeline through the API.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PREFIX = "examples/demo-multi"
BRANCH = "dogit-demo-multi"
PROJECT = "sandbox"


def git(*args, capture=False):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", default=os.environ.get(
        "DOGIT_DEMO_REMOTE", "ssh://git@code47.ru:2222/sandbox.git"),
        help="Existing sandbox SSH clone URL; use the URL shown in Dogit if the SSH port differs.")
    parser.add_argument("--no-wait", action="store_true", help="Do not wait for a manually triggered run.")
    args = parser.parse_args()
    if args.remote.startswith("-"):
        parser.error("Invalid Git remote.")
    # Only committed demo sources are published, never unrelated local work.
    if git("status", "--porcelain", "--", PREFIX, capture=True).strip():
        parser.error("Commit changes in examples/demo-multi before deploying.")
    ref = "refs/heads/" + BRANCH
    print("Preparing the demo from the main repository...", flush=True)
    split = git("subtree", "split", "--prefix=" + PREFIX, "HEAD", capture=True).strip()
    if not split or not all(c in "0123456789abcdef" for c in split):
        raise ValueError("git subtree did not return a commit SHA.")
    remote = git("ls-remote", "--heads", args.remote, ref, capture=True).strip()
    previous = remote.split()[0] if remote else ""
    if previous != split:
        print("Publishing only the demo to the existing sandbox branch", BRANCH, flush=True)
        # No force push: a diverged or independently edited branch is refused.
        git("push", args.remote, split + ":" + ref)
        print("Dogit starts the automatic push pipeline when enabled.", flush=True)
        print("Watch https://code47.ru/p/sandbox/-/pipelines", flush=True)
        return 0
    command = [sys.executable, str(ROOT / "scripts" / "run-pipeline.py"),
               "--url", "https://code47.ru", "--project", PROJECT, "--ref", BRANCH]
    if args.no_wait:
        command.append("--no-wait")
    return subprocess.run(command, cwd=ROOT).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (subprocess.CalledProcessError, OSError, ValueError) as error:
        print("Demo deployment stopped:", error, file=sys.stderr)
        sys.exit(1)

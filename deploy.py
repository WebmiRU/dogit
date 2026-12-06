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


def publish_demo(remote):
    """Push a snapshot only when the demo tree changed; return True if pushed."""
    ref = "refs/heads/" + BRANCH
    tree = git("rev-parse", "--verify", "HEAD:" + PREFIX, capture=True).strip()
    if git("cat-file", "-t", tree, capture=True).strip() != "tree":
        raise ValueError("The demo path is not a Git tree.")

    remote_ref = git("ls-remote", "--heads", remote, ref, capture=True).strip()
    previous = remote_ref.split()[0] if remote_ref else ""
    if previous:
        # Only fetch the demo branch when its head is not already local.
        # No checkout, local branch update, or traversal of Dogit's history.
        present = subprocess.run(
            ["git", "cat-file", "-e", previous + "^{commit}"], cwd=ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
        if not present:
            git("fetch", "--no-tags", "--no-write-fetch-head", remote, ref)
        if git("rev-parse", "--verify", previous + "^{tree}", capture=True).strip() == tree:
            print("Demo files unchanged; triggering a fresh pipeline.", flush=True)
            return False

    parents = ["-p", previous] if previous else []
    commit = git("commit-tree", tree, *parents, "-m",
                 "Publish Dogit multi-image demo", capture=True).strip()
    print("Publishing only the demo to the existing sandbox branch", BRANCH, flush=True)
    # Ordinary fast-forward push: the server rejects concurrent divergent updates.
    git("push", remote, commit + ":" + ref)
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
    parser.add_argument("--no-wait", action="store_true", help="Do not wait for a manually triggered run.")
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
        if publish_demo(args.remote):
            print("Dogit starts the automatic push pipeline when enabled.", flush=True)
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

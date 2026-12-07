#!/usr/bin/env python3
"""Opt-in acceptance test on the existing, dedicated Dogit demo sandbox.

Creates three real releases via deploy.py; never restarts or changes services.
Uses the actual push-triggered pipelines, not simulated status records.
"""
import argparse
import getpass
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import json

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("pipeline_client", ROOT / "scripts/run-pipeline.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
ACTIVE = {"pending", "running", "created", "queued"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def verify_runs(snapshots):
    intervals = []
    for index, snapshot in enumerate(snapshots):
        run, jobs = snapshot["pipeline"], snapshot["jobs"]
        newest = index == len(snapshots) - 1
        require(run.get("finished_at") and run["status"] not in ACTIVE,
                f"pipeline #{run['iid']} is not settled")
        deployments = [j for j in jobs if j.get("stage") == "deploy"]
        require(len(deployments) == 1, "expected exactly one demo deploy")
        deploy = deployments[0]
        if newest:
            require(run["status"] == "success" and all(j["status"] == "success" for j in jobs),
                    "latest release failed")
        else:
            require(deploy["status"] in {"success", "superseded"},
                    "earlier release was neither successful nor superseded")
        if deploy["status"] == "superseded":
            require(not deploy.get("started_at"), "a claimed deployment was superseded")
        else:
            require(deploy.get("started_at") and deploy.get("finished_at"), "missing deploy timestamps")
            intervals.append((timestamp(deploy["started_at"]), timestamp(deploy["finished_at"]), run["iid"]))
            builds = [j for j in jobs if j.get("stage") == "build"]
            require(len(builds) == 2, "expected two image builds")
            for build in builds:
                require(build["status"] == "success" and build.get("finished_at"),
                        "deploy started without a successful build")
                require(timestamp(build["finished_at"]) <= timestamp(deploy["started_at"]),
                        "deploy started before build completion")
                require(re.fullmatch(r"sha256:[0-9a-f]{64}", str((build.get("build") or {}).get("digest", ""))),
                        "missing immutable artifact digest")
    intervals.sort()
    for previous, following in zip(intervals, intervals[1:]):
        require(previous[1] <= following[0], f"overlapping deployments #{previous[2]} and #{following[2]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="explicitly authorize three demo pushes")
    parser.add_argument("--url", default="https://code47.ru")
    parser.add_argument("--demo-url", default="http://demo-multi.code47.ru")
    parser.add_argument("--remote", default="ssh://git@code47.ru:2222/sandbox.git")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    require(args.execute, "use --execute to create three releases in the demo sandbox")
    require(args.timeout > 0, "timeout must be positive")
    origin = urlsplit(args.url.rstrip("/"))
    require(origin.scheme == "https" and origin.hostname and not any(
        [origin.username, origin.password, origin.path, origin.query, origin.fragment]),
        "Dogit URL must be an HTTPS origin")
    remote = urlsplit(args.remote)
    require(remote.scheme == "ssh" and remote.hostname == origin.hostname and remote.path == "/sandbox.git",
            "this test is restricted to the sandbox project on the selected Dogit host")
    token = os.environ.get("DOGIT_TOKEN") or getpass.getpass("Dogit personal access token: ")
    require(bool(token.strip()), "token required")
    curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
    require(curl, "native curl is required for API requests")
    base = args.url.rstrip("/") + "/api/v1"

    def get(path):
        return client.read_with_retry(lambda: client.curl_request(curl, base + path, "GET", token.strip()))

    project = get("/projects/sandbox")["project"]
    route = "/projects/" + quote(str(project["id"]), safe="") + "/pipelines"
    branch = "?ref=dogit-demo-multi&per_page=100"
    require(not any(p["status"] in ACTIVE for p in get(route + branch)["pipelines"]),
            "finish existing demo pipelines before the test")
    releases = []
    for _ in range(3):
        result = subprocess.run([sys.executable, str(ROOT / "deploy.py"), "--remote", args.remote],
                                cwd=ROOT, text=True, capture_output=True, check=True, timeout=90)
        print(result.stdout, flush=True)
        version = re.search(r"^Demo version:\s*(\S+)", result.stdout, re.M)
        commit = re.search(r"^Commit:\s*([0-9a-f]{12})", result.stdout, re.M)
        require(version and commit, "publisher did not report release identity")
        releases.append((commit.group(1), version.group(1)))
        time.sleep(2)

    deadline = time.monotonic() + args.timeout
    last = None
    while time.monotonic() < deadline:
        recent = get(route + branch)["pipelines"]
        snapshots = []
        for sha, _ in releases:
            matches = [p for p in recent if p["sha"].startswith(sha)]
            require(len(matches) <= 1, f"duplicate push pipeline for {sha}")
            if matches:
                snapshots.append(get(route + "/" + str(matches[0]["iid"])))
        states = [(s["pipeline"]["iid"], s["pipeline"]["status"]) for s in snapshots]
        if states != last:
            print("Observed:", states, flush=True)
            last = states
        if len(snapshots) == len(releases) and all(
            s["pipeline"].get("finished_at") and all(j["status"] not in ACTIVE for j in s["jobs"])
            for s in snapshots
        ):
            verify_runs(snapshots)
            break
        time.sleep(3)
    else:
        raise RuntimeError("pipelines did not settle before timeout; inspect the sandbox")

    expected = releases[-1][1]
    # The isolated demo Ingress has a distinct Host rule but may not have a DNS
    # record yet. Connect to the known Dogit host and route via the Host header.
    requested = urlsplit(args.demo_url.rstrip("/"))
    require(requested.scheme in ("http", "https") and requested.hostname and
            not any((requested.username, requested.password, requested.path,
                     requested.query, requested.fragment)), "invalid demo URL")
    port = requested.port
    target_netloc = origin.hostname + (":" + str(port) if port else "")
    use_host_override = requested.hostname != origin.hostname
    # No Dogit token is sent to the application. Check the actual served images,
    # including both components and several successive requests after rollout.
    for _ in range(5):
        for path in ("/build-info.json", "/api"):
            url = (urlunsplit((requested.scheme, target_netloc, path, "", ""))
                   if use_host_override else args.demo_url.rstrip("/") + path)
            headers = {"Cache-Control": "no-cache"}
            if use_host_override:
                headers["Host"] = requested.hostname
            request = Request(url, headers=headers)
            with urlopen(request, timeout=15) as response:
                info = json.load(response)
            require(info.get("version") == expected and info.get("built_at") not in (None, "", "dev"),
                    f"{path}: expected deployed version {expected}, got {info.get('version')}")
        time.sleep(1)
    print("PASS: unique pushes, terminal results, build prerequisites, exclusive deploys, latest live version")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as err:
        # Never print a request object or authentication header.
        print("FAIL:", err, file=sys.stderr)
        sys.exit(1)

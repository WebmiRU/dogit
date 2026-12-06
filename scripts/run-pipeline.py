#!/usr/bin/env python3
"""Trigger the complete Dogit pipeline of an existing project and wait for deploy.

Copy this file into a Dogit project, or invoke it from that project's directory.
Set DOGIT_TOKEN to a personal access token or enter it at the hidden prompt.
"""
import argparse
import getpass
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a personal token to a redirect target.
        return None


def git(*args):
    result = subprocess.run(["git", *args], text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def project_from_origin(origin, host):
    if "://" in origin:
        remote = urlsplit(origin)
        if remote.hostname != host:
            return ""
        path = remote.path
    else:
        match = re.fullmatch(r"(?:[^@/:]+@)?([^/:]+):(.+)", origin)
        if not match or match[1] != host:
            return ""
        path = match[2]
    path = path.strip("/")
    if path.startswith("git/"):
        path = path[4:]
    if path.endswith(".git"):
        path = path[:-4]
    return path


RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}
NETWORK_ERRORS = (URLError, OSError, http.client.HTTPException)


def read_with_retry(operation, deadline=None, attempts=6):
    """Retry reads only. Never replay a pipeline-creating POST."""
    for attempt in range(attempts):
        try:
            return operation()
        except HTTPError as error:
            if error.code not in RETRYABLE_HTTP or attempt + 1 == attempts:
                raise
            reason = f"HTTP {error.code}"
            error.close()
        except NETWORK_ERRORS as error:
            if attempt + 1 == attempts:
                raise
            reason = str(error)
        delay = min(2 ** attempt, 15)
        if deadline is not None:
            delay = min(delay, max(0, deadline - time.monotonic()))
            if delay <= 0:
                raise TimeoutError("Pipeline polling deadline reached")
        print(f"Temporary API failure ({reason}); retrying GET in {delay:g}s", file=sys.stderr, flush=True)
        time.sleep(delay)


def curl_request(executable, url, method, token, body=None, raw=False):
    """Use the native HTTPS transport; pass secrets and JSON via stdin, not argv."""
    if not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise ValueError("Invalid token characters")

    def config_string(value):
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'

    config = ["header = " + config_string("Authorization: Bearer " + token),
              'header = "Accept: application/json"',
              'header = "Content-Type: application/json"']
    if body is not None:
        config.append("data-binary = " + config_string(json.dumps(body, ensure_ascii=True)))
    command = [executable, "-q", "--config", "-", "--silent", "--show-error",
               "--http1.1", "--noproxy", "*", "--proto", "=https",
               "--connect-timeout", "15", "--max-time", "30",
               "--request", method, "--write-out", "\\n%{http_code}", "--url", url]
    result = subprocess.run(command, input=("\n".join(config) + "\n").encode("utf-8"),
                            capture_output=True)
    if result.returncode:
        # Never echo stderr or the config, which could contain credentials.
        raise URLError(f"curl transport error {result.returncode} ({method})")
    payload, separator, code = result.stdout.rpartition(b"\n")
    if not separator or not code.isdigit():
        raise URLError("curl did not return an HTTP status")
    status = int(code)
    if not 200 <= status < 300:
        raise HTTPError(url, status, "Dogit API response", {}, io.BytesIO(payload))
    return payload.decode('utf-8', errors='replace') if raw else json.loads(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("DOGIT_URL", "https://code47.ru"))
    parser.add_argument("--project", default=os.environ.get("DOGIT_PROJECT"),
                        help="Project path or UUID; defaults to the current Git origin.")
    parser.add_argument("--ref", help="Branch/tag to run; defaults to current local branch or server default.")
    watch = parser.add_mutually_exclusive_group()
    watch.add_argument("--pipeline", type=int, help="Watch an existing pipeline IID without creating a new one.")
    watch.add_argument("--latest", action="store_true", help="Watch the latest pipeline on the selected ref without creating one.")
    parser.add_argument("--transport", choices=("auto", "curl", "python"), default="auto",
                        help="Auto uses native curl on Windows if installed; Python otherwise.")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds to wait for pipeline completion.")
    parser.add_argument("--no-wait", action="store_true", help="Start and print URL without waiting.")
    parser.add_argument("--allow-build-only", action="store_true", help="Allow success without a completed deploy job.")
    args = parser.parse_args()
    if args.pipeline is not None and (args.pipeline <= 0 or args.no_wait):
        parser.error("--pipeline requires a positive IID and cannot be combined with --no-wait.")
    if args.latest and args.no_wait:
        parser.error("--latest cannot be combined with --no-wait.")
    if args.timeout <= 0:
        parser.error("--timeout must be positive.")
    base = args.url.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        parser.error("--url must be an HTTPS origin without credentials or path.")
    project_ref = args.project or project_from_origin(git("remote", "get-url", "origin"), parsed.hostname)
    if not project_ref:
        parser.error("Cannot infer the Dogit project from origin; specify --project.")
    token = os.environ.get("DOGIT_TOKEN") or getpass.getpass("Dogit personal access token: ")
    if not token.strip():
        parser.error("A personal access token is required.")
    executable = shutil.which("curl.exe" if os.name == "nt" else "curl")
    use_curl = args.transport == "curl" or (args.transport == "auto" and os.name == "nt" and executable)
    if use_curl and not executable:
        parser.error("curl is not installed; use --transport python.")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    print("API transport:", "curl (direct HTTPS)" if use_curl else "Python (direct HTTPS)", flush=True)

    def request(method, path, body=None):
        if use_curl:
            return curl_request(executable, base + "/api/v1" + path, method, token.strip(), body)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(base + "/api/v1" + path, data=data, method=method,
                      headers={"Authorization": "Bearer " + token.strip(),
                               "Accept": "application/json", "Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            return json.load(response)

    project = read_with_retry(lambda: request("GET", "/projects/" + quote(project_ref, safe="")))["project"]
    project_id = quote(str(project["id"]), safe="")
    project_path = project.get("path") or project_ref
    origin_project = project_from_origin(git("remote", "get-url", "origin"), parsed.hostname)
    local_branch = git("branch", "--show-current") if origin_project == project_path else ""
    ref = args.ref or local_branch or project.get("default_branch") or "main"
    route = "/projects/" + project_id + "/pipelines"
    if args.pipeline is not None:
        iid = args.pipeline
    elif args.latest:
        recent = read_with_retry(lambda: request("GET", route + "?ref=" + quote(ref, safe="") + "&per_page=20"))["pipelines"]
        if not recent:
            raise ValueError("No pipeline found on " + ref)
        iid = max(int(item["iid"]) for item in recent)
        print("Monitoring latest existing pipeline on", ref, flush=True)
    else:
        print("Triggering", project_path, "ref", ref, "(server commit, not local changes)", flush=True)
        try:
            pipeline = request("POST", route, {"ref": ref})["pipeline"]
            iid = int(pipeline["iid"])
        except (URLError, OSError, http.client.HTTPException, ValueError, KeyError) as error:
            if isinstance(error, HTTPError) and error.code not in RETRYABLE_HTTP:
                raise
            print("Pipeline creation result is uncertain:", error, file=sys.stderr)
            print("Do not retry blindly; check the pipeline list:",
                  base + "/p/" + quote(project_path, safe="/") + "/-/pipelines", file=sys.stderr)
            return 2
    url = base + "/p/" + quote(project_path, safe="/") + "/-/pipelines/" + str(iid)
    print("Pipeline:", url, flush=True)
    if args.no_wait:
        return 0
    deadline = time.monotonic() + args.timeout
    previous = None
    while time.monotonic() < deadline:
        try:
            snapshot = read_with_retry(lambda: request("GET", route + "/" + str(iid)), deadline)
        except (URLError, OSError, http.client.HTTPException) as error:
            if isinstance(error, HTTPError) and error.code not in RETRYABLE_HTTP:
                raise
            print("Unable to continue monitoring:", error, file=sys.stderr)
            print("The pipeline may still be running:", url, file=sys.stderr)
            print(f"Resume with --pipeline {iid}", file=sys.stderr)
            return 2
        state = snapshot["pipeline"]["status"]
        jobs = snapshot.get("jobs", [])
        current = (state, tuple((job.get("name"), job.get("status")) for job in jobs))
        if current != previous:
            print("Pipeline", state, "|", " | ".join(
                str(job.get("name")) + ": " + str(job.get("status")) for job in jobs), flush=True)
            previous = current
        if state not in ("pending", "running", "created", "queued"):
            if state != "success":
                return 1
            deploy_jobs = [job for job in jobs if job.get("stage") == "deploy"]
            if not args.allow_build_only and (not deploy_jobs or any(
                    job.get("status") != "success" for job in deploy_jobs)):
                print("Pipeline did not complete every deploy job.", file=sys.stderr)
                return 1
            print("Pipeline completed successfully.", flush=True)
            return 0
        time.sleep(2)
    print("Local wait timed out; pipeline continues on Dogit:", url, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except HTTPError as error:
        print("Dogit API HTTP", error.code, error.read(2048).decode("utf-8", errors="replace"), file=sys.stderr)
        sys.exit(1)
    except (URLError, OSError, http.client.HTTPException, ValueError, KeyError) as error:
        print("Pipeline command failed:", error, file=sys.stderr)
        sys.exit(1)

#!/usr/bin/env python3
"""Real Dogit sandbox acceptance and opt-in controlled service outages.

No database edits, forced pod deletions, host firewall changes or volume deletion.
Fault mode is for an exclusive, disposable Dogit instance, not production.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import getpass
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEMO = "examples/demo-multi"
ACTIVE = {"pending", "running", "created", "queued"}
SCENARIOS = ("burst", "active-rollout", "retry-and-cancel", "core-outage-finish",
             "runner-loss", "deploy-module-loss", "final-release")


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def command(argv, timeout=60, data=None, env=None):
    result = subprocess.run(argv, cwd=ROOT, input=data, capture_output=True,
                            timeout=timeout, env=env, check=False)
    if result.returncode:
        # Never include environment, API tokens or Kubernetes manifest contents.
        raise RuntimeError(f"{Path(argv[0]).name} {argv[1]} failed ({result.returncode}): "
                           + result.stderr.decode("utf-8", "replace")[-1500:])
    return result.stdout.decode("utf-8", "replace")


def wait_for(description, fn, seconds, interval=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(interval)
    raise RuntimeError("timeout: " + description)


def terminal(snapshot):
    return bool(snapshot["pipeline"].get("finished_at")) and all(
        j["status"] not in ACTIVE for j in snapshot["jobs"])


def select_job(snapshot, name):
    jobs = [j for j in snapshot["jobs"] if j["name"] == name or j["stage"] == name]
    require(len(jobs) == 1, f"expected one {name} job, found {len(jobs)}")
    return jobs[0]


def attempt_number(job):
    value = job.get("attempt_no")
    require(type(value) is int and value >= 0,
            "API does not expose a valid attempt_no; update Dogit server")
    return value


def new_retry_attempt(previous, current, allow_legacy=False):
    """Prove the same job has a fresh execution, not just an old terminal state."""
    require(previous["id"] == current["id"], "retry changed job identity")
    if previous.get("attempt_no") is None and current.get("attempt_no") is None:
        require(allow_legacy, "API does not expose attempt_no; update Dogit server")
        # A legacy API can prove execution via timestamps, but not attempt fencing.
        started = current.get("started_at")
        finished = current.get("finished_at")
        old_finished = previous.get("finished_at")
        if not (started and finished and old_finished):
            return False
        def timestamp(value):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return timestamp(started) > timestamp(old_finished) and timestamp(finished) >= timestamp(started)
    return attempt_number(current) > attempt_number(previous)


def gate_config(seconds, demo=None, fail=False):
    # Separate first command is flushed to the real job log before the sleep.
    prefix = ("stages:\n  probe:\n    commands:\n"
              "      - shell:\n          command: 'echo CHAOS_PROBE_READY'\n"
              f"      - shell:\n          command: 'sleep {seconds}" + ("; exit 17" if fail else "") + "'\n")
    if demo is None:
        return prefix + "  after:\n    commands:\n      - shell:\n          command: 'echo CHAOS_AFTER'\n"
    require(demo.startswith("stages:\n"), "demo config format changed")
    return prefix + demo[len("stages:\n"):]


def publish_fixture(remote, branch, config=None, slow_rollout=False):
    """Private index; unique branch, no force push, no worktree modifications."""
    def git(*args):
        return command(["git", *args], timeout=120).strip()
    ref = "refs/heads/" + branch
    previous = git("ls-remote", "--heads", remote, ref)
    require(not previous, "test branch already exists: " + branch)
    version = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    def source(path):
        return subprocess.check_output(["git", "show", "HEAD:" + DEMO + "/" + path], cwd=ROOT, timeout=30)
    def replace_one(data, old, new):
        require(data.count(old) == 1, "fixture marker missing or ambiguous")
        return data.replace(old, new)
    changes = {
        "backend/main.go": replace_one(source("backend/main.go"), b'const version = "dev"',
                                       ('const version = "' + version + '"').encode()),
        "nginx/index.html": replace_one(source("nginx/index.html"), b'<span id="frontend-version">dev</span>',
                                         ('<span id="frontend-version">' + version + '</span>').encode()),
    }
    if config is not None:
        changes[".dogit-ci.yml"] = config.encode()
    if slow_rollout:
        original = source("k8s/deployment.yaml")
        require(original.count(b"initialDelaySeconds: 20") == 2, "demo readiness format changed")
        changes["k8s/deployment.yaml"] = original.replace(b"initialDelaySeconds: 20", b"initialDelaySeconds: 100")
    with tempfile.TemporaryDirectory(prefix="dogit-chaos-") as temp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temp) / "index"))
        def index(*args, data=None):
            return command(["git", *args], env=env, data=data).strip()
        index("read-tree", "HEAD:" + DEMO)
        for path, data in changes.items():
            blob = index("hash-object", "-w", "--stdin", data=data)
            index("update-index", "--add", "--cacheinfo", "100644," + blob + "," + path)
        tree = index("write-tree")
    sha = git("commit-tree", tree, "-m", "Dogit reliability fixture " + version)
    git("push", remote, sha + ":" + ref)
    return {"branch": branch, "sha": sha, "version": version}


class Suite:
    def __init__(self, args, token, report_path):
        self.args = args
        self.token = token
        self.report_path = report_path
        self.client = load("pipeline_client", "scripts/run-pipeline.py")
        self.acceptance = load("acceptance", "scripts/check-ci-reliability.py")
        self.curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
        require(self.curl, "native curl required")
        self.base = args.url.rstrip("/") + "/api/v1"
        self.host = urlsplit(args.url).hostname
        self.id = uuid.uuid4().hex[:12]
        self.report = {"started": now(), "host": self.host, "run_id": self.id,
                       "scenarios": {}, "releases": [], "restoration_pending": {}, "observations": []}
        self.kube = None
        self.roles = {}
        self.originals = {}
        self.owned = set()
        self.snapshots = {}
        self.save()

    def save(self):
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.report_path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.report, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.report_path)

    def api(self, path, method="GET", body=None, raw=False):
        def call():
            return self.client.curl_request(self.curl, self.base + path, method,
                                            self.token, body, raw=raw)
        # No retry of POST (the result may already have committed).
        return self.client.read_with_retry(call, attempts=3) if method == "GET" else call()

    def kubectl(self, *args, namespace=None, timeout=60):
        return command(self.kube + ["-n", namespace or self.args.namespace, *args], timeout=timeout)

    def kjson(self, *args, namespace=None):
        return json.loads(self.kubectl(*args, "-o", "json", namespace=namespace))

    def preflight(self):
        require(self.api("/user")["user"].get("is_admin"), "use an administrator PAT with api scope")
        project = self.api("/projects/sandbox")["project"]
        require(project["path"] == "sandbox", "unexpected project")
        self.project_id = str(project["id"])
        self.route = "/projects/" + quote(self.project_id, safe="") + "/pipelines"
        require(not command(["git", "status", "--porcelain", "--", DEMO]).strip(),
                "commit demo changes before testing")
        self.demo_config = command(["git", "show", "HEAD:" + DEMO + "/.dogit-ci.yml"])
        self.idle()
        if not self.args.faults:
            return
        base = ["kubectl", "--kubeconfig", str(Path(self.args.kubeconfig).resolve())]
        context = self.args.context or command(base + ["config", "current-context"]).strip()
        require(bool(context), "no Kubernetes context")
        self.kube = base + ["--context", context]
        server = command(self.kube + ["config", "view", "--minify", "-o",
                                       "jsonpath={.clusters[0].cluster.server}"]).strip()
        require(urlsplit(server).hostname == self.host, "Kubernetes API host does not match Dogit host")
        for namespace, host in [(self.args.namespace, self.host),
                                (self.args.demo_namespace, urlsplit(self.args.demo_url).hostname)]:
            hosts = {rule.get("host") for item in self.kjson("get", "ingress", namespace=namespace)["items"]
                     for rule in item.get("spec", {}).get("rules", [])}
            require(host in hosts, f"expected ingress {host} in {namespace}")
        deployments = self.kjson("get", "deployments")["items"]
        apps = [d for d in deployments if (d["metadata"]["name"] == "app" or
                d["metadata"]["name"].endswith("-app")) and
                any(c["name"] == "app" for c in d["spec"]["template"]["spec"]["containers"])]
        require(len(apps) == 1, "expected exactly one Dogit core Deployment")
        app = apps[0]["metadata"]["name"]
        prefix = app[:-3]
        by_name = {d["metadata"]["name"]: d for d in deployments}
        runners = [d for d in deployments if any(c["name"] == "runner" for c in
                   d["spec"]["template"]["spec"]["containers"])]
        require(len(runners) == 1, "fault suite requires exactly one BuildKit runner Deployment")
        runner = runners[0]["metadata"]["name"]
        modules = [name for name in by_name if name in
                   {prefix + "module-deploy-kubernetes", "module-deploy-kubernetes", prefix + "module-deploy", "module-deploy"}]
        require(len(modules) == 1, "could not uniquely discover Kubernetes deploy module")
        self.roles = {"core": app, "runner": runner, "deploy": modules[0]}
        hpa = self.kjson("get", "hpa")["items"]
        for role, name in self.roles.items():
            d = by_name[name]
            require(d["spec"].get("replicas", 1) == 1 and d["status"].get("readyReplicas") == 1,
                    f"{name}: require one ready replica for deterministic faults")
            require(not any(h["spec"]["scaleTargetRef"]["name"] == name for h in hpa),
                    f"{name}: autoscaler present; refusing scale fault")
            require(not d["spec"]["selector"].get("matchExpressions"), "unsupported pod selector")
            require(d["spec"]["selector"].get("matchLabels"), "empty pod selector")
            self.originals[name] = {"replicas": 1, "uid": d["metadata"]["uid"],
                                    "selector": ",".join(k + "=" + v for k,v in sorted(
                                        d["spec"]["selector"]["matchLabels"].items()))}
            for resource, verb in [("deployment/" + name, "get"), ("deployment/" + name, "patch"),
                                   ("deployment/" + name + " --subresource=scale", "patch")]:
                require(self.kubectl("auth", "can-i", verb, *resource.split()).strip() == "yes",
                        f"missing Kubernetes permission: {verb} {resource}")
        self.kjson("get", "deployment", "demo-multi", namespace=self.args.demo_namespace)
        self.report["kubernetes"] = {"context": context, "namespace": self.args.namespace,
                                     "roles": self.roles, "originals": self.originals}
        self.save()

    def idle(self, allow_owned=False):
        # Administrator visibility is necessary, but not a lock against fresh pushes.
        # The operator must keep this instance exclusive throughout fault tests.
        projects = self.api("/projects")["projects"]
        if self.args.faults:
            total = self.api("/admin/overview")["counts"]["projects"]
            require(len(projects) == total,
                    "not all instance projects are visible (possibly private or archived); refusing outages")
        for p in projects:
            path = "/projects/" + quote(str(p["id"]), safe="") + "/pipelines"
            for status in ("pending", "running"):
                page = 1
                while True:
                    data = self.api(path + f"?status={status}&page={page}&per_page=100")
                    for run in data["pipelines"]:
                        # A pipeline may already display failed while a sibling job is
                        # still running. Its unfinished timestamp and stage jobs matter.
                        busy = not run.get("finished_at") or run["status"] in ACTIVE or any(
                            j["status"] in ACTIVE for stage in run.get("stages", [])
                            for j in stage.get("jobs", []))
                        if busy:
                            require(allow_owned and str(p["id"]) == self.project_id and
                                    run["iid"] in self.owned,
                                    f"unrelated active pipeline {p['path']} #{run['iid']}")
                    if page >= data.get("pages", 1):
                        break
                    page += 1

    def deployment(self, role):
        name = self.roles[role]
        d = self.kjson("get", "deployment", name)
        require(d["metadata"]["uid"] == self.originals[name]["uid"], "Deployment was replaced: " + name)
        return d

    def scale_down(self, role):
        name = self.roles[role]
        d = self.deployment(role)
        require(d["spec"].get("replicas", 1) == 1, "unexpected replica count: " + name)
        # Journal BEFORE mutation. It remains if the process is killed.
        self.report["restoration_pending"][name] = 1
        self.save()
        self.kubectl("scale", "deployment/" + name, "--current-replicas=1", "--replicas=0")
        selector = self.originals[name]["selector"]
        wait_for(name + " pods removed", lambda: not self.kjson("get", "pods", "-l", selector)["items"], 90)

    def restore(self, role):
        name = self.roles[role]
        if name not in self.report["restoration_pending"]:
            return
        d = self.deployment(role)
        replicas = d["spec"].get("replicas", 1)
        require(replicas in (0, 1), "replica count changed externally: " + name)
        if replicas == 0:
            self.kubectl("scale", "deployment/" + name, "--current-replicas=0", "--replicas=1")
        self.kubectl("rollout", "status", "deployment/" + name, "--timeout=180s", timeout=200)
        require(self.deployment(role)["status"].get("readyReplicas", 0) == 1,
                "restored Deployment not ready: " + name)
        del self.report["restoration_pending"][name]
        self.save()

    @contextmanager
    def stopped(self, role):
        try:
            self.scale_down(role)
            yield
        finally:
            self.restore(role)

    def publish(self, label, config=None, slow=False):
        branch = "dogit-ci-chaos-" + self.id + "-" + label
        release = publish_fixture(self.args.remote, branch, config, slow)
        self.report["releases"].append(release)
        self.save()
        print("Pushed", branch, release["sha"][:12], flush=True)
        return release

    def snapshot(self, release):
        data = self.api(self.route + "?ref=" + quote(release["branch"], safe="") + "&per_page=100")
        matches = [p for p in data["pipelines"] if p["sha"] == release["sha"]]
        require(len(matches) <= 1, "duplicate pipeline for " + release["sha"])
        if not matches:
            return None
        run = matches[0]
        self.owned.add(run["iid"])
        snap = self.api(self.route + "/" + str(run["iid"]))
        # Save only necessary status evidence, not variables, scripts or credentials.
        evidence = {
            "pipeline": {k: snap["pipeline"].get(k) for k in ("iid","sha","ref","status","started_at","finished_at")},
            "jobs": [{k: j.get(k) for k in ("id","iid","name","stage","status","attempt_no","started_at","finished_at")}
                     | {"digest": (j.get("build") or {}).get("digest")} for j in snap["jobs"]]}
        previous = self.snapshots.get(release["sha"])
        if previous != evidence:
            self.report["observations"].append({"at": now(), "sha": release["sha"], **evidence})
            self.snapshots[release["sha"]] = evidence
            self.report["snapshots"] = self.snapshots
            self.save()
        return snap

    def await_run(self, release, predicate, description, timeout=None):
        def check():
            snap = self.snapshot(release)
            return snap if snap and predicate(snap) else None
        return wait_for(description, check, timeout or self.args.timeout)

    def settled(self, release):
        return self.await_run(release, terminal, "pipeline terminal")

    def log(self, snap, job):
        return self.api(self.route + f"/{snap['pipeline']['iid']}/jobs/{job['iid']}/log", raw=True)

    def probe_ready(self, release):
        def ready(snap):
            job = select_job(snap, "probe")
            require(job["status"] in ACTIVE, "probe finished before fault injection")
            return job["status"] == "running" and "CHAOS_PROBE_READY" in self.log(snap, job)
        return self.await_run(release, ready, "probe actually executing", 180)

    def retry(self, snap, job):
        self.api(self.route + f"/{snap['pipeline']['iid']}/jobs/{job['iid']}/retry", "POST", {})

    def live(self, release):
        # Exercise the actual public hostname and TLS path used by a browser.
        # No PAT or Kubernetes credentials are sent to the demo application.
        observations = []
        requested = urlsplit(self.args.demo_url.rstrip("/"))
        require(requested.scheme in ("http", "https") and requested.hostname and
                not any((requested.username, requested.password, requested.path,
                         requested.query, requested.fragment)), "invalid demo URL")

        def sample():
            for path in ("/build-info.json", "/api"):
                url = self.args.demo_url.rstrip("/") + path
                try:
                    raw = command([self.curl, "-q", "--location", "--max-redirs", "5",
                                   "--proto-redir", "=http,https", "--fail", "--silent",
                                   "--show-error", "--max-time", "12",
                                   "--header", "Cache-Control: no-cache", url], timeout=15)
                    data = json.loads(raw)
                except (RuntimeError, ValueError) as error:
                    observations.append(f"{path}: {str(error)[:240]}")
                    return False
                version = data.get("version")
                built_at = data.get("built_at")
                if version != release["version"] or built_at in (None, "", "dev"):
                    observations.append(
                        f"{path}: expected version {release['version']}, got {version!r}; built_at={built_at!r}"
                    )
                    return False
            observations.append("both endpoints returned the expected version")
            return True

        try:
            wait_for("actual demo frontend and API on expected version", sample, 90)
        except RuntimeError as error:
            detail = "; last observation: " + " | ".join(observations[-2:]) if observations else ""
            raise RuntimeError(str(error) + detail) from error
        for _ in range(4):
            time.sleep(2)
            require(sample(), "demo version changed after convergence; last observation: " +
                    " | ".join(observations[-2:]))

    def burst(self):
        releases = [self.publish("burst-" + str(i)) for i in range(3)]
        snaps = [self.settled(r) for r in releases]
        self.acceptance.verify_runs(snaps)
        require(any(select_job(s, "deploy")["status"] == "superseded" for s in snaps[:-1]),
                "burst did not exercise supersession; inspect push timing")
        self.live(releases[-1])

    def active_rollout(self):
        first = self.publish("active-first", slow=True)
        def applying(snap):
            deploy = select_job(snap, "deploy")
            require(deploy["status"] in ACTIVE, "first rollout finished before overlap could be tested")
            if deploy["status"] != "running":
                return False
            d = self.kjson("get", "deployment", "demo-multi", namespace=self.args.demo_namespace)
            images = [c["image"] for c in d["spec"]["template"]["spec"]["containers"]]
            digests = [(j.get("build") or {}).get("digest") for j in snap["jobs"] if j["stage"] == "build"]
            return len(digests) == 2 and all(x and any(x in image for image in images) for x in digests)
        self.await_run(first, applying, "first rollout has applied its images")
        middle = self.publish("active-middle")
        # Observe the middle candidate while the first is still active, before replacing it.
        def waiting(s):
            require(select_job(s, "deploy")["status"] in ACTIVE, "middle deploy already terminal")
            builds = [j for j in s["jobs"] if j["stage"] == "build"]
            return (select_job(s, "deploy")["status"] == "pending" and len(builds) == 2
                    and all(j["status"] == "success" for j in builds))
        self.await_run(middle, waiting, "middle deployment ready but blocked by active rollout", 150)
        require(select_job(self.snapshot(first), "deploy")["status"] == "running",
                "missed active-rollout window")
        latest = self.publish("active-latest")
        snaps = [self.settled(r) for r in (first, middle, latest)]
        self.acceptance.verify_runs(snaps)
        require(select_job(snaps[0], "deploy")["status"] == "success", "active rollout was disrupted")
        require(select_job(snaps[1], "deploy")["status"] == "superseded", "middle candidate was not superseded")
        self.live(latest)

    def retry_and_cancel(self):
        failing = self.publish("failing", gate_config(1, fail=True))
        before = self.settled(failing)
        probe = select_job(before, "probe")
        require(probe["status"] == "failed" and select_job(before, "after")["status"] == "skipped",
                "failed command did not block later stage")
        legacy = probe.get("attempt_no") is None and self.args.allow_legacy_retry_evidence
        if legacy:
            warning = "API does not expose attempt_no; verifying retry by new execution timestamps only; attempt fencing unverified"
            self.report["scenarios"]["retry-and-cancel"]["warning"] = warning
            self.save()
            print("WARNING:", warning, flush=True)
        else:
            attempt_number(probe)
        self.retry(before, probe)
        after = self.await_run(failing, lambda s: terminal(s) and
                               new_retry_attempt(probe, select_job(s, "probe"), legacy),
                               "new failed attempt settled")
        require(select_job(after, "probe")["status"] == "failed", "retry changed deterministic failure")
        require(select_job(after, "after")["status"] == "skipped", "retry ran blocked stage")
        pending = self.publish("cancel", gate_config(35))
        snap = self.probe_ready(pending)
        self.api(self.route + f"/{snap['pipeline']['iid']}/cancel-pending", "POST", {})
        after = self.settled(pending)
        require(select_job(after, "probe")["status"] == "success" and
                select_job(after, "after")["status"] == "canceled" and
                after["pipeline"]["status"] == "canceled", "cancel-pending did not preserve running job")

    def core_outage_finish(self):
        # A script-only stage precedes real builds/deploy. No registry export is
        # expected during the outage; this isolates finish delivery from image push.
        release = self.publish("core-outage", gate_config(55, self.demo_config))
        snap = self.probe_ready(release)
        job = select_job(snap, "probe")
        attempt_number(job)
        self.idle(allow_owned=True)
        pattern = re.compile(r"\bjob " + str(job["id"]) + r" script finished\b")
        def finished_in_runner():
            return bool(pattern.search(self.kubectl("logs", "deployment/" + self.roles["runner"],
                                                    "-c", "runner", "--since=5m", timeout=15)))
        require(not finished_in_runner(), "probe already completed")
        with self.stopped("core"):
            require(not finished_in_runner(), "probe completed before core was fully stopped")
            wait_for("runner finished while core unavailable", finished_in_runner, 60, 1)
            self.report["observations"].append({"at": now(), "scenario": "core-outage-finish",
                                                "runner_job": job["id"],
                                                "evidence": "runner script completion observed with all core pods absent"})
            self.save()
        after = self.settled(release)
        self.acceptance.verify_runs([after])
        require(attempt_number(select_job(after, "probe")) == attempt_number(job),
                "probe was reexecuted instead of recovering its completion")
        self.live(release)

    def runner_loss(self):
        release = self.publish("runner-loss", gate_config(100, self.demo_config))
        snap = self.probe_ready(release)
        job = select_job(snap, "probe")
        attempt_number(job)
        self.idle(allow_owned=True)
        # Stop core first so even a graceful Runner termination cannot report an
        # invented result. Restore core while Runner remains stopped, then let
        # the normal lease janitor classify the lost assignment.
        try:
            with self.stopped("core"):
                self.scale_down("runner")
            interrupted = self.settled(release)
            lost = select_job(interrupted, "probe")
            require(lost["status"] == "interrupted", "lost assignment did not become interrupted")
            require(all(j["status"] == "skipped" and not j.get("started_at") for j in interrupted["jobs"]
                        if j["id"] != job["id"]), "work ran despite lost prerequisite")
        finally:
            self.restore("runner")
        attempt_number(lost)
        self.retry(interrupted, lost)
        final = self.await_run(release, lambda s: terminal(s) and
                               new_retry_attempt(lost, select_job(s, "probe")),
                               "retried interrupted pipeline")
        self.acceptance.verify_runs([final])
        self.live(release)

    def deploy_module_loss(self):
        release = self.publish("module-loss", slow=True)
        def applying(snap):
            deploy = select_job(snap, "deploy")
            require(deploy["status"] in ACTIVE, "module fault window missed")
            if deploy["status"] != "running":
                return False
            d = self.kjson("get", "deployment", "demo-multi", namespace=self.args.demo_namespace)
            images = [c["image"] for c in d["spec"]["template"]["spec"]["containers"]]
            digests = [(j.get("build") or {}).get("digest") for j in snap["jobs"] if j["stage"] == "build"]
            return len(digests) == 2 and all(x and any(x in image for image in images) for x in digests)
        self.await_run(release, applying, "module actively rolling out demo")
        self.idle(allow_owned=True)
        with self.stopped("deploy"):
            # Ensure no false successful completion while the deployment module is absent.
            after = self.settled(release)
            require(select_job(after, "deploy")["status"] in {"failed","interrupted","abandoned"},
                    "module loss did not produce an honest failure/interruption")
        # Kubernetes may continue reconciling its already-applied manifests.
        # Record the observed state; do not retry an uncertain deploy in place.
        self.kubectl("rollout", "status", "deployment/demo-multi", "--timeout=300s",
                     namespace=self.args.demo_namespace, timeout=320)
        self.report["module_loss_observed"] = {
            "images": [c["image"] for c in self.kjson("get", "deployment", "demo-multi",
                       namespace=self.args.demo_namespace)["spec"]["template"]["spec"]["containers"]],
            "jobs": [{"name": j["metadata"]["name"], "active": j.get("status", {}).get("active", 0)}
                     for j in self.kjson("get", "jobs", namespace=self.args.demo_namespace)["items"]]}
        self.save()
        require(not any(j["active"] for j in self.report["module_loss_observed"]["jobs"]),
                "demo migration jobs still active; refusing recovery push")

    def final_release(self):
        release = self.publish("final")
        snap = self.settled(release)
        self.acceptance.verify_runs([snap])
        self.live(release)

    def run(self):
        names = selected_scenarios(self.args.faults, self.args.scenario)
        try:
            self.preflight()
            for name in names:
                self.idle()
                print("\n==", name, "==", flush=True)
                self.report["scenarios"][name] = {"status": "RUNNING", "started": now()}
                self.save()
                try:
                    getattr(self, name.replace("-", "_"))()
                except BaseException as e:
                    self.report["scenarios"][name].update(status="FAIL", reason=str(e), finished=now())
                    raise
                else:
                    self.report["scenarios"][name].update(status="PASS", finished=now())
                    print("PASS:", name, flush=True)
                finally:
                    self.save()
        except BaseException as e:
            self.report["failure"] = str(e) or type(e).__name__
            raise
        finally:
            for role in ("core", "runner", "deploy"):
                if role not in self.roles:
                    continue
                try:
                    self.restore(role)
                except Exception as e:
                    self.report.setdefault("restore_errors", []).append(str(e))
                    print("RESTORE FAILED:", e, file=sys.stderr)
            for name in SCENARIOS:
                self.report["scenarios"].setdefault(name, {"status": "SKIPPED"})
            self.report["finished"] = now()
            self.report["status"] = ("FAIL" if self.report.get("failure") or
                                     self.report["restoration_pending"] or
                                     any(self.report["scenarios"][n]["status"] != "PASS" for n in names)
                                     else "PASS")
            self.save()
        require(not self.report["restoration_pending"], "service restoration incomplete")


def selected_scenarios(faults, requested=None):
    available = SCENARIOS if faults else ("burst", "retry-and-cancel", "final-release")
    if not requested:
        return available
    require(all(name in available for name in requested),
            "selected scenario requires --faults")
    return tuple(name for name in available if name in requested)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="allow sandbox pushes")
    parser.add_argument("--faults", action="store_true", help="allow shared service outages on exclusive test instance")
    parser.add_argument("--scenario", action="append", choices=SCENARIOS,
                        help="run only selected scenarios; repeat to select multiple")
    parser.add_argument("--allow-legacy-retry-evidence", action="store_true",
                        help="allow timestamp-based retry evidence if API lacks attempt_no (non-fault tests only)")
    parser.add_argument("--expect-host", help="explicit confirmation of the test host")
    parser.add_argument("--kubeconfig")
    parser.add_argument("--context")
    parser.add_argument("--namespace", default="dogit")
    parser.add_argument("--demo-namespace", default="dogit-demo-multi")
    parser.add_argument("--url", default="https://code47.ru")
    parser.add_argument("--demo-url", default="https://demo.code47.ru")
    parser.add_argument("--remote", default="ssh://git@code47.ru:2222/sandbox.git")
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--verify-report", type=Path,
                        help="run only the final frontend/API smoke check from an existing JSON report; creates no pushes")
    args = parser.parse_args()
    selected_scenarios(args.faults, args.scenario)
    require(not (args.faults and args.allow_legacy_retry_evidence),
            "legacy retry evidence is not sufficient for fault tests")
    if args.verify_report:
        require(args.verify_report.is_file(), "report file does not exist: " + str(args.verify_report))
        previous = json.loads(args.verify_report.read_text(encoding="utf-8"))
        releases = previous.get("releases", [])
        require(bool(releases) and bool(releases[-1].get("version")),
                "report has no last release version to verify")
        curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
        require(curl, "native curl is required")
        suite = object.__new__(Suite)
        suite.curl = curl
        suite.args = args
        suite.live(releases[-1])
        print("SMOKE TEST PASSED:", releases[-1]["version"], flush=True)
        return 0
    require(args.execute, "use --execute to authorize test pushes")
    origin, remote, demo = map(urlsplit, (args.url.rstrip("/"), args.remote, args.demo_url.rstrip("/")))
    require(origin.scheme == "https" and origin.hostname and not any(
        (origin.username,origin.password,origin.path,origin.query,origin.fragment)), "invalid Dogit HTTPS origin")
    require(remote.scheme == "ssh" and remote.hostname == origin.hostname and remote.path == "/sandbox.git"
            and not any((remote.password,remote.query,remote.fragment)), "remote must be the sandbox repository")
    require(demo.scheme in ("https","http") and demo.hostname and not any(
        (demo.username,demo.password,demo.path,demo.query,demo.fragment)), "invalid demo origin")
    require(args.timeout >= 240, "timeout must allow the lease janitor to run")
    if args.faults:
        require(args.kubeconfig and Path(args.kubeconfig).is_file() and args.expect_host == origin.hostname,
                "faults require an existing --kubeconfig and matching --expect-host")
        require(args.namespace != args.demo_namespace, "separate demo namespace required")
    report = args.report or ROOT / "ci-test-reports" / ("chaos-" + uuid.uuid4().hex[:12] + ".json")
    require(not report.exists(), "report already exists; choose a fresh path")
    token = (os.environ.get("DOGIT_TOKEN") or getpass.getpass("Administrator Dogit PAT (api): ")).strip()
    require(bool(token), "PAT required")
    # Handle ordinary termination with the same finally restoration as Ctrl+C.
    def terminate(signum, frame):
        raise KeyboardInterrupt("termination requested")
    signal.signal(signal.SIGTERM, terminate)
    suite = Suite(args, token, report)
    try:
        suite.run()
    finally:
        print("Report:", report, flush=True)
        if suite.report["restoration_pending"]:
            print("MANUAL RESTORE REQUIRED (verify the same context and Deployment UID):", flush=True)
            for name, count in suite.report["restoration_pending"].items():
                print(subprocess.list2cmdline(suite.kube + ["-n", args.namespace, "scale",
                      "deployment/" + name, "--current-replicas=0", f"--replicas={count}"]), flush=True)
    print("ALL SELECTED SCENARIOS PASSED", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        sys.exit(130)
    except Exception as error:
        print("FAIL:", error, file=sys.stderr)
        sys.exit(1)

#!/usr/bin/env python3
"""Update an existing Dogit test stand without reapplying infrastructure.

Linux / WSL: python3 .kube/update.py --kubeconfig ~/cluster.yaml --expect-host code47.ru --ssh root@code47.ru
PowerShell:  python .kube/update.py --kubeconfig C:/path/cluster.yaml --expect-host code47.ru --ssh root@code47.ru
Add --plan to inspect the target without building, pushing or changing anything.

Requires Python 3, Git, Docker with Buildx and kubectl. Direct mode uses SSH
with access to K3s on a single node; registry mode requires write access. Uses the current working tree, including
uncommitted changes. Does not pull Git or deploy the sandbox project.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
MODULES = {
    "module-runner", "module-deploy-kubernetes", "module-registry",
    "module-registry-composer", "module-notify-telegram", "module-cache-demo",
}


def run(*args, capture=False):
    return subprocess.run(
        args, cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def ssh_command(destination, command):
    # Requires an SSH key; non-root users need passwordless sudo for K3s.
    remote = 'if [ "$(id -u)" = 0 ]; then exec k3s ' + command + '; else exec sudo -n k3s ' + command + '; fi'
    return ["ssh", "-T", "-o", "BatchMode=yes", destination, remote]


def ssh(destination, command, capture=False):
    return run(*ssh_command(destination, command), capture=capture)


def repository(image):
    name = image.split("@", 1)[0]
    if ":" in name.rsplit("/", 1)[-1]:
        name = name.rsplit(":", 1)[0]
    if not name:
        raise ValueError(f"Invalid image: {image}")
    return name


def module_binary(container):
    """Recognize explicitly launched Dogit modules even in custom deployments."""
    command = container.get("command") or []
    if not command:
        return None
    binary = command[0].rsplit("/", 1)[-1]
    return binary if binary in MODULES else None


def module_alias(deployment, container):
    """Recognize the separately packaged registry modules in the existing stand.

    Their container is named 'module' and their executable can be supplied by
    the old image's ENTRYPOINT, not by the Pod spec. The shared app image has
    a different ENTRYPOINT, so the update must also set the module executable.
    """
    if container.get("name") != "module":
        return None
    for binary in ("module-registry", "module-registry-composer"):
        if (deployment == binary or deployment.endswith("-" + binary)) and (
                repository(container["image"]).rsplit("/", 1)[-1] in
                ("dogit-" + binary, binary, "app")
                or module_binary(container) == binary):
            return binary
    return None


def module_launch_patch(container, binary):
    """Keep shell startup logic (including registration-token loading)."""
    command = container.get("command") or []
    arguments = container.get("args") or []
    executable = "/usr/local/bin/" + binary

    def rewrite(value):
        # Dedicated images sometimes install the module binary at /module-registry.
        # Keep the wrapper and its arguments, only normalize the binary location.
        # Consume the complete path, including any repeated prefixes left by
        # older updaters. Applying this patch twice must produce the same result.
        return re.sub(r"(?<![\w/.-])(?:(?:/usr/local/bin)+/|/app/|/)?"
                      + re.escape(binary) + r"(?![\w/.-])", executable, value)

    if command and command[0].rsplit("/", 1)[-1] in ("sh", "bash", "ash"):
        if command[0].rsplit("/", 1)[-1] == "bash":
            raise ValueError(f"{binary}: bash wrapper needs manual review (shared image has sh).")
        if not any(binary in value for value in command[1:] + arguments):
            raise ValueError(f"{binary}: shell wrapper has no recognizable executable; inspect before updating.")
        return {"command": ["/bin/sh"] + [rewrite(value) for value in command[1:]],
                "args": [rewrite(value) for value in arguments]}
    if command and command[0].rsplit("/", 1)[-1] != binary:
        raise ValueError(f"{binary}: unrecognized startup command; inspect before updating.")
    # A dedicated image's implicit ENTRYPOINT is not inherited by the app image.
    return {"command": [executable], "args": arguments}


def registry_launch_recovery(current, replicasets):
    """Repair a malformed wrapper or recover a lost one from owned revision history."""
    name = current["metadata"]["name"]
    pod = current["spec"]["template"]["spec"]
    container = next((c for c in pod.get("containers", []) if c["name"] == "module"), None)
    if not container:
        return None
    binary = module_alias(name, container)
    if not binary:
        return None
    command = container.get("command") or []
    # The current wrapper may still be intact but its executable path may have
    # accumulated prefixes. Repair that directly without consulting old revisions.
    if command and command[0].rsplit("/", 1)[-1] in ("sh", "ash"):
        patch = module_launch_patch(container, binary)
        if patch["command"] != command or patch["args"] != (container.get("args") or []):
            return {"name": container["name"], **patch}
        return None
    if command != ["/usr/local/bin/" + binary]:
        return None
    uid = current["metadata"]["uid"]
    candidates = []
    for rs in replicasets:
        if not any(o.get("uid") == uid and o.get("kind") == "Deployment"
                   and o.get("controller") for o in rs["metadata"].get("ownerReferences", [])):
            continue
        for old in rs["spec"]["template"]["spec"].get("containers", []):
            command = old.get("command") or []
            if old["name"] != container["name"] or not command:
                continue
            if command[0].rsplit("/", 1)[-1] not in ("sh", "ash"):
                continue
            # The faulty update replaced only command, so the script arguments
            # must still match. Never restore an unrelated historical wrapper.
            if (old.get("args") or []) != (container.get("args") or []):
                continue
            revision = int(rs["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision", "0"))
            candidates.append((revision, old))
    if not candidates:
        return None
    _, old = max(candidates, key=lambda entry: entry[0])
    return {"name": container["name"], **module_launch_patch(old, binary)}


def repair_registry_launch(kube, deployments, targets, plan, timeout):
    replicasets = json.loads(run(*kube, "get", "replicasets", "-o", "json", capture=True))["items"]
    repairs = {}
    for item in deployments:
        name = item["metadata"]["name"]
        if name not in targets:
            continue
        patch = registry_launch_recovery(item, replicasets)
        if patch:
            repairs[name] = patch
            print(f"{name}: repair registry module startup wrapper, keep current image", flush=True)
    if not repairs:
        raise ValueError("No repairable registry startup wrapper found. Inspect container logs and launch configuration.")
    if plan:
        return
    for name in repairs:
        run(*kube, "auth", "can-i", "patch", f"deployment/{name}")
    for name, patch in repairs.items():
        with tempfile.TemporaryDirectory(prefix="dogit-repair-") as directory:
            patch_file = Path(directory) / "patch.json"
            patch_file.write_text(json.dumps({"spec": {"template": {"spec": {"containers": [patch]}}}}), encoding="utf-8")
            run(*kube, "patch", "deployment", name, "--type=strategic", "--patch-file", str(patch_file))
        run(*kube, "rollout", "status", f"deployment/{name}", "--timeout", timeout)
        check_stable(kube, name)
    print("Registry startup recovery completed.", flush=True)


def check_stable(kube, deployment, timeout=60, stable=20):
    """Require the current Deployment's replicas to stay ready without restarting."""
    deadline = time.monotonic() + timeout
    since = None
    previous = None
    while time.monotonic() < deadline:
        current = json.loads(run(*kube, "get", "deployment", deployment, "-o", "json", capture=True))
        selector = current["spec"]["selector"]
        labels = selector.get("matchLabels", {})
        if not labels or selector.get("matchExpressions"):
            raise ValueError(f"{deployment}: unsupported selector for stability check.")
        query = ",".join(f"{key}={value}" for key, value in labels.items())
        pods = json.loads(run(*kube, "get", "pods", "-l", query, "-o", "json", capture=True))["items"]
        desired = current["spec"].get("replicas", 1)
        active = [p for p in pods if not p["metadata"].get("deletionTimestamp")]
        healthy = len(active) == desired
        signature = []
        failures = []
        for p in active:
            statuses = p.get("status", {}).get("containerStatuses", [])
            expected = {c["name"] for c in p["spec"]["containers"]}
            if {c["name"] for c in statuses} != expected:
                healthy = False
            for c in statuses:
                state = c.get("state", {})
                if not c.get("ready") or "running" not in state:
                    healthy = False
                reason = state.get("waiting", {}).get("reason") or state.get("terminated", {}).get("reason")
                if reason:
                    failures.append(f"{p['metadata']['name']}/{c['name']}: {reason}")
                signature.append((p["metadata"]["uid"], c["name"], c.get("restartCount", 0)))
        signature = sorted(signature)
        now = time.monotonic()
        if healthy:
            if signature != previous or since is None:
                since = now
            if now - since >= stable:
                print(f"{deployment}: all containers stayed ready for {stable}s", flush=True)
                return
        else:
            since = None
            if failures:
                print(f"{deployment}: " + "; ".join(failures), flush=True)
        previous = signature
        time.sleep(3)
    raise ValueError(f"{deployment}: containers did not remain ready; inspect kubectl logs.")


def discover(deployments):
    """Match the plain manifests and Helm release names, not arbitrary pods."""
    candidates = []
    for item in deployments:
        name = item["metadata"]["name"]
        pod = item["spec"]["template"]["spec"]
        regular = {c["name"]: c["image"] for c in pod.get("containers", [])}
        if "app" in regular and (name == "app" or name.endswith("-app")):
            candidates.append((name, regular["app"]))
    if len(candidates) != 1:
        raise ValueError("Expected exactly one Dogit app deployment; check namespace/--selector.")
    app, app_image = candidates[0]
    prefix = app[:-3]
    targets = {}
    repos = {"app": repository(app_image)}
    for item in deployments:
        name = item["metadata"]["name"]
        pod = item["spec"]["template"]["spec"]
        regular = {c["name"]: c["image"] for c in pod.get("containers", [])}
        if name == app:
            roles = {"app": "app"}
        elif name == prefix + "web" and "web" in regular:
            roles = {"web": "web"}
        elif name in {prefix + module for module in MODULES}:
            roles = {c["name"]: "app" for c in pod.get("containers", [])
                     if c["name"] in MODULES or module_binary(c) or module_alias(name, c)}
            if name == prefix + "module-runner" and "runner" in regular:
                roles["runner"] = "runner"
        elif name == prefix + "runner" and "runner" in regular:
            roles = {"runner": "runner"}
        else:
            # Some modules are installed outside the Helm chart. Do not silently
            # skip a Dogit binary merely because its Deployment has a custom name.
            roles = {c["name"]: "app" for c in pod.get("containers", [])
                     if module_binary(c) or module_alias(name, c)}
        if not roles:
            if name in {prefix + "module-registry", prefix + "module-registry-composer",
                        "module-registry", "module-registry-composer"}:
                raise ValueError(f"{name}: registry module exists but its container was not recognized.")
            continue
        for c in pod.get("containers", []) + pod.get("initContainers", []):
            if c["name"] in ("registration-token", "route-generator"):
                roles[c["name"]] = "app"
        for container, role in roles.items():
            if role in ("web", "runner"):
                repo = repository(regular[container])
                if role in repos and repos[role] != repo:
                    raise ValueError(f"Multiple {role} repositories; select a single stand.")
                repos[role] = repo
        if name in (app, prefix + "web") and item["spec"].get("replicas", 1) == 0:
            raise ValueError(f"{name} has zero replicas; cannot verify a live test stand.")
        targets[name] = roles
    if "web" not in repos:
        raise ValueError("Dogit web deployment not found; refusing a partial update.")
    return app, prefix + "web", repos, targets


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--kubeconfig")
    parser.add_argument("--context")
    parser.add_argument("--namespace", "-n", default=os.environ.get("DOGIT_NAMESPACE", "dogit"))
    parser.add_argument("--expect-host", help="Require this hostname on an Ingress in the namespace.")
    parser.add_argument("--selector", help="Deployment label selector for a single Helm release.")
    parser.add_argument("--app-repository")
    parser.add_argument("--web-repository")
    parser.add_argument("--runner-repository")
    parser.add_argument("--ssh", help="SSH destination, e.g. root@code47.ru; imports directly into single-node K3s.")
    parser.add_argument("--registry", action="store_true", help="Use registry push instead of direct SSH import.")
    parser.add_argument("--platform", help="Docker build platform, e.g. linux/amd64.")
    parser.add_argument("--timeout", default="300s", help="Rollout timeout per deployment.")
    parser.add_argument("--plan", action="store_true", help="Read-only preview.")
    parser.add_argument("--repair-registry-launch", action="store_true",
                        help="Normalize registry launch paths or restore matching historical wrappers without rebuilding images.")
    args = parser.parse_args()
    if not (args.kubeconfig or args.context or os.environ.get("KUBECONFIG")):
        parser.error("Specify --kubeconfig, --context or KUBECONFIG explicitly.")

    if not args.registry and not args.ssh:
        args.ssh = os.environ.get("DOGIT_SSH")
    if args.registry and args.ssh:
        parser.error("--registry and --ssh are mutually exclusive.")
    if not args.registry and not args.ssh and not args.repair_registry_launch:
        parser.error("Choose --ssh root@code47.ru (direct K3s import) or --registry.")
    if args.ssh and (not re.fullmatch(r"[A-Za-z0-9_.@:-]+", args.ssh) or args.ssh.startswith("-")):
        parser.error("Invalid SSH destination.")
    if args.ssh and not args.expect_host:
        parser.error("Direct K3s import requires --expect-host.")
    base = ["kubectl"]
    if args.kubeconfig:
        base += ["--kubeconfig", str(Path(args.kubeconfig).expanduser().resolve())]
    context = args.context or run(*base, "config", "current-context", capture=True).strip()
    if not context:
        raise ValueError("No Kubernetes context.")
    base += ["--context", context]
    kube = base + ["--namespace", args.namespace]
    cfg = json.loads(run(*base, "config", "view", "-o", "json", capture=True))
    cluster = next(c["context"]["cluster"] for c in cfg["contexts"] if c["name"] == context)
    server = next(c["cluster"]["server"] for c in cfg["clusters"] if c["name"] == cluster)
    print(f"Target: {context} ({server}), namespace {args.namespace}", flush=True)

    ingress = json.loads(run(*kube, "get", "ingress", "-o", "json", capture=True))
    hosts = sorted({rule["host"] for obj in ingress["items"]
                    for rule in obj.get("spec", {}).get("rules", []) if rule.get("host")})
    print("Ingress hosts:", ", ".join(hosts) or "(none)", flush=True)
    if args.expect_host and args.expect_host not in hosts:
        raise ValueError(f"Expected host {args.expect_host!r} is not in this namespace.")

    query = kube + ["get", "deployments", "-o", "json"]
    if args.selector:
        query += ["--selector", args.selector]
    deployments = json.loads(run(*query, capture=True))["items"]
    app, web, repos, targets = discover(deployments)
    if args.repair_registry_launch:
        if not args.expect_host:
            parser.error("--repair-registry-launch requires --expect-host.")
        repair_registry_launch(kube, deployments, targets, args.plan, args.timeout)
        return
    for role in ("app", "web", "runner"):
        override = getattr(args, role + "_repository")
        if override and role in repos:
            repos[role] = override

    if args.ssh:
        if any(getattr(args, role + "_repository") for role in repos):
            parser.error("Repository overrides are only for --registry.")
        repos = {role: "docker.io/dogit-local/" + role for role in repos}
        nodes = json.loads(run(*base, "get", "nodes", "-o", "json", capture=True))["items"]
        if len(nodes) != 1:
            raise ValueError("Direct image import requires exactly one Kubernetes node.")
        node = nodes[0]
        if not any(c["type"] == "Ready" and c["status"] == "True"
                   for c in node["status"]["conditions"]):
            raise ValueError("The Kubernetes node is not Ready.")
        platform = "linux/" + node["status"]["nodeInfo"]["architecture"]
        if args.platform and args.platform != platform:
            raise ValueError("Requested platform does not match the Kubernetes node.")
        args.platform = platform
        print(f"Transport: SSH to {args.ssh}; node {node['metadata']['name']}; {platform}", flush=True)
    else:
        if any(repo.startswith("docker.io/dogit-local/") for repo in repos.values()):
            parser.error("Specify writable repository overrides when switching from SSH to registry mode.")
        print("Transport: registry push", flush=True)

    commit = run("git", "rev-parse", "--short=12", "HEAD", capture=True).strip()
    dirty = bool(run("git", "status", "--porcelain", capture=True).strip())
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    build_id = f"{commit}{'-dirty' if dirty else ''}-{stamp}-{uuid.uuid4().hex[:8]}"
    tags = {role: f"{repo}:test-{role}-{build_id}" for role, repo in repos.items()}
    ordered = [app] + sorted(set(targets) - {app, web}) + [web]

    print("Source:", commit, "(includes local changes)" if dirty else "", flush=True)
    registry_targets = [name for name, roles in targets.items()
                        if any(c == "module-registry" for c in roles)
                        or any((module_binary(c) or module_alias(name, c)) == "module-registry"
                               for item in deployments if item["metadata"]["name"] == name
                               for c in item["spec"]["template"]["spec"].get("containers", []))]
    print("Registry proxy targets:", ", ".join(registry_targets) or
          "NONE (registry may be installed in another namespace or external)", flush=True)
    for name in ordered:
        print(f"  {name}: " + ", ".join(f"{c}={tags[r]}" for c, r in targets[name].items()), flush=True)
    if args.plan:
        return
    for name in ordered:
        run(*kube, "auth", "can-i", "patch", f"deployment/{name}")

    if args.ssh:
        remote_nodes = json.loads(ssh(args.ssh, "kubectl get nodes -o json", capture=True))["items"]
        if len(remote_nodes) != 1 or remote_nodes[0]["metadata"]["uid"] != node["metadata"]["uid"]:
            raise ValueError("SSH host is not the selected K3s cluster.")
        ssh(args.ssh, "ctr -n k8s.io images ls -q", capture=True)

    pinned = {}
    # Do not change deployments until every required image is available.
    for role, tag in tags.items():
        cmd = ["docker", "buildx", "build", "--load", "--provenance=false", "-t", tag]
        if args.platform:
            cmd += ["--platform", args.platform]
        if role == "runner":
            cmd += ["--build-arg", f"VERSION={build_id}"]
        run(*cmd, str(ROOT if role == "app" else ROOT / role))
        if args.ssh:
            pinned[role] = tag
            continue
        run("docker", "push", tag)
        digest = run("docker", "buildx", "imagetools", "inspect", tag,
                     "--format", "{{.Manifest.Digest}}", capture=True).strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError(f"Could not resolve an immutable digest for {tag}: {digest!r}")
        pinned[role] = f"{repos[role]}@{digest}"

    if args.ssh:
        # Docker save produces a binary archive. Never pipe through PowerShell or
        # a text-mode subprocess. Stream a temporary file directly to OpenSSH.
        with tempfile.TemporaryDirectory(prefix="dogit-images-") as directory:
            archive = Path(directory) / "images.tar"
            run("docker", "save", "-o", str(archive), *tags.values())
            print("Importing images into K3s over SSH...", flush=True)
            with archive.open("rb") as stream:
                subprocess.run(ssh_command(args.ssh, "ctr -n k8s.io images import -"),
                               stdin=stream, check=True, cwd=ROOT)
        installed = set(ssh(args.ssh, "ctr -n k8s.io images ls -q", capture=True).splitlines())
        missing = set(tags.values()) - installed
        if missing:
            raise ValueError("Images not found in containerd: " + ", ".join(sorted(missing)))

    # Core first (including its startup migrations); then modules, then the UI.
    # Updating only images leaves Services, Secrets, Ingress, PVCs and DB intact.
    for name in ordered:
        current = json.loads(run(*kube, "get", "deployment", name, "-o", "json", capture=True))
        pod = current["spec"]["template"]["spec"]
        policy = "Never" if args.ssh else "IfNotPresent"
        patch = {}
        for field in ("containers", "initContainers"):
            entries = [
                {"name": c["name"], "image": pinned[targets[name][c["name"]]],
                 "imagePullPolicy": policy}
                for c in pod.get(field, []) if c["name"] in targets[name]
            ]
            for entry in entries:
                container = next(c for c in pod[field] if c["name"] == entry["name"])
                binary = module_alias(name, container)
                if binary:
                    entry.update(module_launch_patch(container, binary))
            if entries:
                patch[field] = entries
        if sum(len(entries) for entries in patch.values()) != len(targets[name]):
            raise ValueError(f"{name}: containers changed since the plan.")
        # A patch file avoids Windows command-line JSON escaping issues.
        with tempfile.TemporaryDirectory(prefix="dogit-patch-") as directory:
            patch_file = Path(directory) / "patch.json"
            patch_file.write_text(json.dumps({"spec": {"template": {"spec": patch}}}), encoding="utf-8")
            run(*kube, "patch", "deployment", name, "--type=strategic", "--patch-file", str(patch_file))
        run(*kube, "rollout", "status", f"deployment/{name}", "--timeout", args.timeout)
        current = json.loads(run(*kube, "get", "deployment", name, "-o", "json", capture=True))
        pod = current["spec"]["template"]["spec"]
        actual = {c["name"]: (c["image"], c.get("imagePullPolicy")) for c in pod.get("containers", []) + pod.get("initContainers", [])}
        for c, role in targets[name].items():
            if actual.get(c) != (pinned[role], policy):
                raise ValueError(f"{name}/{c}: image was changed by another controller.")
    # A rollout can briefly pass before a process crashes. Check every updated
    # Deployment again after the full rollout rather than claiming success.
    for name in ordered:
        check_stable(kube, name)
    run(*kube, "get", "pods", "-o", "wide")
    print("Dogit image update complete. Test the site in the browser.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError, StopIteration) as error:
        print(f"Update stopped: {error}", file=sys.stderr)
        print("If rollout already started, some deployments may have been updated.", file=sys.stderr)
        sys.exit(1)

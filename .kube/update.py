#!/usr/bin/env python3
"""Update an existing Dogit test stand without reapplying infrastructure.

Linux / WSL: python3 .kube/update.py --kubeconfig ~/cluster.yaml --expect-host code47.ru --ssh root@code47.ru
PowerShell:  python .kube/update.py --kubeconfig C:/path/cluster.yaml --expect-host code47.ru --ssh root@code47.ru
Add --plan to inspect the target without building, pushing or changing anything.

Requires Python 3, Git, Docker with Buildx and kubectl. Direct mode uses SSH\nwith access to K3s on a single node; registry mode requires write access. Uses the current working tree, including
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
            roles = {c: "app" for c in regular if c in MODULES}
            if name == prefix + "module-runner" and "runner" in regular:
                roles["runner"] = "runner"
        elif name == prefix + "runner" and "runner" in regular:
            roles = {"runner": "runner"}
        else:
            continue
        if not roles:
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
    parser.add_argument("--ssh", default=os.environ.get("DOGIT_SSH"), help="SSH destination, e.g. root@code47.ru; imports directly into single-node K3s.")
    parser.add_argument("--registry", action="store_true", help="Use registry push instead of direct SSH import.")
    parser.add_argument("--platform", help="Docker build platform, e.g. linux/amd64.")
    parser.add_argument("--timeout", default="300s", help="Rollout timeout per deployment.")
    parser.add_argument("--plan", action="store_true", help="Read-only preview.")
    args = parser.parse_args()
    if not (args.kubeconfig or args.context or os.environ.get("KUBECONFIG")):
        parser.error("Specify --kubeconfig, --context or KUBECONFIG explicitly.")

    if args.registry and args.ssh:
        parser.error("--registry and --ssh are mutually exclusive.")
    if not args.registry and not args.ssh:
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
    app, web, repos, targets = discover(json.loads(run(*query, capture=True))["items"])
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
        print("Transport: registry push", flush=True)

    commit = run("git", "rev-parse", "--short=12", "HEAD", capture=True).strip()
    dirty = bool(run("git", "status", "--porcelain", capture=True).strip())
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    build_id = f"{commit}{'-dirty' if dirty else ''}-{stamp}-{uuid.uuid4().hex[:8]}"
    tags = {role: f"{repo}:test-{role}-{build_id}" for role, repo in repos.items()}
    ordered = [app] + sorted(set(targets) - {app, web}) + [web]

    print("Source:", commit, "(includes local changes)" if dirty else "", flush=True)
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
        cmd = ["docker", "build", "--provenance=false", "-t", tag]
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
        if args.ssh:
            current = json.loads(run(*kube, "get", "deployment", name, "-o", "json", capture=True))
            pod = current["spec"]["template"]["spec"]
            patch = {}
            for field in ("containers", "initContainers"):
                entries = [
                    {"name": c["name"], "image": pinned[targets[name][c["name"]]],
                     "imagePullPolicy": "Never"}
                    for c in pod.get(field, []) if c["name"] in targets[name]
                ]
                if entries:
                    patch[field] = entries
            run(*kube, "patch", "deployment", name, "--type=strategic", "-p",
                json.dumps({"spec": {"template": {"spec": patch}}}))
        else:
            current = json.loads(run(*kube, "get", "deployment", name, "-o", "json", capture=True))
            pod = current["spec"]["template"]["spec"]
            patch = {}
            for field in ("containers", "initContainers"):
                entries = [
                    {"name": c["name"], "image": pinned[targets[name][c["name"]]],
                     "imagePullPolicy": "IfNotPresent"}
                    for c in pod.get(field, []) if c["name"] in targets[name]
                ]
                if entries:
                    patch[field] = entries
            run(*kube, "patch", "deployment", name, "--type=strategic", "-p",
                json.dumps({"spec": {"template": {"spec": patch}}}))
        run(*kube, "rollout", "status", f"deployment/{name}", "--timeout", args.timeout)
        current = json.loads(run(*kube, "get", "deployment", name, "-o", "json", capture=True))
        pod = current["spec"]["template"]["spec"]
        actual = {c["name"]: c["image"] for c in pod.get("containers", []) + pod.get("initContainers", [])}
        for c, role in targets[name].items():
            if actual.get(c) != pinned[role]:
                raise ValueError(f"{name}/{c}: image was changed by another controller.")
    run(*kube, "get", "pods", "-o", "wide")
    print("Dogit image update complete. Test the site in the browser.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError, StopIteration) as error:
        print(f"Update stopped: {error}", file=sys.stderr)
        print("If rollout already started, some deployments may have been updated.", file=sys.stderr)
        sys.exit(1)

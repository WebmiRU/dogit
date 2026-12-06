#!/usr/bin/env python3
"""Configure the acceptance demo on the existing code47.ru K3s stand.

No image builds, no new repository, no new cluster. Uses DOGIT_TOKEN (admin)
and the explicitly selected kubeconfig. Run before deploy.py.
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import build_opener, ProxyHandler, Request, HTTPRedirectHandler

HOST = "code47.ru"
BASE = "https://" + HOST
PROJECT = "sandbox"
PLACE = "demo-multi"
NAMESPACE = "dogit-demo-multi"
DOGIT_NAMESPACE = "dogit"
ROLE = "dogit-demo-multi-jobs"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_rows(answer):
    for setting in answer.get("settings", []):
        if setting["key"] == "clusters":
            rows = setting["value"]
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError("Invalid project clusters setting")
            return rows
    return []


def prepare_rows(answer):
    """Only modify the demo row; never persist inherited rows or credentials."""
    inherited = answer.get("inherited", {}).get("clusters", [])
    if any(row.get("name") == PLACE for row in inherited):
        raise ValueError("A demo-multi place already exists above the project; review it instead of creating a second destination.")
    rows = local_rows(answer)
    matches = [row for row in rows if row.get("name") == PLACE]
    if len(matches) > 1:
        raise ValueError("More than one demo-multi place; refusing an ambiguous deployment.")
    if matches:
        old = matches[0]
        if old.get("default_namespace") not in (None, "", NAMESPACE):
            raise ValueError("Existing demo-multi place points to a different namespace.")
        if old.get("kubeconfig") or old.get("context") or old.get("in_cluster") is False:
            raise ValueError("Existing demo-multi place uses a different cluster configuration; review manually.")
        desired = {**old, "name": PLACE, "default_namespace": NAMESPACE,
                   "in_cluster": True, "enabled": True, "auto_deploy": True}
        result = [desired if row is old else row for row in rows]
    else:
        result = rows + [{"name": PLACE, "default_namespace": NAMESPACE,
                          "in_cluster": True, "enabled": True, "auto_deploy": True}]
    return rows, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kubeconfig", required=True, help="Explicit kubeconfig for code47.ru")
    parser.add_argument("--plan", action="store_true", help="Only inspect and print the intended changes")
    args = parser.parse_args()
    kubeconfig = Path(args.kubeconfig).expanduser().resolve(strict=True)
    kube = ["kubectl", "--kubeconfig", str(kubeconfig)]

    def kubectl(*params, data=None, check=True):
        return subprocess.run([*kube, *params], input=data, text=True,
                              capture_output=True, check=check)

    def get(*params):
        return json.loads(kubectl(*params, "-o", "json").stdout)

    # Guard the explicitly selected cluster before any mutation.
    ingress = get("-n", DOGIT_NAMESPACE, "get", "ingress")
    hosts = {rule.get("host") for item in ingress["items"] for rule in item["spec"].get("rules", [])}
    if not {HOST, "docker." + HOST}.issubset(hosts):
        raise ValueError("Selected cluster does not contain the expected Dogit and registry ingresses.")
    deployment = get("-n", DOGIT_NAMESPACE, "get", "deployment", "dogit-module-deploy-kubernetes")
    account = deployment["spec"]["template"]["spec"].get("serviceAccountName")
    if not account or account == "default":
        raise ValueError("Deployment module has no dedicated service account.")
    get("-n", DOGIT_NAMESPACE, "get", "serviceaccount", account)
    identity = f"system:serviceaccount:{DOGIT_NAMESPACE}:{account}"

    token = (os.environ.get("DOGIT_TOKEN") or getpass.getpass("Dogit personal access token: ")).strip()
    if not token:
        raise ValueError("A token is required.")
    # This stand was diagnosed with a broken Windows proxy route. Connect
    # directly to the fixed HTTPS origin; never follow redirects.
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(BASE + "/api/v1" + path, data=data, method=method,
                      headers={"Authorization": "Bearer " + token,
                               "Accept": "application/json", "Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            return json.load(response)

    project = request("GET", "/projects/" + PROJECT)["project"]
    if project["path"] != PROJECT:
        raise ValueError("Unexpected project returned by Dogit.")
    modules = [m for m in request("GET", "/modules")["modules"]
               if m["kind"] == "deploy:kubernetes" and m.get("enabled")]
    if len(modules) != 1 or modules[0]["name"] != "kubernetes":
        raise ValueError("Expected exactly one enabled Kubernetes module named kubernetes.")
    module = modules[0]
    route = "/modules/" + quote(str(module["id"]), safe="") + "/settings"
    scope = "?scope=project&projectID=" + quote(str(project["id"]), safe="")
    answer = request("GET", route + scope)
    old, desired = prepare_rows(answer)
    registry = answer.get("resolved", {}).get("image_registry")
    existing_registry = answer.get("deploy_registries", {}).get(PLACE)
    if not (registry or existing_registry):
        raise ValueError("No inherited image_registry is configured for sandbox; select the registry before setup.")
    address = str(registry or existing_registry).removeprefix("https://").removeprefix("http://").rstrip("/")
    if address != "docker." + HOST:
        raise ValueError("Sandbox registry differs from docker.code47.ru; refusing to change it.")

    # The demo's manifests and pre/post Jobs must stay inside its own namespace.
    ns = kubectl("get", "namespace", NAMESPACE, "--ignore-not-found", "-o", "json")
    exists = bool(ns.stdout.strip())
    if exists and json.loads(ns.stdout)["metadata"].get("deletionTimestamp"):
        raise ValueError("Demo namespace is terminating.")
    print(f"Project: {PROJECT}; module: kubernetes; place: {PLACE}; namespace: {NAMESPACE}")
    print("Registry: docker.code47.ru (existing configuration; not modified)")
    print("Namespace:", "already exists" if exists else "will create")
    print("Project place:", "already configured" if old == desired else "will save")
    if args.plan:
        print("Read-only plan; no settings or resources changed.")
        return

    if not exists:
        kubectl("create", "namespace", NAMESPACE)

    def allowed(verb, resource):
        result = kubectl("-n", NAMESPACE, "auth", "can-i", verb, resource,
                         "--as", identity, check=False)
        return result.returncode == 0 and result.stdout.strip() == "yes"

    # Existing chart installations may lack batch/jobs permissions. Add a
    # namespace-local grant only, never modify the shared ClusterRole.
    verbs = ["get", "list", "watch", "create", "update", "patch", "delete"]
    if not all(allowed(verb, "jobs.batch") for verb in verbs):
        for kind in ("role", "rolebinding"):
            found = kubectl("-n", NAMESPACE, "get", kind, ROLE, "--ignore-not-found", "-o", "name").stdout.strip()
            if found:
                raise ValueError(f"{kind} {ROLE} already exists but job permissions are incomplete; review it manually.")
        resources = [
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role",
             "metadata": {"name": ROLE, "namespace": NAMESPACE},
             "rules": [{"apiGroups": ["batch"], "resources": ["jobs"], "verbs": verbs}]},
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
             "metadata": {"name": ROLE, "namespace": NAMESPACE},
             "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": ROLE},
             "subjects": [{"kind": "ServiceAccount", "name": account, "namespace": DOGIT_NAMESPACE}]},
        ]
        for resource in resources:
            kubectl("create", "-f", "-", data=json.dumps(resource))
        print("Granted pre/post Job permissions in the demo namespace only.")

    checks = [(verb, resource) for resource in ("deployments.apps", "configmaps", "services", "secrets", "ingresses.networking.k8s.io", "jobs.batch")
              for verb in ("get", "create", "patch")]
    checks += [("list", "pods"), ("get", "pods/log"), ("watch", "deployments.apps"),
               ("get", "jobs.batch"), ("delete", "jobs.batch"), ("watch", "jobs.batch")]
    missing = [f"{verb} {resource}" for verb, resource in checks if not allowed(verb, resource)]
    if missing:
        raise ValueError("Module lacks required permissions: " + ", ".join(missing))

    # Re-read immediately before saving the whole named list. The API does
    # not provide conditional writes; refuse if another edit was detected.
    latest = request("GET", route + scope)
    if local_rows(latest) != old or latest.get("inherited", {}).get("clusters") != answer.get("inherited", {}).get("clusters"):
        raise ValueError("Cluster settings changed during setup; run again.")
    if old != desired:
        request("PUT", route + "/bulk" + scope, {"values": {"clusters": desired}})
    final = request("GET", route + scope)
    actual, expected = prepare_rows(final)
    if actual != expected or final.get("deploy_registries", {}).get(PLACE) != "docker." + HOST:
        raise ValueError("Saved place or effective registry verification failed. Inspect sandbox deployment settings.")
    print("Demo place configured. Run python deploy.py to start the pipeline.")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        # Never print arbitrary API responses containing settings or secrets.
        print(f"Dogit API HTTP {error.code}; verify token and administrator rights.", file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as error:
        print("kubectl failed:", (error.stderr or "").strip() or error.returncode, file=sys.stderr)
        sys.exit(1)
    except (URLError, OSError, ValueError, KeyError) as error:
        print("Setup stopped:", error, file=sys.stderr)
        sys.exit(1)

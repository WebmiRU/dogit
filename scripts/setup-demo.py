#!/usr/bin/env python3
"""Configure the single public acceptance demo on the existing code47.ru K3s stand.

Reuses demo.code47.ru, migrates its Ingress/TLS secret into the isolated demo
namespace, and removes only the old Ingress. Run before deploy.py.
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
DEMO_HOST = "demo.code47.ru"
TLS_SECRET = "demo-code47-ru-tls"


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


def host_pattern_matches(pattern, host):
    if pattern == host:
        return True
    return (pattern.startswith("*.") and host.endswith(pattern[1:]) and
            host.count(".") == pattern.count("."))


def find_demo_ingress(items):
    matches = []
    for item in items:
        hosts = {rule.get("host") for rule in item.get("spec", {}).get("rules", [])}
        if DEMO_HOST in hosts:
            if hosts != {DEMO_HOST}:
                raise ValueError(
                    "Ingress " + item["metadata"].get("namespace", "?") + "/" +
                    item["metadata"]["name"] + " also serves other hostnames; refusing to remove it."
                )
            matches.append(item)
    if len(matches) > 1:
        names = [item["metadata"].get("namespace", "?") + "/" + item["metadata"]["name"]
                 for item in matches]
        raise ValueError("Multiple Ingress resources claim " + DEMO_HOST + ": " + ", ".join(names))
    if not matches:
        return None, None
    ingress = matches[0]
    tls_rows = [entry for entry in ingress.get("spec", {}).get("tls", [])
                if not entry.get("hosts") or any(
                    host_pattern_matches(pattern, DEMO_HOST) for pattern in entry.get("hosts", []))]
    if len(tls_rows) > 1:
        raise ValueError("Ingress has ambiguous TLS entries for " + DEMO_HOST)
    return ingress, (tls_rows[0].get("secretName") if tls_rows else None)


def validate_tls_secret(secret):
    if secret.get("type") != "kubernetes.io/tls" or not all(
            secret.get("data", {}).get(key) for key in ("tls.crt", "tls.key")):
        raise ValueError("The existing demo TLS secret is not a valid kubernetes.io/tls secret.")
    return secret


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

    # Keep the application isolated, but reuse the one public demo hostname.
    # Move only its Ingress and copy its TLS keypair into the isolated namespace.
    ns = kubectl("get", "namespace", NAMESPACE, "--ignore-not-found", "-o", "json")
    exists = bool(ns.stdout.strip())
    if exists and json.loads(ns.stdout)["metadata"].get("deletionTimestamp"):
        raise ValueError("Demo namespace is terminating.")
    all_ingress = get("get", "ingress", "--all-namespaces")
    demo_ingress, source_tls_name = find_demo_ingress(all_ingress["items"])
    source_secret = None
    if source_tls_name:
        source_namespace = demo_ingress["metadata"]["namespace"]
        source_secret = validate_tls_secret(get("-n", source_namespace, "get", "secret", source_tls_name))
    elif exists:
        target_secret_result = kubectl("-n", NAMESPACE, "get", "secret", TLS_SECRET,
                                       "--ignore-not-found", "-o", "json", check=False)
        if target_secret_result.returncode == 0 and target_secret_result.stdout.strip():
            source_secret = validate_tls_secret(json.loads(target_secret_result.stdout))
    if not source_secret:
        raise ValueError("No TLS certificate for " + DEMO_HOST +
                         " was found. Refusing to publish an HTTPS demo with a missing certificate.")
    obsolete_ingress = (demo_ingress if demo_ingress and
                        demo_ingress["metadata"]["namespace"] != NAMESPACE else None)
    print(f"Project: {PROJECT}; module: kubernetes; place: {PLACE}; namespace: {NAMESPACE}")
    print("Public demo:", DEMO_HOST, "(existing DNS; no new record)")
    print("Registry: docker.code47.ru (existing configuration; not modified)")
    print("Namespace:", "already exists" if exists else "will create")
    print("Project place:", "already configured" if old == desired else "will save")
    print("TLS: will copy existing certificate to " + NAMESPACE + "/" + TLS_SECRET)
    print("Old demo Ingress:",
          (obsolete_ingress["metadata"]["namespace"] + "/" + obsolete_ingress["metadata"]["name"]
           + " will be replaced") if obsolete_ingress else "no separate old Ingress to remove")
    if args.plan:
        print("Read-only plan; no settings, secrets, or resources changed.")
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

    # Copy only the TLS material needed by this hostname; never print its data.
    copied_secret = {
        "apiVersion": "v1", "kind": "Secret",
        "metadata": {"name": TLS_SECRET, "namespace": NAMESPACE},
        "type": "kubernetes.io/tls", "data": source_secret["data"],
    }
    kubectl("apply", "-f", "-", data=json.dumps(copied_secret))
    if obsolete_ingress:
        old_ns = obsolete_ingress["metadata"]["namespace"]
        old_name = obsolete_ingress["metadata"]["name"]
        kubectl("-n", old_ns, "delete", "ingress", old_name)
        print(f"Replaced old demo route: {old_ns}/{old_name} -> {NAMESPACE}/demo-multi")
    print("TLS certificate copied. Demo will be served at https://" + DEMO_HOST)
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

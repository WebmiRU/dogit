#!/usr/bin/env python3
"""Generate a standalone Dogit CI/CD demo in a separate project checkout."""
import argparse
import datetime
import json
from pathlib import Path
import uuid

FILES = {}
FILES["Dockerfile"] = r"""FROM nginx:alpine
RUN apk add --no-cache python3
WORKDIR /demo
COPY app.py /demo/app.py
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html
# A different revision invalidates this layer on every new test commit.
COPY revision.txt /demo/revision.txt
RUN set -eu; for step in 1 2 3 4 5 6 7 8; do echo "Demo build step $step/8"; sleep 5; done; \
    cp /demo/revision.txt /usr/share/nginx/html/revision.txt; \
    dd if=/dev/urandom of=/demo/push-test.bin bs=1048576 count=8
EXPOSE 80 8080
"""
FILES["app.py"] = r"""from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from pathlib import Path

revision = Path("/demo/revision.txt").read_text().strip()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/api", "/api/healthz"):
            self.send_error(404)
            return
        body = json.dumps({"status": "ok", "component": "python-api",
                           "revision": revision, "pod": socket.gethostname()}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
"""
FILES["nginx.conf"] = r"""server {
    listen 80;
    server_name _;
    root /usr/share/nginx/html;
    location / {
        add_header Cache-Control "no-store";
        try_files $uri $uri/ =404;
    }
    location /api {
        proxy_pass http://dogit-demo-api:8080;
        proxy_connect_timeout 3s;
        proxy_read_timeout 5s;
    }
}
"""
FILES["index.html"] = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dogit deployment demo</title>
<style>body{background:#101827;color:#e5e7eb;font:16px system-ui;margin:0;padding:40px}main{max-width:760px;margin:auto}h1{font-size:36px}section{border:1px solid #475569;border-radius:12px;padding:20px;margin:16px 0;background:#172235}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{color:#94a3b8}.ok{color:#86efac}.bad{color:#fca5a5}</style>
<main><small>DOGIT / CI-CD TEST STAND</small><h1>Deployment demo</h1>
<section><h2>Nginx frontend</h2><p id="web">Loading revision...</p></section>
<section><h2>Python API</h2><pre id="api">Connecting...</pre><p id="status"></p></section>
<small>Live check every 3 seconds. Revision IDs should match after rollout.</small></main>
<script>async function refresh(){const web=document.getElementById("web"),api=document.getElementById("api"),status=document.getElementById("status");try{const [w,a]=await Promise.all([fetch("/revision.txt",{cache:"no-store"}),fetch("/api/healthz",{cache:"no-store"})]);if(!w.ok||!a.ok)throw Error("HTTP "+w.status+"/"+a.status);const revision=(await w.text()).trim(),data=await a.json();web.textContent=revision;api.textContent=JSON.stringify(data,null,2);const same=revision===data.revision;status.textContent=same?"Both components are healthy and on the same revision":"Rolling update: revisions differ";status.className=same?"ok":"bad";}catch(e){status.textContent="Backend unavailable: "+e.message;status.className="bad";}}refresh();setInterval(refresh,3000);</script></html>
"""
FILES["k8s/services.yaml"] = r"""apiVersion: v1
kind: Service
metadata:
  name: dogit-demo-api
spec:
  selector: {app: dogit-demo-api}
  ports:
    - {name: http, port: 8080, targetPort: http}
---
apiVersion: v1
kind: Service
metadata:
  name: dogit-demo-web
spec:
  selector: {app: dogit-demo-web}
  ports:
    - {name: http, port: 80, targetPort: http}
"""
FILES["k8s/api.yaml"] = r"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: dogit-demo-api
spec:
  replicas: 2
  minReadySeconds: 5
  progressDeadlineSeconds: 240
  strategy:
    type: RollingUpdate
    rollingUpdate: {maxUnavailable: 0, maxSurge: 1}
  selector:
    matchLabels: {app: dogit-demo-api}
  template:
    metadata:
      labels: {app: dogit-demo-api}
    spec:
      containers:
        - name: api
          image: IMAGE
          command: ["python3", "/demo/app.py"]
          ports:
            - {name: http, containerPort: 8080}
          readinessProbe:
            httpGet: {path: /api/healthz, port: http}
            initialDelaySeconds: 25
            periodSeconds: 3
          resources:
            requests: {cpu: 20m, memory: 32Mi}
            limits: {cpu: 250m, memory: 128Mi}
"""
FILES["k8s/web.yaml"] = r"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: dogit-demo-web
spec:
  replicas: 1
  minReadySeconds: 5
  progressDeadlineSeconds: 240
  selector:
    matchLabels: {app: dogit-demo-web}
  template:
    metadata:
      labels: {app: dogit-demo-web}
    spec:
      containers:
        - name: nginx
          image: IMAGE
          ports:
            - {name: http, containerPort: 80}
          readinessProbe:
            httpGet: {path: /api/healthz, port: http}
            initialDelaySeconds: 20
            periodSeconds: 3
          resources:
            requests: {cpu: 10m, memory: 16Mi}
            limits: {cpu: 200m, memory: 128Mi}
"""
FILES["rebuild.py"] = r"""#!/usr/bin/env python3
import datetime
from pathlib import Path
import subprocess
import uuid

root = Path(__file__).resolve().parent
def git(*args, capture=False):
    return subprocess.run(["git", *args], cwd=root, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout

if git("status", "--porcelain", capture=True).strip():
    raise SystemExit("Commit or stash existing changes first.")
git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", capture=True)
revision = datetime.datetime.now(datetime.timezone.utc).isoformat() + " " + uuid.uuid4().hex[:8]
(root / "revision.txt").write_text(revision + "\n", encoding="utf-8")
git("add", "revision.txt")
git("commit", "-m", "Repeat deployment demo " + revision)
git("push")
"""

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path, help="Empty directory or empty cloned Dogit project")
    p.add_argument("--target", default="demo", help="Exact enabled Dogit deployment place name")
    p.add_argument("--host", default="demo.code47.ru")
    p.add_argument("--ingress-class", default="traefik")
    p.add_argument("--cluster-issuer", help="Optional existing cert-manager ClusterIssuer for HTTPS")
    a = p.parse_args()
    root = a.directory.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(entry.name != ".git" for entry in root.iterdir()):
        p.error("Destination must be empty (a .git directory is allowed).")
    # JSON strings are valid YAML strings and keep CLI values safely quoted.
    target, host, ingress_class = map(json.dumps, (a.target, a.host, a.ingress_class))
    files = dict(FILES)
    files[".dogit-ci.yml"] = """stages:
  - name: build
    build:
      dockerfile: Dockerfile
      context: .
      tag: "${CI_COMMIT_SHORT_SHA}"
  - name: deploy
    deploy:
      module: kubernetes
      target: """ + target + """
      manifests:
        - k8s/services.yaml
        - k8s/api.yaml
        - k8s/web.yaml
        - k8s/ingress.yaml
      pre:
        - image: busybox:1.36
          command: ["sh", "-ec", "echo PRE: preparing demo; sleep 20; echo PRE: complete"]
      rollout: true
      timeout: 10m
      post:
        - image: busybox:1.36
          command: ["sh", "-ec", "echo POST: checking frontend and API; sleep 20; web=$(wget -qO- http://dogit-demo-web/revision.txt); api=$(wget -qO- http://dogit-demo-web/api/healthz); echo \\"$api\\"; test -n \\"$web\\"; echo \\"$api\\" | grep -F \\"$web\\"; echo POST: complete"]
"""
    ingress = """apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: dogit-demo
"""
    if a.cluster_issuer:
        ingress += "  annotations:\n    cert-manager.io/cluster-issuer: " + json.dumps(a.cluster_issuer) + "\n"
    elif a.ingress_class == "traefik":
        ingress += '  annotations:\n    traefik.ingress.kubernetes.io/router.entrypoints: web\n'
    ingress += "spec:\n  ingressClassName: " + ingress_class + "\n"
    if a.cluster_issuer:
        ingress += "  tls:\n    - hosts: [" + host + "]\n      secretName: dogit-demo-tls\n"
    ingress += """  rules:
    - host: """ + host + """
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: dogit-demo-web
                port: {name: http}
"""
    files["k8s/ingress.yaml"] = ingress
    files["revision.txt"] = datetime.datetime.now(datetime.timezone.utc).isoformat() + " " + uuid.uuid4().hex[:8] + "\n"
    files[".dockerignore"] = ".git\n__pycache__\nk8s\n.dogit-ci.yml\nrebuild.py\n"
    files["README.md"] = "# Dogit CI/CD demo\n\nTarget: " + a.target + "\nHost: " + a.host + "\n\nUse a dedicated namespace (e.g. dogit-demo) configured on the chosen Dogit place. Enable autodeploy and a registry. Commit and push this project to Dogit. The single image is named by Dogit, with two deployments and three pods. Build delays: 40 seconds on each new revision, 20 seconds pre/post, readiness 20–25 seconds. The 8 MiB random layer makes pushes visible on slower links. Run python rebuild.py to commit a new revision and push again. DNS must point to the cluster; HTTPS requires existing certificate configuration.\n"
    for name, body in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8", newline="\n")
    print("Created demo in", root)
    print("Configure the Dogit place", a.target, "with an isolated namespace and a registry.")
    print("Commit and push to the separate Dogit repository; then watch Pipelines and Deploy.")

if __name__ == "__main__":
    main()

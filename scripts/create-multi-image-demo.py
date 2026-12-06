#!/usr/bin/env python3
"""Generate a separate two-image acceptance project for Dogit."""
import argparse
import json
from pathlib import Path
import shutil

FILES = {
    "backend/Dockerfile": """FROM golang:1.23-alpine AS build
WORKDIR /src
COPY main.go .
RUN for step in 1 2 3 4 5 6; do echo "Go API build step $step/6"; sleep 5; done
RUN CGO_ENABLED=0 go build -trimpath -o /api main.go
FROM alpine:3.21
COPY --from=build /api /api
# Force a new digest on repeated no-cache builds, even at the same commit.
RUN dd if=/dev/urandom of=/build-nonce bs=1048576 count=2
EXPOSE 8080
ENTRYPOINT ["/api"]
""",
    "backend/main.go": """package main

import (
    "encoding/json"
    "log"
    "net/http"
    "os"
    "sync/atomic"
)

var visits atomic.Uint64

func main() {
    pod, _ := os.Hostname()
    http.HandleFunc("/api", func(w http.ResponseWriter, r *http.Request) {
        w.Header().Set("Content-Type", "application/json")
        w.Header().Set("Cache-Control", "no-store")
        _ = json.NewEncoder(w).Encode(map[string]any{
            "message": "Dogit multi-image demo", "visits": visits.Add(1), "pod": pod,
        })
    })
    http.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
        w.Write([]byte("ok"))
    })
    log.Fatal(http.ListenAndServe(":8080", nil))
}
""",
    "nginx/Dockerfile": """FROM nginx:alpine
COPY index.html /usr/share/nginx/html/index.html
RUN for step in 1 2 3 4 5 6; do echo "Nginx build step $step/6"; sleep 5; done; dd if=/dev/urandom of=/build-nonce bs=1048576 count=2
""",
    "nginx/index.html": """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dogit multi-image demo</title>
<style>body{background:#101827;color:#eee;font:18px system-ui;padding:40px}main{max-width:700px;margin:auto}pre{padding:20px;background:#1f2937;border-radius:12px;white-space:pre-wrap}</style>
<main><h1>Dogit multi-image demo</h1><p>Nginx frontend + independently built Go API.</p><pre id="result">Connecting...</pre></main>
<script>async function refresh(){try{const r=await fetch('/api',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);document.getElementById('result').textContent=JSON.stringify(await r.json(),null,2)}catch(e){document.getElementById('result').textContent=e.message}}refresh();setInterval(refresh,3000);</script></html>
""",
    "k8s/config.yaml": """apiVersion: v1
kind: ConfigMap
metadata:
  name: demo-multi-nginx
data:
  default.conf: |
    server {
      listen 80;
      root /usr/share/nginx/html;
      location / { try_files $uri $uri/ =404; }
      location = /api { proxy_pass http://127.0.0.1:8080/api; }
      location = /healthz { proxy_pass http://127.0.0.1:8080/healthz; }
    }
""",
    "k8s/deployment.yaml": """apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-multi
spec:
  replicas: 2
  minReadySeconds: 5
  progressDeadlineSeconds: 240
  strategy:
    type: RollingUpdate
    rollingUpdate: {maxUnavailable: 0, maxSurge: 1}
  selector:
    matchLabels: {app: demo-multi}
  template:
    metadata:
      labels: {app: demo-multi}
    spec:
      automountServiceAccountToken: false
      containers:
        - name: nginx
          image: ${BUILD_NGINX_IMAGE_URL}
          ports:
            - {name: web, containerPort: 80}
          readinessProbe:
            httpGet: {path: /healthz, port: web}
            initialDelaySeconds: 20
            periodSeconds: 3
          volumeMounts:
            - {name: nginx-config, mountPath: /etc/nginx/conf.d/default.conf, subPath: default.conf, readOnly: true}
          resources:
            requests: {cpu: 10m, memory: 16Mi}
            limits: {cpu: 200m, memory: 128Mi}
        - name: api
          image: ${BUILD_API_IMAGE_URL}
          ports:
            - {name: api, containerPort: 8080}
          readinessProbe:
            httpGet: {path: /healthz, port: api}
            initialDelaySeconds: 20
            periodSeconds: 3
          resources:
            requests: {cpu: 10m, memory: 16Mi}
            limits: {cpu: 200m, memory: 128Mi}
      volumes:
        - name: nginx-config
          configMap: {name: demo-multi-nginx}
""",
    "k8s/service.yaml": """apiVersion: v1
kind: Service
metadata:
  name: demo-multi
spec:
  selector: {app: demo-multi}
  ports:
    - {name: http, port: 80, targetPort: web}
""",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--target", default="demo-multi")
    parser.add_argument("--host", default="demo-multi.code47.ru")
    parser.add_argument("--ingress-class", default="traefik")
    parser.add_argument("--cluster-issuer", help="Existing cert-manager ClusterIssuer for TLS")
    parser.add_argument("--pre-image", default="busybox:1.36",
                        help="Public image accessible to K3s for pre-deploy Job")
    args = parser.parse_args()
    root = args.directory.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(p.name != ".git" for p in root.iterdir()):
        parser.error("Destination must be empty (except .git).")

    files = dict(FILES)
    target = json.dumps(args.target)
    pre_image = json.dumps(args.pre_image)
    files[".dogit-ci.yml"] = """stages:
  build:
    nginx:
      context: nginx
      dockerfile: Dockerfile
      no_cache: true
      tag: "${CI_COMMIT_SHORT_SHA}"
    api:
      context: backend
      dockerfile: Dockerfile
      no_cache: true
      tag: "${CI_COMMIT_SHORT_SHA}"
  deploy:
    module: kubernetes
    target: """ + target + """
    manifests:
      - k8s/config.yaml
      - k8s/service.yaml
      - k8s/deployment.yaml
      - k8s/ingress.yaml
    pre:
      - image: """ + pre_image + """
        command: ["sh", "-ec", "echo PRE; sleep 20"]
    rollout: true
    timeout: 10m
    post:
      - image: ${BUILD_NGINX_IMAGE_URL}
        command: ["sh", "-ec", "echo POST; sleep 20; wget -qO- http://demo-multi/; wget -qO- http://demo-multi/api | grep -F 'Dogit multi-image demo'"]
"""
    host = json.dumps(args.host)
    ingress = """apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: demo-multi
"""
    if args.cluster_issuer:
        ingress += "  annotations:\n    cert-manager.io/cluster-issuer: " + json.dumps(args.cluster_issuer) + "\n"
    ingress += "spec:\n  ingressClassName: " + json.dumps(args.ingress_class) + "\n"
    if args.cluster_issuer:
        ingress += "  tls:\n    - hosts: [" + host + "]\n      secretName: demo-multi-tls\n"
    ingress += """  rules:
    - host: """ + host + """
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: demo-multi
                port: {name: http}
"""
    files["k8s/ingress.yaml"] = ingress
    files["README.md"] = """# Dogit multi-image acceptance project

Configure a separate project and deployment place, namespace dogit-demo-multi, and an inherited registry.
The build stage has two independent named outputs with context-relative Dockerfiles and no_cache.
The manifests use digest-pinned BUILD_NGINX_IMAGE_URL and BUILD_API_IMAGE_URL.

Push the project once. Trigger subsequent runs using python deploy.py.
Expect 30+ seconds per build, two images, pre/post jobs, two pods with two containers each,
and an HTTP response from /api. A fresh random layer guarantees new image digests on repeat runs.
DNS/TLS must be configured for the chosen hostname.
The pre-step uses a public image that the Kubernetes node must be able to pull.
"""
    for name, body in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8", newline="\n")
    cli = Path(__file__).with_name("run-pipeline.py")
    if cli.is_file():
        shutil.copyfile(cli, root / "deploy.py")
    else:
        print("Copy scripts/run-pipeline.py from Dogit main into the generated project as deploy.py.")
    print("Generated", root, "for place", args.target, "and host", args.host)


if __name__ == "__main__":
    main()

# Dogit multi-image acceptance demo

The authoritative sources live in examples/demo-multi of the main Dogit repository.
Run python deploy.py from the main repository root. Each invocation creates a new
version in the Go API source and the nginx HTML, commits only this demo directory
to the existing sandbox branch dogit-demo-multi (never main), pushes over SSH and exits.
The server's normal push hook starts the pipeline, not the client or a manual API call.
No personal access token is required for push mode. The main working tree, index
and HEAD are left unchanged. Both the frontend and /api show the release version.
Optional read-only monitoring: python deploy.py --latest or --pipeline IID.
The existing branch is a generated demo snapshot; keep template edits in examples/demo-multi.

One-time setup: run scripts/setup-demo.py with the existing cluster kubeconfig.
The demo remains isolated in namespace dogit-demo-multi, but takes over the existing
public hostname https://demo.code47.ru. Setup copies the current TLS secret into the
demo namespace and removes the previous demo Ingress for that hostname, so Traefik
has exactly one route. No new DNS record or second demo hostname is needed. The old
demo workload is not used by the new route. The setup script refuses to proceed if
it cannot find a valid TLS certificate for demo.code47.ru. It copies the current
certificate secret; if that certificate is renewed in the source namespace later,
rerun setup-demo.py to refresh the isolated copy.
The pre-job requires busybox:1.36 to be pullable by the node.

The two build contexts are independent, with no-cache and 30-second delays;
the resulting digests are substituted into a two-container, two-replica Deployment.

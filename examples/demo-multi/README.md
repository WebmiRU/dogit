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

One-time setup: in the existing sandbox project, add an enabled deployment place
named demo-multi with autodeploy enabled, namespace dogit-demo-multi and the desired
inherited registry. Create the namespace if needed. DNS demo-multi.code47.ru must
point at the cluster; the included Ingress uses HTTP. Add your existing certificate
configuration if HTTPS is needed. The old demo and its resources are not replaced.
The pre-job requires busybox:1.36 to be pullable by the node.

The two build contexts are independent, with no-cache and 30-second delays;
the resulting digests are substituted into a two-container, two-replica Deployment.

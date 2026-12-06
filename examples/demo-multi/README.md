# Dogit multi-image acceptance demo

The authoritative sources live in examples/demo-multi of the main Dogit repository.
Run python deploy.py from the main repository root. It publishes only this directory
to the existing sandbox project on a dedicated branch dogit-demo-multi, never to its
main branch. The first publication or a changed demo starts the push pipeline;
an unchanged demo starts a fresh pipeline via Dogit API.

One-time setup: in the existing sandbox project, add an enabled deployment place
named demo-multi with autodeploy enabled, namespace dogit-demo-multi and the desired
inherited registry. Create the namespace if needed. DNS demo-multi.code47.ru must
point at the cluster; the included Ingress uses HTTP. Add your existing certificate
configuration if HTTPS is needed. The old demo and its resources are not replaced.
The pre-job requires busybox:1.36 to be pullable by the node.

The two build contexts are independent, with no-cache and 30-second delays;
the resulting digests are substituted into a two-container, two-replica Deployment.

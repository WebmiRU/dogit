# CI/CD reliability and recovery

## Execution contract

- Push/tag event deduplication is transactional, scoped to the existing project/SHA/source identity.
- A claim has an owner and an execution start timestamp. New runners request a two-minute lease and refresh it every 20 seconds. They stop work after loss of ownership or prolonged inability to renew. A legacy runner may finish a legacy assignment, but cannot take a fenced retry.
- A lost attempt becomes interrupted, not successful. Finish delivery may be retried; executing a build or pushing an image is not silently repeated. A failed/interrupted earlier stage blocks dependent deployments.
- BuildKit jobs use distinct checkout directories, including concurrent jobs of the same repository. The default is to remove them after execution.
- The core periodically rescans durable pending deployments. PostgreSQL locks protect active deployment destinations; newer candidates replace waiting, not claimed, deployments.
- Retry creates a new attempt, removes prior artifact/progress metadata and uses a separate log key. It is rejected when downstream work already began, or an interrupted deployment could have performed irreversible actions.
- Cancel pending jobs withdraws waiting tasks; running tasks and their leases are preserved. It is not a force-kill operation.
- Successful deployment requires explicit terminal evidence, not merely a closed stream.

## Regression tests

GitHub Actions runs core Go tests against PostgreSQL, the separate runner module's Go tests, and frontend tests plus static compilation. Store tests cover concurrent completion, automatic event duplication, lease expiry/renewal, retry fencing, readiness recovery, and cancellation.

For the live, dedicated sandbox only, from the repository root:

```powershell
python scripts/check-ci-reliability.py --execute
```

The test sends three real versioned Git pushes, waits for the matching pipeline SHAs, checks uniqueness and terminal results, image digests, build-before-deploy ordering, non-overlapping deployment intervals and the newest actually served frontend/API versions. It requires SSH access to the sandbox and a Dogit token supplied in DOGIT_TOKEN or at the hidden prompt. Do not run simultaneously with another sandbox deploy. It does not restart Kubernetes or change service configuration.

## Controlled restart acceptance (test cluster only)

1. Push a release. Restart the core while its deploy is still waiting for builds. Verify that the ready deployment is discovered again without another push.
2. Interrupt a runner mid-build. Verify that its expired attempt is marked interrupted, dependent deploy is not started, and late completion is rejected. Retry and check that the new attempt has its own log.
3. Interrupt the network for less than a lease while reporting completion; verify one terminal result. With longer loss, expect an interrupted attempt, not a guessed success.
4. Push while a rollout is active, then push again. Verify that the active rollout finishes, the waiting obsolete candidate is superseded, and the newest version wins.
5. Interrupt the deployment module during a rollout on the disposable environment. Inspect actual Kubernetes state and Job/migration effects before deliberately starting a new release. The system does not promise exactly-once execution of external side effects or automatic rollback.

A successful unit/integration suite is not proof of these live failure scenarios. Record live results separately before treating the release as production-ready. Never test destructive restarts on a production cluster.

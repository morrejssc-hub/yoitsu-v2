# Continuous Run Report 2026-04-24

Status: blocked; follow-up smoke fix validated

## Scope

- Runtime: real local yoitsu-v2 stack.
- Pasloe: `http://127.0.0.1:8080`, healthy.
- Trenni: `http://127.0.0.1:9100`, healthy.
- Bundle baseline: `7b2715285f094a01525c42893cb94ddd1dc64e60`.
- Submitted task batch: `cont-20260424-074809-01` through `cont-20260424-074809-12`.
- Task mix: game-state probe, bootstrap wooden-chest smoke, minimal iron-plate-line probe, early automation-science probe.

## Result

All 12 continuous-run worker tasks reached `orchestrator.task.pending` with `reason=exit_failed`; no task reached `orchestrator.task.completed`.

The bundle head did not advance:

```text
7b2715285f094a01525c42893cb94ddd1dc64e60
```

No candidate was produced for a meaningful baseline-vs-candidate audit.

## Observed Blockers

1. Concurrent Factorio jobs conflict on fixed host-network ports.

   Most Factorio server containers exited quickly with:

   ```text
   MultiplayerManager failed: Host address is already in use.
   ```

   The jobs all used host networking and the same Factorio/RCON ports, so 12 concurrent jobs are not viable with the current pod launch shape.

2. Git finalize treats no-op worker branches as PR candidates.

   Failed workers still pushed `job/<job_id>` branches pointing at the unchanged baseline SHA, then failed to open GitHub PRs:

   ```text
   Capability 'git' failed: Client error '422 Unprocessable Entity'
   ```

   Evidence: `git.pushed` events showed `workspace_sha=7b2715285f09`, followed by `git.pr_open_failed`.

3. LLM concurrency throttling appeared under 12-way fanout.

   One worker logged:

   ```text
   concurrency allocated quota exceeded
   ```

4. The active audit was triggered but did not complete.

   A sanity audit was started with baseline, candidate, and audit refs all set to `7b2715285f094a01525c42893cb94ddd1dc64e60`. Its baseline worker started Factorio successfully and RCON responded, but the worker did not reach a terminal state in the observation window. The run was stopped and the audit pod was cleaned up.

## Cleanup

- Removed the hung audit pod `yoitsu-777087e1-6cc`.
- Removed the stale degraded pod `yoitsu-e1c19fc9-0dc`.
- Removed the only still-running continuous-run pod `yoitsu-cc5b3d9b-4eb`.
- Deleted the 12 remote `job/<job_id>` branches created by this batch.
- Left the real `yoitsu-v2` Pasloe/Postgres/Trenni stack running and healthy.

## Next Fix

The next execution should not increase task count until the role-scoped
capability branch is merged and the local service config is kept pod-reachable.
The first three launch/finalize blockers now have a smoke-validated fix path:

1. Stop using host networking for job pods; per-pod network namespaces allow each Factorio sidecar to keep the fixed in-pod Factorio/RCON ports.
2. Scope capabilities by role in `factorio-bundle`: worker/auditor get `factorio_server`, implementer gets `git`.
3. Make `git` finalize no-op aware for implementer runs.
4. Register and enforce `scheduling.max_concurrent_jobs` from bundle config before another 10-15 task run.
5. Add an audit timeout/terminalization path for workers that stop emitting events.

## Follow-up Smoke

After the fixes, a simple real smoke was run against bundle branch
`role-scoped-capabilities` at `bf0c78d3ca0a4319d90423b90f27f679d33c985f`.

Required local config adjustment:

```text
S3_ENDPOINT=http://host.containers.internal:9000
```

That keeps the S3-compatible artifact service reachable from isolated pods.
`TRENNI_PASLOE_URL` remains the host control-plane URL
(`http://127.0.0.1:8080` in local deployment); Trenni derives the pod-facing
Pasloe URL when injecting Coordinator env.

Smoke result:

- Task: `factorio-smoke-final-1777082507`.
- Bundle ref: `role-scoped-capabilities`.
- Event log: `/tmp/yoitsu-factorio-smoke-pasloe_smoke_1777082507_2045010.jsonl`.
- Factorio sidecar emitted `factorio.container_started` and `factorio.ready`.
- RCON succeeded, including `hello` and `nauvis` probes.
- Final job terminal state: `completed`.

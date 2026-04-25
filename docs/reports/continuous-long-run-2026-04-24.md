# Continuous Long Run Report 2026-04-24

Status: completed; audit failed semantically; no baseline promotion

## Scope

- Runtime: real local yoitsu-v2 stack through Podman.
- Pasloe: `http://127.0.0.1:8080`, healthy before and after the run.
- Trenni: `http://127.0.0.1:9100`, healthy before and after the run.
- Batch id: `long-20260424-182103`.
- Worker tasks: `long-20260424-182103-01` through `long-20260424-182103-12`.
- Baseline ref: `factorio-bundle@90be69a9522600d1b609d0f1c6b455906ac06e96`.
- First candidate ref: `factorio-bundle@48f228f443461e69be9ab87caf2d478a3605234b`.
- Final observed bundle head after audit-side evolution: `factorio-bundle@1f0a572`.

This run was the first real continuous-run exercise after the blocked
`cont-20260424-074809` attempt. It used the role-scoped capability bundle path,
per-pod Factorio networking, and pod-reachable S3 config.

## Worker Run Result

The 12-task batch produced 11 completed worker jobs and 1 prepare-stage failure.

| Result | Count | Notes |
|---|---:|---|
| completed | 11 | Workers reached terminal completed state and emitted normal summaries. |
| failed | 1 | `long-20260424-182103-08` failed during `pygit2.clone_repository` with `SSL error: syscall failure:`. |

The failed worker did not expose a Factorio, S3, Pasloe, or pod-runtime defect.
It failed before the sidecar workload, while preparing the bundle checkout.

Scheduling behavior matched the bundle concurrency cap: 4 worker pods ran at a
time, and additional jobs were requeued with
`bundle concurrency limit reached: 4`.

## Evolution Result

The first observation threshold triggered a normal optimizer -> implementer
chain.

| Role | Job prefix | Result | Effect |
|---|---|---|---|
| optimizer | `b842ae91-b957-4d26` | completed | Identified repeated tool calls and proposed documenting `query_all.lua`. |
| implementer | `05410338-303a-5211` | completed | Produced commit `dc76ee3`, merged as bundle head `48f228f`. |

This advanced the bundle from:

```text
90be69a9522600d1b609d0f1c6b455906ac06e96
```

to:

```text
48f228f443461e69be9ab87caf2d478a3605234b
```

This satisfies the previously missing evidence: a live continuous run produced
a real candidate bundle SHA distinct from the accepted baseline.

## Audit Result

After the worker batch, the manual audit was triggered with:

- baseline: `90be69a9522600d1b609d0f1c6b455906ac06e96`
- candidate: `48f228f443461e69be9ab87caf2d478a3605234b`
- audit ref: `90be69a9522600d1b609d0f1c6b455906ac06e96`
- case: `bootstrap-base`

Artifacts:

- Report: `docs/reports/audit-long-20260424-182103.md`
- Result JSON: `docs/reports/audit-long-20260424-182103/bootstrap-base.json`

Both audit worker runs completed and uploaded final saves to S3:

| Label | Run task | Run job | Final save |
|---|---|---|---|
| baseline | `audit-baseline-2b3be6ab` | `70ca5337-1012-53a9-85a1-7ca4b4aca2df` | `s3://yoitsu/factorio/final-saves/audit-baseline-2b3be6ab/70ca5337-1012-53a9-85a1-7ca4b4aca2df.zip` |
| candidate | `audit-candidate-d873c087` | `beb6d2f3-908d-5bcc-9e58-f534d50bb00a` | `s3://yoitsu/factorio/final-saves/audit-candidate-d873c087/beb6d2f3-908d-5bcc-9e58-f534d50bb00a.zip` |

The audit checks failed for both labels:

| Label | pass | `game_tick` | `must_complete` | `red_science_pack` |
|---|---|---:|---|---:|
| baseline | no | 0 | false | 0 |
| candidate | no | 0 | false | 0 |

The candidate worker reached `Iteration limit reached`, so the failure is a
semantic task/audit mismatch, not an infrastructure failure. The current
candidate did not improve the `bootstrap-base` acceptance metrics.

## Side Effect

The audit run itself counted toward observation thresholds and triggered a
second optimizer -> implementer chain:

| Role | Job prefix | Result | Effect |
|---|---|---|---|
| optimizer | `957a4c7d-b6fb-4593` | completed | Again identified repeated tool calls. |
| implementer | `ebe609ae-ba96-5ddc` | completed | Produced commit `11bb1e2`, merged as bundle head `1f0a572`. |

This is useful evidence for the next design step: audit runs must be isolated
from normal evolution triggers, or explicitly marked so they do not open a new
optimization chain accidentally.

## Cleanup

- All temporary worker/audit pods were removed.
- The base yoitsu-v2 stack was left running.
- Pasloe and Trenni health checks passed after cleanup.
- `factorio-bundle` local checkout was fast-forwarded to `origin/main`.

## Conclusion

This run completed the immediate continuous-run proposal:

1. Run the real services with Podman.
2. Submit a 10-15 task continuous batch.
3. Allow the bundle to evolve through optimizer and implementer jobs.
4. Trigger a manual baseline-vs-candidate audit once a distinct candidate SHA exists.
5. Produce a report with the result.

The proposal is complete, but the candidate is not promoted. The accepted
baseline projection remains unchanged because the audit did not pass and did
not show an improvement over baseline.

## Follow-Up

1. Exclude audit tasks from observation-threshold evolution triggers unless the run explicitly requests audit-driven evolution.
2. Split `bootstrap-base` into a smaller production milestone before returning to a 500 red-science target.
3. Add a clone retry or clearer prepare-stage classification for transient `pygit2`/GitHub SSL failures.
4. Investigate why the worker still performs repeated single `factorio_rcon` calls after the prompt-level optimization.

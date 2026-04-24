# Evolution Audit v0 Process Report 2026-04-24

## Scope

本报告记录 `docs/proposals/2026-04-23-evolution-gates-and-audit.md` 的 v0 手工 audit 实施与重跑过程。目标不是启用 epoch、promotion gate 或 `evolution.*` 事件，而是验证固定 bundle ref、固定 save、S3 `final_save_ref`、auditor task 和报告产物是否形成可复跑闭环。

## Inputs

- bootstrap save: `s3://yoitsu/saves/audit/bootstrap-base-v1.zip`
- bootstrap digest: `sha256:6ae6d24da1cf0973a7063a970c57c0d3afea5778078ae5c152f5f829bff711aa`
- final smoke bundle/audit ref: `e6b1e07d49c0ed3890cafe49b27a64b660b970e4`
- smoke case: `bootstrap-smoke`
- command shape:

```bash
./scripts/run-audit.sh \
  --baseline-ref <repo>@<sha> \
  --candidate-ref <repo>@<sha> \
  --audit-ref <repo>@<sha> \
  --case bootstrap-smoke \
  --report-id 2026-04-24-smoke
```

## Timeline

1. Implemented the v0 plumbing required by the proposal: immutable `bundle_ref`, `CapabilityContext.task_env_ref`, S3 artifact upload for final saves, auditor role handling, and `scripts/run-audit.sh`.
2. Ran the first real `bootstrap-base` baseline/candidate/auditor chain. Infra completed, but both sides failed semantically with `red_science_pack=0` and `must_complete=false`.
3. Added a lower-threshold `bootstrap-smoke` case that only requires one persisted player-force wooden chest.
4. The first smoke attempt exposed that Trenni dropped `case_id` from `task_env_ref`; the auditor silently fell back to `bootstrap-base`.
5. Fixed `case_id` pass-through in `trenni/src/trenni/orchestrator.py`.
6. The next smoke attempt exposed stale final save capture: the worker placed the chest, but `final_save_ref` still pointed at the bootstrap digest.
7. Fixed `factorio_server._wait_for_latest_save` so finalization requires a save mtime newer than the pre-save mtime.
8. Re-ran `bootstrap-smoke`; baseline and candidate both passed through run, fresh final save upload, auditor load, metrics extraction, and report generation.

## Results

### bootstrap-base

- report: `docs/reports/audit-2026-04-24.md`
- bundle: `6ea1cfc96cd2ded1a2a0423212e57eacdc91c9c9`
- result: `audit_fail`, not `infra_invalid`
- metrics: `red_science_pack=0`, `must_complete=false`
- note: both final save digests matched the bootstrap save digest, so the current bundle did not complete or persist the production target.

### bootstrap-smoke

- report: `docs/reports/audit-2026-04-24-smoke.md`
- result JSON: `docs/reports/audit-2026-04-24-smoke/bootstrap-smoke.json`
- bundle/audit ref: `e6b1e07d49c0ed3890cafe49b27a64b660b970e4`
- result: pass for baseline and candidate
- metrics: `wooden_chest_count=1`, `must_complete=true`
- baseline `final_save_ref` digest: `sha256:c644f7df19e0bf7d115018e481b8e609b375812b7721ab82faa692527ec515ce`
- candidate `final_save_ref` digest: `sha256:47689a934d0cdf9607948b9d61ac0056acac65b6a565459aa01561f202046b9c`

## Verification

- Full test suite after implementation: `env UV_CACHE_DIR=/tmp/uv-cache uv run pytest`
- Result: `367 passed, 1 warning`
- Runtime health checks were green for Pasloe and Trenni after redeploy.

## Findings

- No v0 design blocker was found. The blockers in this run were implementation-level defects in data pass-through and final save freshness.
- `case_id` is part of the audit task environment contract. Without it, a multi-case suite can silently audit the wrong case.
- `final_save_ref` must only be emitted after observing a fresh save. Accepting an existing save mtime can produce false audit failures even when the worker changed the map.
- The current bundle can complete a trivial persisted-world-change task, but it still spends too much effort on generic Factorio environment discovery.
- `bootstrap-base` remains too ambitious for the current bundle and should not be the only v0 acceptance gate.

## Next

- Keep `bootstrap-smoke` as the minimum v0 plumbing gate.
- Add the next case as a small production milestone before returning to the 500 red science target.
- Improve worker prompt/tools so simple world-edit tasks do not require broad environment probing.
- Do not implement epoch or promotion gate yet; v0 evidence points to bundle/tooling maturity work first.

# Audit Report 2026-04-24-smoke

## Runs
| label | bundle_sha | run_task_id | final_save_ref | audit_task_id | audit_tree_sha | suite_version | case_id | result_json | pass |
|---|---|---|---|---|---|---|---|---|---|
| baseline | e6b1e07d49c0ed3890cafe49b27a64b660b970e4 | audit-baseline-13051ead | s3://yoitsu/factorio/final-saves/audit-baseline-13051ead/21923d36-93a7-521c-8ad2-b1522572ea3b.zip | audit-check-baseline-b7e5ed0b | 6325ea153e0eb13587f7ef1233d4b63ae546492f | 0 | bootstrap-smoke | audit-2026-04-24-smoke/bootstrap-smoke.json | yes |
| candidate | e6b1e07d49c0ed3890cafe49b27a64b660b970e4 | audit-candidate-b92ca61a | s3://yoitsu/factorio/final-saves/audit-candidate-b92ca61a/89b69ba9-9f4c-5e53-b427-dfb4f73f6293.zip | audit-check-candidate-5f2fa370 | 6325ea153e0eb13587f7ef1233d4b63ae546492f | 0 | bootstrap-smoke | audit-2026-04-24-smoke/bootstrap-smoke.json | yes |

## Metrics Detail
| bundle_sha | game_tick | must_complete | wooden_chest_count |
|---|---|---|---|
| e6b1e07d49c0ed3890cafe49b27a64b660b970e4 | 0 | True | 1 |
| e6b1e07d49c0ed3890cafe49b27a64b660b970e4 | 0 | True | 1 |

## Observations
- `bootstrap-smoke` lowers the v0 target to a single persisted wooden chest owned by the player force.
- Baseline and candidate run phases completed with matching `bundle_sha`, emitted fresh S3 `final_save_ref` artifacts, and changed the save digest away from the bootstrap save.
- Baseline and candidate auditor phases completed and reported `wooden_chest_count=1`, `must_complete=true`.

## Next
- Keep this smoke case as the basic audit plumbing gate. Raise the next case to a small production milestone only after the worker prompt/tools stop spending many turns on generic environment discovery.

# Audit Report long-20260425-auth-ingress-v2

## Runs
| label | bundle_sha | run_task_id | final_save_ref | audit_task_id | audit_tree_sha | suite_version | case_id | result_json | pass |
|---|---|---|---|---|---|---|---|---|---|
| baseline | 90be69a9522600d1b609d0f1c6b455906ac06e96 | audit-baseline-09d15c34 | s3://yoitsu/factorio/final-saves/audit-baseline-09d15c34/fac546df-78dc-51c6-b6b5-e81f3ab12d89.zip | audit-check-baseline-997f848a | 6325ea153e0eb13587f7ef1233d4b63ae546492f | 0 | bootstrap-base | audit-long-20260425-auth-ingress-v2/bootstrap-base.json | no |
| candidate | 6680e8c908f1827dd03049381d91936f570ce87e | audit-candidate-386ea94e | s3://yoitsu/factorio/final-saves/audit-candidate-386ea94e/181fdc0c-6952-5695-99fa-50bf790717cd.zip | audit-check-candidate-06ac8ff2 | 6325ea153e0eb13587f7ef1233d4b63ae546492f | 0 | bootstrap-base | audit-long-20260425-auth-ingress-v2/bootstrap-base.json | no |

## Metrics Detail
| bundle_sha | game_tick | must_complete | red_science_pack |
|---|---|---|---|
| 90be69a9522600d1b609d0f1c6b455906ac06e96 | 0 | False | 0 |
| 6680e8c908f1827dd03049381d91936f570ce87e | 0 | False | 0 |

## Observations
- Both baseline and candidate run phases completed and produced fresh `final_save_ref` artifacts.
- Both audit phases completed and returned semantic `audit_fail`, not infrastructure failure.
- The measured `bootstrap-base` metrics are unchanged across the two refs: `red_science_pack=0`, `must_complete=false`, `game_tick=0`.
- The first attempt for this run used the older `7b2715285f094a01525c42893cb94ddd1dc64e60` smoke baseline and produced `infra_invalid`; that ref does not satisfy the current bootstrap-base audit plumbing. This v2 report uses the previous bootstrap-base-compatible ref `90be69a9522600d1b609d0f1c6b455906ac06e96` as baseline.

## Next
- Do not promote `6680e8c908f1827dd03049381d91936f570ce87e` from this audit; it does not improve the `bootstrap-base` target.
- Keep the corrected Pasloe event outcome as `fail` so the evolution projection stops recommending this candidate for audit.

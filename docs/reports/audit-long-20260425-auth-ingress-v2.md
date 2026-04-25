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

## Failure Investigation

Follow-up diagnostic task:

- task: `diagnose-audit-fail-4b9b2343`
- job: `918a7663-6a1f-5051-a0e4-c0c986e15a9e`
- pod: `yoitsu-918a7663-6a1`
- terminal state: `completed`
- summary: `Iteration limit reached`

The diagnostic task did not emit a clean final report, but its event trace and the audited worker traces point to the same root cause: the Factorio world did not advance beyond tick 0. The auditors later observed `game_tick=0`, `red_science_pack=0`, and `must_complete=false` in both final saves, so no production time elapsed in the audited state.

Key evidence from the worker traces:

- Baseline and candidate workers both started from a fresh save with `game.tick=0`.
- The save had no active player and no player-force production entities: `players=0`, `player_entities=0`, and zero burner drills, furnaces, inserters, belts, labs, and science packs.
- Early helper calls such as `require("scripts.query_game_state")` failed because RCON `/c` cannot `require` bundle scripts outside `control.lua` parsing.
- Baseline spent many turns discovering the filesystem and script-loading limitations, then placed some drills, furnaces, inserters, and assembling machines shortly before iteration limit. It did not finish a working production chain or advance time.
- Candidate spent many turns discovering technology and recipe state. It correctly found that `electronics`, `steam-power`, and `automation-science-pack` were zero-cost bootstrap research, researched them, and identified the recipe requirements. Its final planned multi-line build command failed with `Unknown command "c local"` because the RCON command was formatted as a multi-line `/c` block.
- Both run phases ended by iteration limit and then saved the map. The final saves were valid artifacts, but they represented a world that had not ticked and had not produced red science.

Most likely cause:

The audit failure is primarily a runtime/procedure problem, not proof that the candidate made the bundle worse. The worker lacks a reliable primitive for "unpause or advance the simulation until production completes", and it spends too much of its limited loop budget discovering Factorio/RCON mechanics. The no-player bootstrap state likely keeps the server paused or otherwise non-progressing, and neither worker established a robust time-advance step before final save.

## Next
- Do not promote `6680e8c908f1827dd03049381d91936f570ce87e` from this audit; it does not improve the `bootstrap-base` target.
- Keep the corrected Pasloe event outcome as `fail` so the evolution projection stops recommending this candidate for audit.
- Add a Factorio helper or capability primitive for `advance_ticks(n)` / `wait_until(condition, max_ticks)` and make audit/worker runs explicitly unpause or otherwise advance simulation time when no players are connected.
- Add a stable RCON helper for multi-line Lua so generated `/c` blocks do not fail as `Unknown command "c local"`.
- Tighten the `bootstrap-base` worker prompt around a fixed sequence: inspect save, unlock zero-cost bootstrap tech, build the minimal line, advance ticks, then query science count.

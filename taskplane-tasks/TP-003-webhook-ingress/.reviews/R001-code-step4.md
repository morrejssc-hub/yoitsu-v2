# Code Review — TP-003 Step 4

## Findings

1. **High: replay currently drops `pr_merged` task completion, so a restart can reopen already-merged work**
   - In `trenni/src/trenni/orchestrator.py:475-477`, ingress events are dispatched to `_handle_pr_event()` only when `replay == False`.
   - But `_handle_pr_event()` is where `kind == "pr_merged"` mutates task state to `completed` (`trenni/src/trenni/orchestrator.py:539-542`). Neither `trenni/src/trenni/state.py` nor the replay path has any equivalent reducer for `ingress.github.received` / `orchestrator.pr.updated`.
   - That means a crash after Pasloe has persisted the webhook event, but before Trenni checkpoints the mutated in-memory task state and emits `orchestrator.task.completed`, will be recovered incorrectly: replay sees the webhook, skips `_handle_pr_event()`, and leaves the task active.
   - The new regression test actually locks in this broken behavior: `test_replay_of_historical_ingress_events_is_side_effect_free` asserts that replaying a historical `pr_merged` webhook keeps the task `active` (`trenni/tests/test_pr_webhooks.py:145-177`).
   - I think the replay-safe behavior here should be: rebuild the state transition on replay, while suppressing only the live side effects/logging/emissions.

2. **Medium: PR URL extraction lost the coordinator compatibility fallback to `details.pr_url`**
   - Step 4’s reducer change is meant to learn the PR URL from `git.pr_opened`, but `trenni/src/trenni/state.py:243-256` now records only `data["pr_url"]`.
   - Coordinator still carries a compatibility path where the PR-open signal can be represented via `details.action == "pr_opened"` and the URL may live under `details.pr_url` (`coordinator/src/coordinator/main.py:684-694`).
   - With the current reducer, those valid events will set `job.pr_url` to `""`, so `_remember_pr_url()` never populates `_pr_url_index` and subsequent ingress webhooks for that PR are ignored.
   - Please mirror coordinator’s extraction logic here (`data.pr_url` first, then `details.pr_url` when `details.action == "pr_opened"`) and add a test covering the fallback shape.

## Notes

- The `pr_url -> job_id` indexing and deserialize rebuild path are directionally good.
- I also attempted `uv run pytest trenni/tests/test_pr_webhooks.py -q`, but collection failed locally with `ModuleNotFoundError: No module named 'yoitsu_contracts'`, so I relied on code inspection for the review findings above.

## Overall

**Do not approve Step 4 yet.** The PR webhook routing scaffolding is close, but the current replay behavior loses `pr_merged` state across restarts, and the reducer is less robust than coordinator’s existing PR URL extraction shape.

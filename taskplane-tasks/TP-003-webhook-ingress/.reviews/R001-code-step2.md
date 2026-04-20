# Code Review — TP-003 Step 2

## Findings

1. **High: forwarded webhook events still use `trigger.external.received`, which Trenni already consumes as a task-creation trigger**
   - In `ingress/src/ingress/app.py`, `_map_github_event()` emits every mapped webhook as `{"type": "trigger.external.received", ...}`.
   - In the current baseline, `trenni/src/trenni/state.py` and `trenni/src/trenni/orchestrator.py` already treat `trigger.external.received` as the normal external task trigger path: `apply()` creates a `TaskState`, and `_dispatch()` routes the event into `_handle_trigger()`.
   - These webhook payloads only contain PR-notification fields like `kind`, `pr_url`, `head_sha`, and `delivery_id`; they do not contain the trigger fields that `_handle_trigger()` expects (`goal`, `bundle_url`, `role`, etc.). So landing this step by itself will cause live GitHub webhooks to be misinterpreted as malformed task triggers.
   - This was the main compatibility risk called out in review, and the code still has it. Step 2 is not safe to approve independently unless the event type changes or Trenni is taught to distinguish PR notifications first.

2. **Medium: ambiguous / unresolved PR notifications are still forwarded for `pull_request` events instead of being dropped**
   - The status checklist for this step says unresolved PR notifications should be logged/dropped.
   - `check_suite.completed` does enforce that by returning `None` when it cannot resolve exactly one PR URL.
   - But `pull_request.closed` and `pull_request.synchronize` do not: `_map_pull_request_closed()` and `_map_pull_request_synchronize()` will happily emit an event even when `pull_request` is missing or malformed, producing `pr_url=""` and/or `head_sha=""`.
   - That creates forwarded events that cannot be routed reliably in the later `pr_url -> job_id` flow. These should follow the same unresolved-policy as `check_suite`: if the PR URL cannot be extracted, log and drop rather than emitting a partial event.

## Overall

**Do not approve Step 2 yet.** The blocking issue is that the new ingress events still collide with Trenni’s existing `trigger.external.received` semantics. Even aside from that, the current `pull_request` mappings do not fully implement the promised “log/drop unresolved PR notifications” behavior.

# Plan Review — TP-003 Step 4

## Findings

1. **Medium: the plan should explicitly say that webhook routing is driven from `ingress.github.received`, not the trigger path**
   - Step 2/3 already introduced a dedicated ingress event type because `trigger.external.received` is consumed by Trenni’s task-creation flow.
   - The Step 4 checklist now talks about “ingress webhook routing” and `_handle_pr_event()`, which is directionally correct, but it still does not explicitly say which event type `_dispatch()` should match.
   - In `trenni/src/trenni/orchestrator.py`, `_dispatch()` currently routes only `trigger.manual.received` / `trigger.external.received` into `_handle_trigger()`; adding PR webhook handling to the wrong branch would re-open the collision that Step 2 was trying to avoid.
   - The plan should call out, in one line, that `_dispatch()` must route `EventTypes.INGRESS_GITHUB_RECEIVED` (or the literal `ingress.github.received`) into `_handle_pr_event()` and must not send these events through `_handle_trigger()`.

2. **Medium: the `git.pr_opened` extraction rule is still too implicit for a state reducer change**
   - The checklist says “Extract `pr_url` from `git.pr_opened` events in orchestrator apply()”, but `apply()` only sees raw event dicts, not semantic helper objects.
   - In this codebase, the PR-open signal is emitted as `coordinator.capability.completed` with `data.name == "git.pr_opened"` and `data.pr_url` populated; coordinator also has a fallback-compatible shape via `details` (`coordinator/src/coordinator/main.py:_extract_pr_url`).
   - Because this is a pure reducer change in `trenni/src/trenni/state.py`, the plan should be explicit about the source event and payload shape it will parse, otherwise the implementation can easily look in the wrong place or become brittle.
   - I would recommend adding a short note that Step 4 should recognize `coordinator.capability.completed` + `data.name == "git.pr_opened"`, reading `data.pr_url` with an optional `details.pr_url` fallback for robustness.

## Overall

**Approve with minor clarifications.**

The major issues from the previous Step 4 draft are now addressed in the status checklist: it explicitly covers checkpoint/restart-safe PR routing rebuild, replay-safe PR event handling, idempotent `pr_merged` behavior, and targeted Trenni tests. Before implementation starts, I would only tighten the plan in the two places above so the wiring path and the exact PR URL extraction source are unambiguous.

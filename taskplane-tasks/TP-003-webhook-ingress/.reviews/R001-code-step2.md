# Code Review — TP-003 Step 2

## Findings

No blocking findings.

## Notes

- The previous trigger-type collision is addressed: ingress now emits `ingress.github.received` instead of reusing Trenni's existing `trigger.external.received` path.
- The unresolved-PR handling gap is also addressed for `pull_request` events: both `pull_request.closed` and `pull_request.synchronize` now drop payloads that do not yield a concrete PR URL.
- I verified the current diff and re-read `ingress/src/ingress/app.py` in context.
- `uv run pytest contracts/tests -q` passes.
- There are still no `ingress/tests` yet, but that matches the task plan where ingress test coverage is deferred to Step 6 rather than a blocker for this step.

## Overall

**Approve Step 2.** The code changes in this revision resolve the previously identified correctness issues for event typing and unresolved PR mapping.

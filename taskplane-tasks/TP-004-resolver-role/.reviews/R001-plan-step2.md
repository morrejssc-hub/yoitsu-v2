# Review R001 — Plan for Step 2 (`resolver` prompt)

## Verdict
Plan is **mostly sound**, but it needs one explicit constraint kept front-and-center and one scope item retained to avoid a dead-on-arrival implementation.

## Findings

### 1. Do not promise custom abandonment events or CI re-check behavior from the prompt
**Severity:** Medium

The original task prompt for Step 2 still says the resolver should emit `agent.resolution.abandoned` and stop when CI has re-passed. That does **not** match the current runner surface:

- `runner/src/runner/pipeline.py` only emits the standard terminal job events (`agent.job.completed` / `agent.job.failed`) and uses the model's final text as the completion summary.
- The Step 2 role is planned to expose only `bash`; there is no tool for emitting arbitrary events or polling CI state.

So the implementation plan should explicitly say the resolver prompt must:
- report abandonment via normal final summary text,
- exit immediately after its git action is complete,
- avoid any instruction to wait for or verify CI re-passing.

`STATUS.md` already moves in this direction; keep that narrowed contract and do not reintroduce the broader behavior from `PROMPT.md`.

### 2. Step 2 must include `roles/resolver.py`, not just `prompts/resolver.md`
**Severity:** Medium

This is a real loadability requirement, not optional polish. The runner loads roles from `bundle/roles/{role}.py` and fails fast if the file is absent:

- `runner/src/runner/pipeline.py` requires `bundle/roles/` to exist before entering the agent loop.
- `runner/src/runner/context.py` resolves the selected role from `bundle/roles/{role_name}.py` and expects a `@role`-decorated function returning `JobSpec`.

So Step 2 is incomplete unless it creates:
- `factorio-bundle/prompts/resolver.md`
- `factorio-bundle/roles/resolver.py`

`STATUS.md` correctly captures this discovery. Keep it in scope for this step.

## What looks good

- The narrowed Step 2 checklist in `STATUS.md` is better than the raw Step 2 text in `PROMPT.md`.
- The two-stage prompt design is appropriate for current capabilities: try mechanical rebase first, then use tightly constrained manual conflict edits only if needed.
- Reusing existing runner behavior instead of adding new event or polling mechanisms is the right boundary for this task.

## Recommendation
Approve Step 2 **with the above clarifications**:

1. Treat abandonment/completion as normal agent summaries only.
2. Include `roles/resolver.py` in the Step 2 deliverable.
3. Make the prompt instruct the agent to stop immediately after push/abandonment, rather than implying any post-push CI observation loop.

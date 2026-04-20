# Plan Review — TP-003 Step 3

## Findings

1. **Medium: the plan still under-specifies the `kind` field for the new shared webhook payloads**
   - The updated Step 3 plan now correctly says it will add typed payload models for both `ingress.github.received` and `orchestrator.pr.updated`, which addresses the biggest contract gap from Step 2.
   - But it still does not say what the allowed `kind` values are.
   - In this repo, shared event payloads usually tighten known finite value sets with `Literal[...]` rather than leaving them as open-ended strings (`SupervisorJobDequeuedData.reason`, `TaskPendingData.reason`, `AgentToolResultData.kind`, etc.).
   - For this task, the value space is already known from the prompt and the ingress implementation: `pr_merged`, `pr_abandoned`, `ci_failed`, and `pr_conflict`.
   - If Step 3 leaves `kind` as a plain `str`, the new cross-service contract is still looser than it needs to be, and typo-level mismatches between ingress, trenni, and tests will be easier to miss.
   - The plan should explicitly state that the new payload models use a shared `Literal[...]` for the supported PR update kinds, or otherwise explain why they are intentionally broader.

2. **Medium: the plan should explicitly include contract test updates, not just “run contracts tests” later**
   - `contracts/tests/test_events_taxonomy.py` already contains targeted assertions for event constants and payload model behavior.
   - Step 3 adds new event constants and new payload classes, so this is the natural place to extend those tests.
   - The current Step 3 checklist mentions the contract changes themselves and having ingress import the shared constant, but it does not say that `contracts/tests` will be updated to lock in the new constants and model schemas.
   - Simply running the existing contracts test suite in Step 6 is weaker than adding new assertions for the new contract surface.
   - The plan should call out adding taxonomy/model tests for `ingress.github.received` and `orchestrator.pr.updated` as part of this step.

## Overall

**Do not approve Step 3 quite yet.** The plan is much closer now and the major missing piece from the earlier revision is fixed, but it should still tighten the shared schema definition by constraining `kind` and by explicitly updating `contracts/tests` for the new event constants and payload models.

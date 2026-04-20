# Code Review — TP-003 Step 3

## Findings

1. **Medium: the new contract surface is untested in `contracts/tests`, so regressions in the added event constants/models will slip through**
   - Step 3 adds two new event constants and two new payload models in `contracts/src/yoitsu_contracts/events.py`: `INGRESS_GITHUB_RECEIVED`, `ORCHESTRATOR_PR_UPDATED`, `IngressGithubReceivedData`, and `OrchestratorPrUpdatedData`.
   - But `contracts/tests/test_events_taxonomy.py` was not updated in this diff, so there are currently no assertions that these constants exist, that their string values stay stable, or that the new `PrUpdateKind`-backed payloads validate/serialize as intended.
   - The existing contracts suite still passes because it never exercises this newly added API surface.
   - Since this step is specifically about extending the shared contracts package, the tests for that package should be updated in the same step to lock in the new schema before downstream services start depending on it.

## Notes

- I verified that ingress now imports `EventTypes` and `IngressGithubReceivedData` from the contracts package, which is the right direction for cross-service consistency.
- `PrUpdateKind = Literal["pr_merged", "pr_abandoned", "ci_failed", "pr_conflict"]` is a good tightening of the schema.
- `uv run pytest contracts/tests -q` passes, but only because the current test file does not cover the newly introduced constants/models.

## Overall

**Do not approve Step 3 yet.** The implementation is close, but this contracts change should include contract-level test coverage for the newly added event types and payload models.

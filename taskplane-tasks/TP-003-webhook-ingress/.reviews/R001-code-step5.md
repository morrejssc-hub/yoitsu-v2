# Code Review — Step 5: Create deployment quadlet

## Verdict
Request changes.

## Findings

### 1. Step 5 still ships an ingress service that no longer satisfies Step 1's required request safeguards
`ingress/src/ingress/app.py:39-60` now reads the entire request body with `await request.body()` and forwards it without any size bound or rate limiting. The task prompt for Step 1 explicitly required both a 1MB body limit and basic rate limiting, and this file is the only place those protections can live.

That means the new deployment artifact would run a webhook endpoint that accepts arbitrarily large request bodies and unlimited request bursts. Even if the simplification was intentional, it leaves the implementation out of spec for the task as written. Please restore at least the required body-size cap and basic throttling before marking Step 5 complete.

## Notes
- The quadlet change itself fixes the earlier localhost/Pasloe reachability problem by moving ingress to host networking, which matches the repo's existing deployment convention.

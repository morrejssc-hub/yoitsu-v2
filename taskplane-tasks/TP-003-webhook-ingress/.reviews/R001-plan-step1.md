# Plan Review — TP-003 Step 1

## Findings

1. **High: the “workspace member” plan is missing the packaging/test scaffolding this repo expects**
   - Step 1 says to create `ingress/` as a uv workspace member and only calls out a dependency list plus `app.py`.
   - In this repo, every existing member has a full `pyproject.toml` with at least `[build-system]`, and service packages that use `src/` layout also rely on pytest import configuration (`[tool.pytest.ini_options] pythonpath = ["src"]`) for local test execution.
   - The prompt’s file scope also includes `ingress/src/ingress/__init__.py` and `ingress/tests/`, but the step checklist does not mention either of them.
   - As written, the step risks producing a directory that is in the workspace list but not actually shaped like the rest of the repo’s installable/testable members. The plan should explicitly include the package skeleton (`src/ingress/__init__.py`), build backend stanza, and test configuration.

2. **High: the body-size limit is under-specified in a way that can easily make it ineffective**
   - Step 1 requires HMAC verification over the raw request body and also requires a 1 MB body limit.
   - In FastAPI/Starlette, a naive implementation will call `await request.body()` to verify the signature, which means the whole payload may already be buffered before any size check runs.
   - The current plan does not say whether the limit is enforced via `Content-Length`, streaming reads with an early cutoff, middleware, or some other mechanism. That matters here because the safeguard is security-related, not just cosmetic validation.
   - The plan should explicitly define how the request is rejected before or during body consumption, and what status code is returned for oversized payloads.

3. **Medium: there is no planned regression coverage for the request safeguards introduced in this step**
   - The task prompt makes body limiting and basic rate limiting part of Step 1, but the only tests listed later are “correct HMAC forwards event” and “wrong HMAC returns 401.”
   - There is currently no coverage planned for the two new protections most likely to regress or be implemented incorrectly: oversized webhook bodies and repeated requests tripping the limiter.
   - Since these are explicit acceptance requirements for Step 1, the plan should add at least one test for a payload over the configured limit and one test proving the chosen rate-limit policy returns the expected rejection response.

## Overall

The step is pointed in the right direction, but I would not approve it as written yet. The plan needs to tighten up three things before implementation starts: define the full workspace-member scaffolding, specify a concrete/enforceable body-limit strategy, and add tests for the new safeguards rather than only for signature success/failure.

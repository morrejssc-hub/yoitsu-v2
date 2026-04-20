# TP-003 Status

## Mission
Create standalone ingress service for GitHub webhook → Pasloe event forwarding.

## Status
✅ Complete

## Review Level
**Level 2 — Plan + Code** (Blast=2, Novelty=2, Security=1, Reversibility=0 → Score=5)

## Steps

### Step 1: Create ingress workspace member
**Status:** ✅ Complete
**Iteration:** 2
**Current Step:** Step 6: Testing & Verification
**Last Updated:** 2026-04-20

- [x] Create `ingress/` directory structure
- [x] Create `ingress/pyproject.toml` with fastapi/uvicorn/httpx deps
- [x] Add to root workspace `pyproject.toml`
- [x] Create minimal FastAPI app with `/github/webhook` endpoint
- [x] Implement HMAC-SHA256 signature verification
- [x] Add request safeguards (1MB body limit and basic rate limiting)

### Step 2: Implement GitHub event mapping
**Status:** ✅ Complete

- [x] Map `pull_request.closed` (merged=true) → `kind=pr_merged`
- [x] Map `pull_request.closed` (merged=false) → `kind=pr_abandoned`
- [x] Map `check_suite.completed` (failure) → `kind=ci_failed`
- [x] Map `pull_request.synchronize` (mergeable=false) → `kind=pr_conflict`
- [x] Handle ambiguous GitHub payloads by logging/dropping unresolved PR notifications
- [x] Forward events to Pasloe `POST /events`
- [x] Use a fixed ingress source ID and synchronous Pasloe error handling
- [x] Emit PR webhook notifications under a dedicated ingress event type to avoid trigger collisions
- [x] Drop `pull_request` notifications that cannot produce a concrete PR URL

### Step 3: Add new event types to contracts
**Status:** ✅ Complete

- [x] Add `ingress.github.received` and `orchestrator.pr.updated` event type constants
- [x] Add typed payload models for ingress PR notifications and orchestrator PR updates
- [x] Update ingress to consume shared event type constants from contracts
- [x] Add contracts tests for the new ingress/orchestrator PR event schema

### Step 4: Extend trenni JobState and orchestrator
**Status:** ✅ Complete

- [x] Add `pr_url` field to JobState in state.py
- [x] Extract `pr_url` from `git.pr_opened` events in orchestrator apply()
- [x] Maintain `pr_url → job_id` index
- [x] Rebuild/persist PR routing state across checkpoint deserialize + replay
- [x] Add replay-safe `_handle_pr_event()` handling (log + emit live events only; resolver spawning deferred to Phase 4)
- [x] Make `pr_merged` handling idempotent against existing task terminal states
- [x] Add targeted Trenni tests for PR URL indexing and ingress webhook routing
- [x] Reapply `pr_merged` task completion during replay while suppressing live emissions
- [x] Support `git.pr_opened` PR URL fallback from `details.pr_url`

### Step 5: Create deployment quadlet
**Status:** ✅ Complete

- [x] Create `deploy/quadlet/yoitsu-v2-ingress.container`
- [x] Make ingress quadlet reach Pasloe with the project's localhost deployment convention
- [x] Re-simplify `ingress/src/ingress/app.py` to a single minimal webhook forwarder per supervisor directive

### Step 6: Testing & Verification
**Status:** ✅ Complete

- [x] Unit tests for webhook with correct HMAC
- [x] Unit tests for webhook with wrong HMAC (401)
- [x] Run test suites: ingress, trenni, contracts

## Discoveries

| Step | Discovery | Impact |
|------|-----------|--------|
| 2 | `trigger.external.received` is already consumed as a task trigger in Trenni, so ingress PR notifications need a distinct event type until the consumer path is updated. | Adjust Step 2/4 integration to use dedicated ingress event routing. |
| 6 | `uv run pytest` required `uv sync --all-packages` in this worktree so pytest and workspace packages were available from the shared `.venv`. | Verification now runs with the task's requested commands after syncing the workspace environment. |

| 2026-04-20 14:59 | Task started | Runtime V2 lane-runner execution |
| 2026-04-20 15:02 | Review R001 | plan Step 1: APPROVE |
| 2026-04-20 15:06 | Review R001 | code Step 1: APPROVE |
| 2026-04-20 15:08 | Review R001 | plan Step 2: APPROVE |
| 2026-04-20 15:10 | Review R001 | plan Step 2: UNKNOWN |
| 2026-04-20 15:13 | Review R001 | code Step 2: UNKNOWN |
| 2026-04-20 15:15 | Review R001 | code Step 2: APPROVE |
| 2026-04-20 15:17 | Review R001 | plan Step 3: UNKNOWN |
| 2026-04-20 15:19 | Review R001 | plan Step 3: UNKNOWN |
| 2026-04-20 15:21 | Review R001 | code Step 3: UNKNOWN |
| 2026-04-20 15:23 | Review R001 | code Step 3: APPROVE |
| 2026-04-20 15:25 | Review R001 | plan Step 4: UNKNOWN |
| 2026-04-20 15:27 | Review R001 | plan Step 4: APPROVE |
| 2026-04-20 15:32 | Review R001 | code Step 4: UNKNOWN |
| 2026-04-20 15:35 | Review R001 | code Step 4: APPROVE |
| 2026-04-20 15:37 | Review R001 | plan Step 5: APPROVE |

| 2026-04-20 15:37 | Agent reply | Received supervisor directive to abort immediately. Stopping execution without further changes. |
| 2026-04-20 15:37 | ⚠️ Steering | Supervisor directive: ABORT immediately. The implementation is over-engineered and taking too long. You are being terminated to restart with a simpler approach. |
| 2026-04-20 15:37 | Worker iter 1 | done in 2254s, tools: 164 |
| 2026-04-20 15:37 | Step 5 started | Create deployment quadlet |
| 2026-04-20 16:00 | Review R001 | code Step 5: REVISE |
| 2026-04-20 16:02 | ⚠️ Steering | Supervisor directed ingress app to be re-implemented as a single simple file (~50-80 lines), explicitly dropping rate limiting/lifespan/complex error handling. |
| 2026-04-20 16:05 | Review R001 | code Step 5: REVISE (superseded by supervisor simplification directive) |
| 2026-04-20 16:12 | Verification | `uv sync --all-packages` then `uv run pytest ingress/tests -x -q && uv run pytest trenni/tests -x -q && uv run pytest contracts/tests -x -q` passed |

| 2026-04-20 15:48 | ⚠️ Steering | CRITICAL DIRECTIVE: The current implementation is REJECTED for being over-engineered.  / 1. DELETE `ingress/src/ingress/app.py` and `ingress/`. / 2. RE-IMPLEMENT `ingress/src/ingress/app.py` as a SING |
| 2026-04-20 15:48 | ⚠️ Steering | Supervisor Directive: The previous implementation was over-engineered (277 lines). / YOUR GOAL: Re-implement `ingress/src/ingress/app.py` as a SINGLE simple file (~50-80 lines max). / NO RATE LIMITING |
| 2026-04-20 15:48 | Worker iter 2 | done in 658s, tools: 77 |
| 2026-04-20 15:48 | Task complete | .DONE created |
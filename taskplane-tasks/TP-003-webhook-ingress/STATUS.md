# TP-003 Status

## Mission
Create standalone ingress service for GitHub webhook → Pasloe event forwarding.

## Review Level
**Level 2 — Plan + Code** (Blast=2, Novelty=2, Security=1, Reversibility=0 → Score=5)

## Steps

### Step 1: Create ingress workspace member
**Status:** ⬜ Not Started

- [ ] Create `ingress/` directory structure
- [ ] Create `ingress/pyproject.toml` with fastapi/uvicorn/httpx deps
- [ ] Add to root workspace `pyproject.toml`
- [ ] Create minimal FastAPI app with `/github/webhook` endpoint
- [ ] Implement HMAC-SHA256 signature verification

### Step 2: Implement GitHub event mapping
**Status:** ⬜ Not Started

- [ ] Map `pull_request.closed` (merged=true) → `kind=pr_merged`
- [ ] Map `pull_request.closed` (merged=false) → `kind=pr_abandoned`
- [ ] Map `check_suite.completed` (failure) → `kind=ci_failed`
- [ ] Map `pull_request.synchronize` (mergeable=false) → `kind=pr_conflict`
- [ ] Forward events to Pasloe `POST /events`

### Step 3: Add new event types to contracts
**Status:** ⬜ Not Started

- [ ] Add `orchestrator.pr.updated` event type constant
- [ ] Add `OrchestratorPrUpdatedData` payload model

### Step 4: Extend trenni JobState and orchestrator
**Status:** ⬜ Not Started

- [ ] Add `pr_url` field to JobState in state.py
- [ ] Extract `pr_url` from `git.pr_opened` events in orchestrator apply()
- [ ] Maintain `pr_url → job_id` index
- [ ] Add `_handle_pr_event()` handler (log + emit events; resolver spawning deferred to Phase 4)

### Step 5: Create deployment quadlet
**Status:** ⬜ Not Started

- [ ] Create `deploy/quadlet/yoitsu-v2-ingress.container`

### Step 6: Testing & Verification
**Status:** ⬜ Not Started

- [ ] Unit tests for webhook with correct HMAC
- [ ] Unit tests for webhook with wrong HMAC (401)
- [ ] Run test suites: ingress, trenni, contracts

## Discoveries

| Step | Discovery | Impact |
|------|-----------|--------|
| — | — | — |

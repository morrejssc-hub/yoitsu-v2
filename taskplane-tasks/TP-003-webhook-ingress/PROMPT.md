# TP-003: Phase 3 — Webhook Ingress Service

## Mission

Create a standalone `ingress` service that receives GitHub webhooks, verifies HMAC signatures, maps GitHub events to yoitsu event schema, and forwards them to Pasloe. This closes the loop: PR merges / CI failures → yoitsu notification → automated response.

## Dependencies

- **Task:** TP-001 (need `coordinator.capability.completed` with `git.pr_opened` event for PR URL tracking)

## Context to Read First

- `CLAUDE.md` — project structure and conventions
- `contracts/src/yoitsu_contracts/events.py` — event type constants and payloads
- `pasloe/src/pasloe/` — Pasloe service structure (POST /events endpoint)
- `trenni/src/trenni/orchestrator.py` — `_handle_trigger` logic for webhook routing
- `deploy/quadlet/` — existing quadlet deployment files for reference

## File Scope

- `ingress/` (new workspace member — entire directory)
  - `ingress/pyproject.toml`
  - `ingress/src/ingress/__init__.py`
  - `ingress/src/ingress/app.py`
  - `ingress/tests/`
- `contracts/src/yoitsu_contracts/events.py` (modify — add `orchestrator.pr.updated` event type)
- `trenni/src/trenni/state.py` (modify — JobState add `pr_url` field)
- `trenni/src/trenni/orchestrator.py` (modify — `_handle_pr_event` handler)
- `deploy/quadlet/yoitsu-v2-ingress.container` (new file)

## Steps

### Step 1: Create ingress workspace member

- Create `ingress/` as a uv workspace member (add to root `pyproject.toml` workspace)
- `pyproject.toml` with dependencies: `fastapi`, `uvicorn`, `httpx`
- `ingress/src/ingress/app.py` — FastAPI app with:
  - `POST /github/webhook` endpoint
  - HMAC-SHA256 signature verification (`X-Hub-Signature-256` header, secret from `GITHUB_WEBHOOK_SECRET` env var)
  - Body size limit (e.g., 1MB)
  - Rate limiting (basic)

### Step 2: Implement GitHub event mapping

In `ingress/src/ingress/app.py`, map GitHub events to yoitsu schema:
- `pull_request.closed` + `merged=true` → `trigger.external.received` with `kind=pr_merged`, `pr_url`, `head_sha`
- `pull_request.closed` + `merged=false` → `trigger.external.received` with `kind=pr_abandoned`
- `check_suite.completed` + `conclusion=failure` → `trigger.external.received` with `kind=ci_failed`, `pr_url`
- `pull_request.synchronize` + `mergeable=false` → `trigger.external.received` with `kind=pr_conflict`

Forward mapped events to Pasloe `POST /events` (internal URL from `PASLOE_URL` env var).

### Step 3: Add new event types to contracts

In `contracts/src/yoitsu_contracts/events.py`:
- Add `ORCHESTRATOR_PR_UPDATED = "orchestrator.pr.updated"` to EventTypes
- Add `OrchestratorPrUpdatedData` payload model with fields: `job_id`, `pr_url`, `kind`, `head_sha`, `failure_excerpt` (optional)

### Step 4: Extend trenni JobState and orchestrator

- In `trenni/src/trenni/state.py`: Add `pr_url: str = ""` field to JobState
- In `trenni/src/trenni/orchestrator.py`:
  - In `apply()`: Extract `pr_url` from `git.pr_opened` events and store in JobState
  - Maintain `pr_url → job_id` index for webhook event routing
  - Add `_handle_pr_event()` method:
    - `kind=ci_failed` or `kind=pr_conflict` → signal for resolver (Phase 4)
    - `kind=pr_merged` → mark corresponding task as completed
    - For now, log and emit `orchestrator.pr.updated` event (actual resolver spawning is Phase 4)

### Step 5: Create deployment quadlet

- Create `deploy/quadlet/yoitsu-v2-ingress.container`:
  - Container listens on port 8090
  - Environment: `GITHUB_WEBHOOK_SECRET`, `PASLOE_URL`
  - Note: Cloudflare tunnel handles TLS; no reverse proxy needed

### Step 6: Testing & Verification

- Unit test: Send fake webhook with correct HMAC, assert forwarded event structure to mock Pasloe
- Unit test: Send webhook with wrong HMAC, assert 401 response
- Run `uv run pytest ingress/tests -x -q`
- Run `uv run pytest trenni/tests -x -q`
- Run `uv run pytest contracts/tests -x -q`

## Do NOT

- Do NOT add a reverse proxy (nginx/caddy) — Cloudflare tunnel handles TLS
- Do NOT modify Pasloe's event endpoint — ingress forwards to existing API
- Do NOT implement resolver spawning (that's Phase 4) — just emit events and log for now

## Git Commit Convention

Commit at step boundaries with message format:
```
TP-003: <step description>
```

## Testing & Verification

```bash
uv run pytest ingress/tests -x -q
uv run pytest trenni/tests -x -q
uv run pytest contracts/tests -x -q
```

## Must Update

- Root `pyproject.toml` — add `ingress` to workspace members

## Check If Affected

- `deploy/` — may need tunnel configuration docs
- `scripts/` — no smoke test changes needed for Phase 3

## Amendments


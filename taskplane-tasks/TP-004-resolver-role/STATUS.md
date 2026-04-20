# TP-004 Status

## Mission
Implement resolver role for automated PR conflict/CI failure resolution.

## Review Level
**Level 2 — Plan + Code** (Blast=2, Novelty=2, Security=0, Reversibility=0 → Score=4)

## Steps

### Step 1: Add roles section to bundle.yaml
**Status:** ✅ Complete
**Iteration:** 1
**Current Step:** Step 2: Create resolver prompt
**Last Updated:** 2026-04-20

- [x] Add `roles.names` with [worker, optimizer, implementer, resolver]
- [x] Set `default_entry: worker`, `default_exit: worker`

### Step 2: Create resolver prompt
**Status:** 🟡 In Progress

- [x] Create `factorio-bundle/prompts/resolver.md`
- [x] Add `factorio-bundle/roles/resolver.py` so the resolver role is loadable
- [x] Document Stage A (mechanical rebase) workflow
- [x] Document Stage B (LLM-assisted, constrained editing) workflow
- [x] Define exit conditions and constraints using existing runner behavior only
- [x] Represent abandonment and completion as normal agent termination summaries (no custom event emission or CI polling)
- [ ] Unignore and commit resolver bundle files so Step 2 changes are reviewable

### Step 3: Role-specific git capability setup
**Status:** ⬜ Not Started

- [ ] Add `"resolver"` to `_PUSH_ROLES`
- [ ] Implement resolver-specific `setup()`: fetch PR head, checkout existing branch

### Step 4: Add fetch/rebase helpers to git_ops.py
**Status:** ⬜ Not Started

- [ ] Implement `git_fetch_pr()`
- [ ] Implement `git_rebase_onto()` using subprocess

### Step 5: Extend orchestrator to spawn resolver jobs
**Status:** ⬜ Not Started

- [ ] Extend `_handle_pr_event()` to spawn resolver on ci_failed/pr_conflict
- [ ] Handle pr_merged → mark task completed

### Step 6: Testing & Verification
**Status:** ⬜ Not Started

- [ ] Run coordinator tests
- [ ] Run trenni tests
- [ ] Run contracts tests

## Discoveries

| Step | Discovery | Impact |
|------|-----------|--------|
| 2 | Resolver needs a dedicated `roles/resolver.py` module; prompt file alone is not loadable by runner. | Expanded Step 2 scope to include role wiring. |
| 2 | Resolver prompt must describe abandonment via normal completion text and exit immediately after push/stop; runner cannot emit arbitrary events or wait on CI. | Tightened Step 2 prompt contract to existing tool surface. |
| 2 | `factorio-bundle/` is gitignored, so resolver prompt/role changes must be explicitly unignored to make Step 2 reviewable. | Added a revision item to version the bundle files. |

| 2026-04-20 15:52 | Task started | Runtime V2 lane-runner execution |
| 2026-04-20 15:54 | Review R001 | plan Step 2: UNKNOWN |
| 2026-04-20 15:56 | Review R001 | plan Step 2: UNKNOWN |
| 2026-04-20 15:59 | Review R001 | plan Step 2: APPROVE |
| 2026-04-20 16:02 | Review R001 | code Step 2: UNKNOWN |

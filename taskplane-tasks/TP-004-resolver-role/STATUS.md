# TP-004 Status

## Mission
Implement resolver role for automated PR conflict/CI failure resolution.

## Review Level
**Level 2 — Plan + Code** (Blast=2, Novelty=2, Security=0, Reversibility=0 → Score=4)

## Steps

### Step 1: Add roles section to bundle.yaml
**Status:** ⬜ Not Started

- [ ] Add `roles.names` with [worker, optimizer, implementer, resolver]
- [ ] Set `default_entry: worker`, `default_exit: worker`

### Step 2: Create resolver prompt
**Status:** ⬜ Not Started

- [ ] Create `factorio-bundle/prompts/resolver.md`
- [ ] Document Stage A (mechanical rebase) workflow
- [ ] Document Stage B (LLM-assisted, constrained editing) workflow
- [ ] Define exit conditions and constraints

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
| — | — | — |

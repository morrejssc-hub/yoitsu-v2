# TP-005: Phase 5 — Cleanup & Documentation

## Mission

Clean up the codebase after the branch+PR migration: remove hard-coded default branch, update documentation, remove obsolete concepts.

## Dependencies

- **Task:** TP-001 (removing default branch only safe after TP-001 updates all call sites)

## Context to Read First

- `CLAUDE.md` — project structure
- `TODO.md` — current TODO list
- `redesign.md` — existing design documentation

## File Scope

- `coordinator/src/coordinator/git_ops.py` (modify — remove default branch)
- `TODO.md` (modify — add notes)
- `redesign.md` (modify — add "Branch + PR lifecycle" section)
- `factorio-bundle/capabilities/git.py` (modify — remove `_PUSH_ROLES` concept)

## Steps

### Step 1: Remove default branch="main" fallback from git_push

In `coordinator/src/coordinator/git_ops.py`:
- Change `git_push(..., branch: str = "main")` to `git_push(..., branch: str)` (no default)
- This forces all callers to explicitly specify the branch, preventing future misuse
- Verify all call sites pass branch explicitly (they should after TP-001)

### Step 2: Remove `_PUSH_ROLES` concept

In `factorio-bundle/capabilities/git.py`:
- After switching to branch mode, pushing to own branch is safe for any role
- Remove `_PUSH_ROLES` tuple and the role-based skip logic
- All roles should push to their own branch; only PR creation needs role gating

### Step 3: Update TODO.md

- Add entry: "Phase 1 completed — branch+PR mode active. If Phase 3 delayed, short-term fallback: add rebase-retry loop to git.py"

### Step 4: Update redesign.md

- Add a new section "Branch + PR lifecycle" documenting:
  - Per-job branch naming convention (`job/<job_id>`)
  - PR creation and auto-merge flow
  - Webhook event routing (Phase 3)
  - Resolver role (Phase 4)

### Step 5: Testing & Verification

- Run `uv run pytest coordinator/tests -x -q` — verify git_push still works with explicit branch
- Run `uv run pytest` — full test suite passes

## Do NOT

- Do NOT modify any functional logic beyond removing defaults/concepts
- Do NOT add new features

## Git Commit Convention

Commit at step boundaries with message format:
```
TP-005: <step description>
```

## Testing & Verification

```bash
uv run pytest coordinator/tests -x -q
uv run pytest
```

## Must Update

- `TODO.md`
- `redesign.md`

## Check If Affected

- None

## Amendments


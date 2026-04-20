# TP-002: Phase 2 — GitHub CI + Auto-Merge

## Mission

Add GitHub Actions CI workflow to factorio-bundle repository that validates Lua scripts on PR, enabling the auto-merge pipeline from TP-001 to function correctly.

## Dependencies

- **Task:** TP-001 (need `create_pull_request` + `enable_pr_auto_merge` functions for PR creation)

## Context to Read First

- `CLAUDE.md` — project structure
- `factorio-bundle/bundle.yaml` — understand bundle structure

## File Scope

- `factorio-bundle/.github/workflows/validate.yml` (new file)
- `factorio-bundle/scripts/*.lua` — CI targets these files

## Steps

### Step 1: Create GitHub Actions workflow

Create `factorio-bundle/.github/workflows/validate.yml`:
- Trigger on `pull_request` to `main` branch
- Job: `validate-lua`
  - Checkout the PR code
  - Install `luacheck` (or use `luac -p` for syntax check)
  - Run lint/syntax check on all `scripts/*.lua` files
  - Optional: validate `bundle.yaml` schema using a simple Python script that imports `yoitsu_contracts.bundle` loader
- Job: `validate-bundle`
  - Checkout the PR code
  - Run a Python one-liner or small script that loads `bundle.yaml` via `yoitsu_contracts.bundle.load_bundle_yaml()` to verify schema
- Both jobs must pass for PR to be mergeable

### Step 2: Document repository settings

Create a note in `factorio-bundle/` or project docs about required GitHub repo settings:
- Enable "Allow auto-merge" in repository settings
- Optionally: set branch protection rules for `main` (require CI pass)

### Step 3: Testing & Verification

- Manual: Push a PR with a deliberate Lua syntax error to the factorio-bundle repo — CI should fail
- Manual: Push a correct PR — CI should pass
- If `luacheck` is unavailable, fall back to `luac -p` (syntax-only)

## Do NOT

- Do NOT modify any Python source code in this task
- Do NOT change the coordinator or git_ops — this is purely a factorio-bundle repo change
- Do NOT add heavy CI dependencies — keep it minimal

## Git Commit Convention

Commit with message format:
```
TP-002: <description>
```

## Testing & Verification

- Manual PR testing against factorio-bundle GitHub repository
- Validate workflow YAML syntax: `yamllint factorio-bundle/.github/workflows/validate.yml` (if available)

## Must Update

- None (this is a new file in a separate git repo)

## Check If Affected

- `factorio-bundle/bundle.yaml` — no changes needed

## Amendments


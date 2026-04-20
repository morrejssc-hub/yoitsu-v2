# TP-004: Phase 4 — Resolver Role

## Mission

Implement the `resolver` role that automatically handles PR merge conflicts and CI failures. When webhook signals a conflict or CI failure, spawn a resolver agent that attempts mechanical rebase first, then falls back to LLM-assisted conflict resolution if needed.

## Dependencies

- **Task:** TP-001 (need branch-mode git capability — resolver uses same git infrastructure)
- **Task:** TP-003 (need webhook ingress + `_handle_pr_event` for conflict/failure detection)

## Context to Read First

- `CLAUDE.md` — project structure and conventions
- `factorio-bundle/capabilities/git.py` — git capability (role-specific setup branch)
- `coordinator/src/coordinator/git_ops.py` — add fetch/rebase helpers
- `trenni/src/trenni/orchestrator.py` — `_handle_pr_event` (extend to spawn resolver)
- `contracts/src/yoitsu_contracts/events.py` — event types
- `factorio-bundle/bundle.yaml` — add roles section

## File Scope

- `factorio-bundle/bundle.yaml` (modify — add roles section)
- `factorio-bundle/prompts/resolver.md` (new file)
- `factorio-bundle/capabilities/git.py` (modify — role-specific setup for resolver)
- `coordinator/src/coordinator/git_ops.py` (modify — add fetch/rebase helpers)
- `trenni/src/trenni/orchestrator.py` (modify — spawn resolver jobs from webhook events)
- `contracts/src/yoitsu_contracts/events.py` (check — may need resolver-specific events)

## Steps

### Step 1: Add roles section to bundle.yaml

Modify `factorio-bundle/bundle.yaml`:
- Add `roles` section:
  ```yaml
  roles:
    names: [worker, optimizer, implementer, resolver]
    default_entry: worker
    default_exit: worker
  ```
- `resolver` is NOT on the entry/exit chain — only triggered by PR events

### Step 2: Create resolver prompt

Create `factorio-bundle/prompts/resolver.md` with two-stage approach:
- **Stage A (mechanical rebase)**: `git fetch origin main && git rebase origin/main`
  - If succeeds: `git push --force-with-lease` and exit
  - If conflicts detected: proceed to Stage B
- **Stage B (LLM-assisted)**:
  - Agent is instructed to ONLY edit lines within `<<<<<<< / ======= / >>>>>>>` conflict markers
  - NOT allowed to: add new files, rewrite entire functions, modify non-conflict lines
  - If resolution requires going beyond these constraints: emit `agent.resolution.abandoned` and exit
- Context provided: `pr_url`, `base_branch=main`, `failure_reason` (CI log excerpt or conflict diff summary)
- Tools: bash (for git commands)
- Exit conditions: CI re-passed, explicitly abandoned, or Stage A succeeded

### Step 3: Role-specific git capability setup

In `factorio-bundle/capabilities/git.py`:
- For `resolver` role in `setup()`:
  - Instead of creating new `job/<job_id>` branch:
  - `git fetch origin pull/<pr_number>/head`
  - `git checkout FETCH_HEAD -b job/<original_job_id>`
  - This keeps the same branch name so `git_push` updates the existing PR
- Add `"resolver"` to `_PUSH_ROLES` tuple

### Step 4: Add fetch/rebase helpers to git_ops.py

In `coordinator/src/coordinator/git_ops.py`:
- Add `git_fetch_pr(repo_path: Path, pr_number: int) -> None`:
  - `git fetch origin pull/<pr_number>/head`
- Add `git_rebase_onto(repo_path: Path, onto: str = "origin/main") -> bool`:
  - Use `subprocess.run(["git", "rebase", onto])` (pygit2 rebase is incomplete)
  - Return True on success, False on conflict

### Step 5: Extend orchestrator to spawn resolver jobs

In `trenni/src/trenni/orchestrator.py` `_handle_pr_event()`:
- `kind=ci_failed` or `kind=pr_conflict` → spawn new job with:
  - `role=resolver`
  - `parent_task=original_task`
  - context: `pr_url`, `failure_excerpt`
- `kind=pr_merged` → mark corresponding task as completed (if not already)
- Use existing `_handle_job_requested` / spawn path

### Step 6: Testing & Verification

- Run `uv run pytest coordinator/tests -x -q`
- Run `uv run pytest trenni/tests -x -q`
- Run `uv run pytest contracts/tests -x -q`
- Manual: Create a PR conflict, verify resolver spawn logic

## Do NOT

- Do NOT change the core agent loop or runner code
- Do NOT modify the existing worker/implementer/optimizer prompts
- Do NOT change the webhook/ingress code (Phase 3)
- Do NOT add new dependencies

## Git Commit Convention

Commit at step boundaries with message format:
```
TP-004: <step description>
```

## Testing & Verification

```bash
uv run pytest coordinator/tests -x -q
uv run pytest trenni/tests -x -q
uv run pytest contracts/tests -x -q
```

## Must Update

- `factorio-bundle/bundle.yaml`

## Check If Affected

- `factorio-bundle/prompts/worker.md` — verify no resolver references
- `TODO.md` — update Phase 4 status

## Amendments


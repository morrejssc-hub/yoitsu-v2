# TP-001: Phase 1 — Git Capability Branch Mode

## Mission

Fix the parallel push conflict where 6 concurrent workers all push to `main` from the same HEAD, causing 5 of 6 pushes to fail. Switch git capability to **per-job branch + PR** workflow so parallel workers never conflict.

## Dependencies

- **None**

## Context to Read First

- `CLAUDE.md` — project structure and conventions
- `factorio-bundle/capabilities/git.py` — current git capability (key file to modify)
- `coordinator/src/coordinator/git_ops.py` — git operations library (add new functions here)
- `coordinator/src/coordinator/main.py` — finalize stage, `published_refs`
- `contracts/src/yoitsu_contracts/capability.py` — CapabilityContext contract

## File Scope

- `factorio-bundle/capabilities/git.py` (modify)
- `coordinator/src/coordinator/git_ops.py` (modify — add functions)
- `coordinator/src/coordinator/main.py` (modify — published_refs)
- `factorio-bundle/prompts/worker.md` (check if affected — git-related prompts)

## Steps

### Step 1: Modify setup() to create per-job work branch

In `factorio-bundle/capabilities/git.py`:
- After the existing `git_clone()` call in `setup()`, add a call to `git_checkout_work_branch(ctx.workspace_path, ctx.job_id)` (this function already exists in `git_ops.py` at line ~59 — it's currently dead code).
- This ensures all agent commits land on `job/<job_id>` branch instead of `main`.
- Update the `git.cloned` event to also include the branch name.

### Step 2: Modify finalize() to push to job branch and create PR

In `factorio-bundle/capabilities/git.py` `finalize()`:
- Change `git_push(... branch="main")` to `git_push(... branch=f"job/{ctx.job_id}")`.
- After successful push, call new function `create_pull_request()` (to be added in Step 3) with:
  - `remote_url` = workspace_repo
  - `head` = `f"job/{ctx.job_id}"`
  - `base` = `"main"`
  - `title` = descriptive title including job_id
  - `body` = summary of changes
- Emit a new event: `coordinator.capability.completed` with `data.name="git.pr_opened"`, `data.pr_url`, `data.pr_number`, `data.job_id`.
- Keep the existing `git.pushed` event but update it to reference the job branch.

### Step 3: Add create_pull_request() and enable_pr_auto_merge() to git_ops.py

In `coordinator/src/coordinator/git_ops.py`:
- Add `create_pull_request(remote_url: str, head: str, base: str, title: str, body: str) -> dict`:
  - Parse owner/repo from remote_url (handle both `https://github.com/owner/repo.git` and `git@github.com:owner/repo.git` formats)
  - Use `httpx` to POST to `https://api.github.com/repos/{owner}/{repo}/pulls`
  - Auth via `GITHUB_TOKEN` env var (Bearer token)
  - Return dict with `url`, `number`, `html_url`
  - **Do NOT** add PyGithub as a dependency — use httpx directly
- Add `enable_pr_auto_merge(pr_node_id: str, merge_method: str = "squash") -> dict`:
  - Use GraphQL mutation `enablePullRequestAutoMerge`
  - Auth via `GITHUB_TOKEN`
  - Return success status

### Step 4: Update coordinator main.py published_refs

In `coordinator/src/coordinator/main.py`:
- Update `_build_published_refs()` or the finalize flow to include PR URL in `published_refs` when available.
- The `git.pr_opened` event data should flow through to job completion metadata.

### Step 5: Testing & Verification

- Run `uv run pytest coordinator/tests` — ensure existing tests still pass
- Run `uv run pytest contracts/tests` — verify no contract breakage
- Manual verification: verify `git_checkout_work_branch` creates correct branch name format

## Do NOT

- Do NOT modify `git_push()` itself — it already supports arbitrary branch parameter
- Do NOT add PyGithub dependency — use httpx directly
- Do NOT change the EventSpec type system or add new top-level event types
- Do NOT touch `factorio-bundle/bundle.yaml` (that's Phase 4)
- Do NOT implement webhook/ingress/resolver (Phases 3-4)

## Git Commit Convention

Commit at step boundaries with message format:
```
TP-001: <step description>
```
Example: `TP-001: add per-job branch in git capability setup`

## Testing & Verification

Run component tests:
```bash
uv run pytest coordinator/tests -x -q
uv run pytest contracts/tests -x -q
```

## Must Update

- `TODO.md` — note Phase 1 completion status

## Check If Affected

- `redesign.md` — may need a "Branch + PR lifecycle" section reference
- `factorio-bundle/prompts/worker.md` — if it mentions git operations

## Amendments


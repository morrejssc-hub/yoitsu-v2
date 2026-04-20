# TP-001 Status

## Mission
Fix parallel push conflict by switching git capability to per-job branch + PR workflow.

## Review Level
**Level 1 — Plan Only** (Blast=1, Novelty=1, Security=0, Reversibility=0 → Score=2)

## Steps

### Step 1: Modify setup() to create per-job work branch
**Status:** ⬜ Not Started

- [ ] Add `git_checkout_work_branch(ctx.workspace_path, ctx.job_id)` after `git_clone()` in `setup()`
- [ ] Update `git.cloned` event to include branch name
- [ ] Verify `git_checkout_work_branch` handles edge cases (unborn repo)

### Step 2: Modify finalize() to push to job branch and create PR
**Status:** ⬜ Not Started

- [ ] Change push branch from `"main"` to `f"job/{ctx.job_id}"`
- [ ] Call `create_pull_request()` after successful push
- [ ] Emit `git.pr_opened` event with pr_url, pr_number
- [ ] Keep existing `git.pushed` event (updated for job branch)

### Step 3: Add create_pull_request() and enable_pr_auto_merge() to git_ops.py
**Status:** ⬜ Not Started

- [ ] Implement `create_pull_request()` using httpx + GitHub REST API
- [ ] Implement `enable_pr_auto_merge()` using GitHub GraphQL
- [ ] Add proper URL parsing for owner/repo extraction
- [ ] Handle both HTTPS and SSH remote URL formats

### Step 4: Update coordinator main.py published_refs
**Status:** ⬜ Not Started

- [ ] Include PR URL in `published_refs` when available
- [ ] Ensure `git.pr_opened` event data flows to job completion

### Step 5: Testing & Verification
**Status:** ⬜ Not Started

- [ ] Run `uv run pytest coordinator/tests -x -q`
- [ ] Run `uv run pytest contracts/tests -x -q`
- [ ] Verify no regressions in existing git ops

## Discoveries

| Step | Discovery | Impact |
|------|-----------|--------|
| — | — | — |

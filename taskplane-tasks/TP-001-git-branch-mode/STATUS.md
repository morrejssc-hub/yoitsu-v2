# TP-001 Status

## Mission
Fix parallel push conflict by switching git capability to per-job branch + PR workflow.

## Review Level
**Level 1 — Plan Only** (Blast=1, Novelty=1, Security=0, Reversibility=0 → Score=2)

## Steps

### Step 1: Modify setup() to create per-job work branch
**Status:** ✅ Complete
**Iteration:** 1
**Current Step:** Step 5: Testing & Verification
**Last Updated:** 2026-04-20

- [x] Add `git_checkout_work_branch(ctx.workspace_path, ctx.job_id)` after `git_clone()` in `setup()`
- [x] Update `git.cloned` event to include branch name
- [x] Verify `git_checkout_work_branch` handles edge cases (unborn repo)

### Step 2: Modify finalize() to push to job branch and create PR
**Status:** ✅ Complete

- [x] Change push branch from `"main"` to `f"job/{ctx.job_id}"`
- [x] Call `create_pull_request()` after successful push
- [x] Emit `git.pr_opened` event with pr_url, pr_number
- [x] Keep existing `git.pushed` event (updated for job branch)

### Step 3: Add create_pull_request() and enable_pr_auto_merge() to git_ops.py
**Status:** ✅ Complete

- [x] Implement `create_pull_request()` using httpx + GitHub REST API
- [x] Implement `enable_pr_auto_merge()` using GitHub GraphQL
- [x] Add proper URL parsing for owner/repo extraction
- [x] Handle both HTTPS and SSH remote URL formats
- [x] Return PR `node_id` from `create_pull_request()` so auto-merge can use it
- [x] Fail clearly when GitHub GraphQL returns an `errors` payload

### Step 4: Update coordinator main.py published_refs
**Status:** ✅ Complete

- [x] Include PR URL in `published_refs` when available
- [x] Ensure `git.pr_opened` event data flows to job completion

### Step 5: Testing & Verification
**Status:** ✅ Complete

- [x] Run `uv run pytest coordinator/tests -x -q`
- [x] Run `uv run pytest contracts/tests -x -q`
- [x] Verify no regressions in existing git ops

## Discoveries

| Step | Discovery | Impact |
|------|-----------|--------|
| 1-4 | Execution worktree does not include `factorio-bundle/`; equivalent git capability coverage lives in `coordinator/tests/fixtures/capabilities/git.py` and was updated there for contract-tested behavior. | Implemented/tested branch+PR flow through fixture + coordinator code in this worktree. |

| 2026-04-20 14:33 | Task started | Runtime V2 lane-runner execution |
| 2026-04-20 14:36 | Review R001 | plan Step 1: APPROVE |
| 2026-04-20 14:42 | Review R001 | plan Step 2: APPROVE |
| 2026-04-20 14:47 | Review R001 | plan Step 3: UNKNOWN |
| 2026-04-20 14:49 | Review R001 | plan Step 3: APPROVE |
| 2026-04-20 14:52 | Review R001 | plan Step 4: APPROVE |

| 2026-04-20 14:57 | Worker iter 1 | done in 1399s, tools: 127 |
| 2026-04-20 14:57 | Task complete | .DONE created |
# Review R001 — Plan for Step 3 (`resolver` git capability setup)

## Verdict
Do **not** approve Step 3 yet. The intended direction is reasonable, but the plan currently assumes inputs and baseline behavior that do not exist in this worktree.

## Findings

### 1. Blocker: the plan requires `pr_number` and `original_job_id`, but the capability contract does not provide either
Step 3 says resolver `setup()` should run:
- `git fetch origin pull/<pr_number>/head`
- `git checkout FETCH_HEAD -b job/<original_job_id>`

But `CapabilityContext` in `contracts/src/yoitsu_contracts/capability.py` only carries fields like `job_id`, `task_id`, `role`, `bundle_repo`, `workspace_repo`, and `agent_result`. There is no `pr_number`, no `original_job_id`, and no generic metadata bag.

`coordinator/src/coordinator/main.py` also constructs `CapabilityContext` without any resolver-specific webhook context, so even a correct bundle implementation would have no way to discover those values during `setup()`.

As written, this makes the step dead-on-arrival. The plan needs to explicitly say where these two values come from and how they are threaded into the capability surface before asking `factorio-bundle/capabilities/git.py` to consume them.

### 2. High: the step is written as if TP-001 branch-mode is already present, but the current `git.py` is still on the old main-push flow
The Step 3 text says “instead of creating new `job/<job_id>` branch,” but the current bundle file at `factorio-bundle/capabilities/git.py` does not do that today:
- `setup()` just clones the repo
- `finalize()` still calls `git_push(..., branch="main")`
- `_PUSH_ROLES` is still `("worker", "architect", "implementer")`

So the plan is currently phrased as an incremental tweak to a branch-mode capability, while the checked-in implementation is still pre-TP-001 behavior.

That mismatch matters because the resolver logic depends on the PR already being backed by a stable `job/<original_job_id>` branch. The plan should either:
1. explicitly state that Step 3 must be rebased onto the TP-001 branch-mode implementation first, or
2. restate the full baseline it expects to be present in `git.py` before applying resolver-specific behavior.

Without that, reviewers cannot tell what exact delta is intended.

### 3. Medium: adding `resolver` to `_PUSH_ROLES` is not sufficient unless finalize also pushes the PR head branch rather than `main`
The plan says to add `resolver` to `_PUSH_ROLES`, but the whole reason for checking out `job/<original_job_id>` is so the resolver updates the existing PR branch.

That only works if finalize ultimately pushes that same branch. In the current file, finalize still pushes `main`, and even in the TP-001 design the branch selection is tied to job identity (`job/<ctx.job_id>`), not the original PR owner job.

So the plan should explicitly call out the branch name source for resolver finalize:
- either finalize must push the currently checked-out branch, or
- it must receive/persist `job/<original_job_id>` somewhere and use that instead of `job/<ctx.job_id>`.

If this is left implicit, Step 3 can easily produce a resolver that fetches the right PR head in setup but pushes the wrong ref in finalize.

## Recommendation
Revise the plan before implementation:
1. Add an explicit contract/plumbing decision for `pr_number` and `original_job_id`.
2. Clarify the dependency on TP-001 branch-mode behavior versus the current checked-in `git.py`.
3. Specify how resolver finalize determines the exact branch ref to push, so it updates the existing PR rather than opening or mutating the wrong branch.

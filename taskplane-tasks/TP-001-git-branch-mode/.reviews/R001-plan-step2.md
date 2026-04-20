# Plan Review — TP-001 Step 2

## Findings

1. **Blocker: the step does not account for the no-op case where the agent made no commit**
   - `runner/src/runner/pipeline.py` sets `agent_result.git_ref` from `_try_git_commit(...)`, and that helper explicitly returns `None` when there are no changes to commit.
   - `coordinator/src/coordinator/git_ops.py::git_push()` also silently returns when the repo is unborn, so a naive “push succeeded, now open a PR” flow is ambiguous.
   - As written, Step 2 says to call `create_pull_request()` “after successful push,” but it does not define how finalize should decide whether there was anything to publish. Without an explicit guard, the capability can attempt to open a PR for an unchanged branch / empty repo and fail with GitHub 422-style errors.
   - The plan should require finalize to check for an actual commit to publish (most naturally via `ctx.agent_result.git_ref`) and emit a structured `skipped` finalize event when there is nothing to push / no PR to open.

2. **High: PR creation needs an idempotency story for finalize retries**
   - The proposed flow is “push branch, then create PR.” If coordinator finalize is retried after the branch push but before terminal completion, the second run will hit “PR already exists” from GitHub for the same `job/<job_id>` head branch.
   - The current plan does not say whether that condition should be treated as success, how the existing PR metadata should be recovered, or how duplicate `git.pr_opened` events should be avoided.
   - Because this task is moving publication into finalize, idempotency matters. The plan should explicitly state that duplicate-PR responses are handled as success by looking up / reusing the existing PR for `head=job/<job_id>, base=main`.

3. **Medium: the planned `git.pr_opened` event shape is inconsistent with the current capability-event convention**
   - The capability contract and tests in `contracts/src/yoitsu_contracts/capability.py` and `coordinator/tests/test_git_capability.py` consistently model capability events as:
     - `type="coordinator.capability.completed"`
     - `data.name="git"`
     - `data.phase="setup" | "finalize"`
     - sub-semantics in `data.details` (for example `details.action == "cloned"` / `"pushed"`).
   - Step 2 instead proposes `data.name="git.pr_opened"` with `pr_url`, `pr_number`, and `job_id` flattened at the top level. That will work at the validator level, but it creates an unnecessary second schema for git capability events and makes Step 4 parsing more awkward.
   - The plan should keep the existing shape: emit another `coordinator.capability.completed` event with `name="git"`, `phase="finalize"`, and `details={"action": "pr_opened", "pr_url": ..., "pr_number": ..., "branch": ...}`.

## Overall

The implementation direction is right, but I would not approve the Step 2 plan yet. It is missing the no-change skip path, it does not make PR creation idempotent across finalize retries, and it introduces an inconsistent event payload shape relative to the rest of the capability system. Once those are called out explicitly in the plan, this step should be straightforward to execute.

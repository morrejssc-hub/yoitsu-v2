# Review R001 — Code for Step 3 (`resolver` git capability setup)

## Scope reviewed
- Outer-repo `git diff 07b6dbd..HEAD` only changes task status/review bookkeeping for this step.
- Reviewed the actual Step 3 implementation in the nested `factorio-bundle/` repo, current HEAD `9566af9` (`TP-004: harden resolver git setup`), especially `factorio-bundle/capabilities/git.py`.

## Verdict
Request changes.

## Findings

### 1. High — resolver finalize still uses a normal push, so rebased PR branches will usually fail to update
- **Where:** `factorio-bundle/capabilities/git.py:105-107`, `coordinator/src/coordinator/git_ops.py:41-63`
- **Why this matters:** the resolver workflow is explicitly rebase-based. After `git rebase origin/main`, the branch history is rewritten, so updating the existing PR branch normally requires `--force-with-lease`.
- `finalize()` now includes `resolver` in `_PUSH_ROLES`, but it still calls the shared `git_push(...)`, and that helper performs a plain ref push:
  ```py
  refspec = f"refs/heads/{branch}:refs/heads/{branch}"
  remote.push([refspec], callbacks=callbacks)
  ```
- A plain push is rejected for the normal resolver success path (existing PR branch rebased onto newer `main`). I reproduced this with a local bare repo: rebasing `job/x` onto updated `origin/main` made `git push refs/heads/job/x:refs/heads/job/x` fail with `non-fast-forward`.
- Because `finalize()` catches the exception and reports `push_failed` as a completed capability event, the job can appear successful while leaving the PR branch unchanged.

**Suggested fix:** either teach `git_push()`/`finalize()` to use `--force-with-lease` semantics for `resolver`, or remove resolver from automatic finalize pushing and rely on an explicit force-with-lease push path that is modeled as required for resolver jobs.

## Summary
The branch-selection hardening from the earlier review looks good, and resetting with `git checkout -B ... FETCH_HEAD` fixes the stale-local-branch issue. The remaining blocker is that the capability still cannot reliably publish the rebased resolver result back to the PR branch because it uses a normal push instead of force-with-lease semantics.

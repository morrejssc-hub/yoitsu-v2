# Plan Review — TP-001 Step 1

## Findings

1. **Blocker: the plan targets a bundle file that is not present in this worktree**
   - `PROMPT.md` says Step 1 should modify `factorio-bundle/capabilities/git.py`, but that path does not exist in the checked-out tree (`find **/capabilities/git.py` only finds `coordinator/tests/fixtures/capabilities/git.py`).
   - As written, the step is not actionable or reviewable in this lane: there is no source file to patch, no bundle tests to update, and no way to confirm the event shape change against the real capability implementation.
   - The plan should first state where the real bundle capability is expected to come from in this environment, or adjust the implementation target if the bundle has moved / is intentionally excluded from the repo.

2. **High: Step 1 assumes `git_checkout_work_branch()` is ready to use, but the current helper does not handle unborn repos correctly**
   - In `coordinator/src/coordinator/git_ops.py`, `git_checkout_work_branch()` returns `job/<job_id>` immediately when `repo.head_is_unborn` is true, without updating `HEAD` or creating/checking out the branch.
   - That means for an empty remote repo, simply calling the existing helper after clone will not actually place future commits on `job/<job_id>`; the first commit will still follow whatever unborn `HEAD` currently points at.
   - The plan currently says to “verify `git_checkout_work_branch` handles edge cases,” but this is already a known functional gap in the helper. Step 1 should explicitly include fixing `git_checkout_work_branch()` (or replacing it) before relying on it.

3. **Medium: the plan lacks automated regression coverage for the branch-selection behavior it is introducing**
   - There are currently no tests covering `git_checkout_work_branch()` or any git-ops branch checkout behavior in `coordinator/tests`.
   - Step 1 changes core branch semantics, including the empty-repo edge case and the `git.cloned` event payload. Relying only on “manual verification” is weak for a concurrency-related bugfix.
   - The plan should add at least one automated test for: (a) non-empty clone switches to `job/<job_id>`, (b) empty/unborn repo sets up the correct target branch for the first commit, and (c) the emitted setup event includes the branch name in the expected payload location.

## Overall

The intended direction is correct, but Step 1 is currently under-specified in two important ways: it assumes an unavailable bundle file, and it assumes a helper that already has a known empty-repo bug. I would not approve the step plan until those are addressed.

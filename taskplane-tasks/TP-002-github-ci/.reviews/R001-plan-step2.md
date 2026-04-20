# Review: Plan for Step 2

I found a few plan-level gaps that should be resolved before Step 2 is implemented.

## Findings

### 1. The plan does not say **where** this documentation will live, which matters because `factorio-bundle/` is absent in this worktree
Step 2 currently only says “Document required GitHub repo settings,” but the task prompt allows that note to live either in `factorio-bundle/` or in project docs. That choice is important here because the status already notes that `factorio-bundle/` is not present in this worktree and is gitignored in this repo. Without choosing a concrete destination, the step is not really actionable or reviewable.

The plan should explicitly state one of these paths:
- create the note in the standalone `factorio-bundle` repo, or
- add the note to a specific doc file in this repo that operators will actually read when configuring the external bundle repo.

### 2. The documented settings need to include **squash merge enablement**, not just auto-merge + branch protection
TP-001’s auto-merge implementation calls `enable_pr_auto_merge(..., merge_method="squash")`, and `coordinator/src/coordinator/git_ops.py` defaults to `SQUASH`. That means repository settings must allow **squash merges**, or the GitHub auto-merge mutation can fail even if “Allow auto-merge” is enabled.

Right now Step 2 only mentions:
- “Allow auto-merge”
- optional branch protection for `main`

That is incomplete for this codebase’s actual behavior. The plan should explicitly document that the target GitHub repo must have **Squash merging enabled**.

### 3. “Optionally: set branch protection rules” is too weak for the stated mission
The mission is to make the PR auto-merge pipeline function correctly with CI gating. For that to be meaningful, `main` needs a branch protection rule that requires the CI checks to pass before merge. Otherwise:
- PRs are not actually gated by CI, and
- auto-merge provides little value because the PR may already be mergeable immediately.

The documentation plan should therefore name branch protection as a **required operational setting**, not an optional extra, and it should say which checks must be required (the two workflow jobs created in Step 1).

## Verdict

Not ready yet. Step 2 needs a concrete documentation target and should document the full set of repository settings that this pipeline actually depends on: **Allow auto-merge**, **enable squash merges**, and **protect `main` with required CI checks**.

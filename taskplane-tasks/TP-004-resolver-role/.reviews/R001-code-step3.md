# Review R001 — Code for Step 3 (`resolver` git capability setup)

## Scope reviewed
- Outer-repo `git diff 07b6dbd..HEAD` is empty for this step because the implementation lives in the nested `factorio-bundle/` repo.
- Reviewed nested bundle commit `26e3068` (`TP-004: add resolver git setup`), especially `factorio-bundle/capabilities/git.py`.

## Verdict
Request changes.

## Findings

### 1. High — `_extract_branch_name()` will treat `base_branch=main` as the PR branch and can push resolver output to `main`
- **Where:** `factorio-bundle/capabilities/git.py:25`, `:167-172`, `:204-209`
- **Why this is a bug:** the resolver prompt says the goal includes fields like `pr_url`, `base_branch`, and failure context (`factorio-bundle/prompts/resolver.md:9`).
- The regex uses the bare token `branch` with `re.search(...)`:
  ```py
  _BRANCH_RE = re.compile(r"(?:branch|head_ref|head branch|existing branch)\s*[:=]\s*(?P<branch>[A-Za-z0-9._/-]+)")
  ```
  That matches the `branch=main` substring inside `base_branch=main`.
- Result: `_setup_resolver_branch()` can choose `main` as `branch_name`, check out `main`, and `finalize()` will then push `main` instead of the existing PR branch.
- I verified the pattern does this on a representative goal string containing `base_branch=main`.

**Suggested fix:** require an anchored/explicit field name (for example `^head_branch:` / `^existing_branch:` on its own line), or stop scraping branch metadata from free-form goal text entirely and pass the PR head branch explicitly through structured context.

### 2. Medium — existing local branches are never moved to `FETCH_HEAD`, so retries can resolve/push stale code
- **Where:** `factorio-bundle/capabilities/git.py:182-193`
- **Why this is a bug:** after `git fetch origin pull/<pr>/head`, the code only creates the branch from `FETCH_HEAD` when the branch does not already exist. If the branch already exists locally, it just checks it out:
  ```py
  if branch_name in repo.branches.local:
      branch = repo.branches.local[branch_name]
      ref_name = branch.name
      repo.checkout(branch)
  ```
- That leaves the branch pointing at whatever commit it had before the fetch. On any rerun/retry in a reused workspace, the resolver will operate on stale branch state rather than the current PR head.

**Suggested fix:** when the local branch already exists, explicitly retarget/reset it to `FETCH_HEAD` before checkout (or delete and recreate it from `FETCH_HEAD`).

## Summary
The resolver-specific checkout direction is close, but the current branch-discovery logic is unsafe enough to target `main`, and the existing-branch path does not actually sync to the fetched PR head. I would not ship Step 3 until both are fixed.

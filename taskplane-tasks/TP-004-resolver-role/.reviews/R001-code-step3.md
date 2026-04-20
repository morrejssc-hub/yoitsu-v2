# Review R001 — Code for Step 3 (`resolver` git capability setup)

## Scope reviewed
- Outer-repo `git diff 07b6dbd..HEAD` (only review/status bookkeeping changed there).
- Actual Step 3 implementation in the nested `factorio-bundle/` repo, current HEAD `3ac0374` (`TP-004: force-push resolver branches`), especially `factorio-bundle/capabilities/git.py`.
- Related coordinator/runner plumbing used by the resolver flow: `coordinator/src/coordinator/git_ops.py`, `coordinator/src/coordinator/main.py`, and `trenni/src/trenni/supervisor.py`.

## Verdict
Request changes.

## Findings

### 1. High — resolver finalize switched from the credential-aware push path to raw `git push`, so HTTPS GitHub remotes will fail in production
- **Where:** `factorio-bundle/capabilities/git.py:107-109,229-236`, `coordinator/src/coordinator/git_ops.py:45-63`, `scripts/smoke-factorio.sh:21-26`, `trenni/src/trenni/supervisor.py:264-267`
- **Why this matters:** our normal deployment path uses GitHub HTTPS remotes and injects `GIT_TOKEN` into the coordinator environment. The existing `git_push()` helper explicitly exists to turn that token into `pygit2` credentials. The new resolver-only `_git_force_with_lease()` bypasses that helper and runs plain `git push --force-with-lease origin ...` via subprocess instead.
- Plain CLI git does **not** consume `GIT_TOKEN`/`GITHUB_TOKEN` automatically, and I don't see any credential helper / askpass setup in this repo. So for the exact remotes used by the smoke scripts (`https://github.com/...`), resolver finalize will now fail authentication even when ordinary worker/implementer pushes succeed.
- In other words, this fixes the non-fast-forward problem but regresses the authenticated push path for the resolver role.

**Suggested fix:** implement force-with-lease in the same credential-aware layer as `git_push()` (for example by extending `coordinator.git_ops` to support a resolver-specific force push with pygit2 credentials, or by configuring explicit auth for the subprocess path before claiming Step 3 complete).

### 2. High — the resolver prompt still tells the agent container to do `git push --force-with-lease`, but the agent env does not receive any git credentials
- **Where:** `factorio-bundle/prompts/resolver.md:21-24,34-37`, `coordinator/src/coordinator/main.py:531-548`, `trenni/src/trenni/supervisor.py:264-267`
- **Why this matters:** even after the capability-side fix above, the role's documented happy path is still “rebase, then `git push --force-with-lease`, then exit”. That push happens inside the **runner** container, not the coordinator.
- But `_build_agent_env()` only forwards LLM-related env vars; it does not pass through `GIT_TOKEN` or `GITHUB_TOKEN`. The supervisor injects `GIT_TOKEN` into the coordinator container, not the agent container.
- Result: the resolver role as currently specified cannot execute its Stage A / Stage B success path against the standard HTTPS GitHub remotes used by this project. The agent's push will fail before finalize even runs.

**Suggested fix:** either (a) pass git credentials through to the agent container for resolver jobs, or (b) change the resolver contract so the agent only rebases/resolves and the coordinator-owned finalize step performs the authenticated push.

## Summary
The branch-selection hardening looks good, and the switch to `checkout -B <branch> FETCH_HEAD` addresses the stale-local-branch issue from the prior review. The remaining blockers are both around authenticated publishing: the new force-with-lease implementation bypasses the repo's existing credential plumbing, and the resolver prompt still requires the agent container to push even though that container receives no git credentials.

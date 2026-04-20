"""Git operations using pygit2.

Intentionally thin — only the operations needed for Phase 0:
  - read the bundle HEAD sha
  - commit all workspace changes
  - set per-repo identity

Push is Phase 1+ (done by Coordinator).
"""

from __future__ import annotations

from pathlib import Path

import pygit2


def read_bundle_sha(bundle_path: Path) -> str:
    """Return the HEAD commit SHA of the bundle repo, or '' if not a repo."""
    try:
        repo = pygit2.Repository(str(bundle_path))
        if repo.head_is_unborn:
            return ""
        return str(repo.head.target)
    except pygit2.GitError:
        return ""


def ensure_identity(repo_path: Path, *, name: str, email: str) -> None:
    """Set user.name and user.email in the repo config if not already set."""
    repo = pygit2.Repository(str(repo_path))
    config = repo.config
    try:
        config["user.name"]
    except KeyError:
        config["user.name"] = name
    try:
        config["user.email"]
    except KeyError:
        config["user.email"] = email


def commit_all_changes(
    repo_path: Path,
    *,
    message: str,
    author_name: str = "Yoitsu Agent",
    author_email: str = "agent@yoitsu.local",
) -> str | None:
    """Stage all modifications and create a commit.

    Returns the commit SHA string, or None if there was nothing to commit.
    If there are no staged changes but HEAD exists (agent committed manually),
    returns the current HEAD SHA.
    """
    repo = pygit2.Repository(str(repo_path))

    # Check if HEAD already has a commit (agent may have committed manually)
    head_sha = None
    if not repo.head_is_unborn:
        head_sha = str(repo.head.target)

    # Stage all tracked + untracked files (respects .gitignore)
    index = repo.index
    index.read()
    index.add_all()
    index.write()

    # Nothing to commit?
    if repo.head_is_unborn:
        tree = index.write_tree()
        if not tree:
            return None
    else:
        tree = index.write_tree()
        head_commit = repo.get(repo.head.target)
        if head_commit and str(tree) == str(head_commit.tree.id):
            # No new changes to commit, but agent may have committed manually
            # Return existing HEAD SHA so caller sees the effective commit
            return head_sha

    author = pygit2.Signature(author_name, author_email)
    parents = [] if repo.head_is_unborn else [repo.head.target]

    oid = repo.create_commit(
        "HEAD",
        author,
        author,  # committer = author
        message,
        tree,
        parents,
    )
    return str(oid)

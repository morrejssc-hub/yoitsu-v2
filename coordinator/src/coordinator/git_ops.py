"""Git operations for the Coordinator: clone and push remote repos."""

from __future__ import annotations

from pathlib import Path

import pygit2
from loguru import logger


def git_clone(url: str, dest: str, *, branch: str = "main") -> Path:
    """Clone a remote URL into dest. Returns Path to clone."""
    dest_path = Path(dest)
    dest_path.mkdir(parents=True, exist_ok=True)

    # Convert local paths to file:// URLs for pygit2 compatibility
    clone_url = url
    if not url.startswith(("http://", "https://", "git://", "ssh://", "file://")):
        # Assume it's a local path
        clone_url = "file://" + str(Path(url).resolve())

    callbacks = pygit2.RemoteCallbacks(credentials=_make_credentials(url))
    logger.info(f"Cloning {clone_url} → {dest}")
    repo = pygit2.clone_repository(
        clone_url,
        str(dest_path),
        checkout_branch=branch,
        callbacks=callbacks,
    )
    logger.info(f"Cloned {url} @ {read_head_sha(dest_path)[:12]}")
    return dest_path


def git_push(
    repo_path: Path,
    remote_url: str,
    *,
    branch: str = "main",
    author_name: str = "Yoitsu Coordinator",
    author_email: str = "coordinator@yoitsu.local",
) -> None:
    """Push HEAD to the remote. Creates the branch if it doesn't exist."""
    repo = pygit2.Repository(str(repo_path))
    if repo.head_is_unborn:
        logger.debug(f"Skipping push — repo at {repo_path} has no commits")
        return

    callbacks = pygit2.RemoteCallbacks(credentials=_make_credentials(remote_url))
    remote = repo.remotes.create_anonymous(remote_url)
    refspec = f"refs/heads/{branch}:refs/heads/{branch}"
    try:
        remote.push([refspec], callbacks=callbacks)
        logger.info(f"Pushed {branch} → {remote_url}")
    except pygit2.GitError as exc:
        logger.error(f"Push failed: {exc}")
        raise


def git_checkout_work_branch(repo_path: Path, job_id: str) -> str:
    """Create and checkout job/<job_id> branch. Returns branch name."""
    repo = pygit2.Repository(str(repo_path))
    branch_name = f"job/{job_id}"
    branch_ref = f"refs/heads/{branch_name}"

    if repo.head_is_unborn:
        repo.set_head(branch_ref)
        logger.info(f"Set unborn HEAD to work branch: {branch_name}")
        return branch_name

    try:
        branch = repo.branches.local[branch_name]
    except KeyError:
        commit = repo.get(repo.head.target)
        branch = repo.branches.local.create(branch_name, commit)

    repo.checkout(branch)
    repo.set_head(branch.name)
    logger.info(f"Checked out work branch: {branch_name}")
    return branch_name


def read_head_sha(repo_path: Path) -> str:
    """Return HEAD commit SHA, or '' if not a repo or has no commits."""
    try:
        repo = pygit2.Repository(str(repo_path))
        if repo.head_is_unborn:
            return ""
        return str(repo.head.target)
    except pygit2.GitError:
        return ""


def _make_credentials(url: str) -> pygit2.Keypair | pygit2.UserPass | None:
    """Build credentials for the remote URL using environment variables."""
    import os
    token = os.environ.get("GIT_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token and ("https://" in url or "http://" in url):
        return pygit2.UserPass("x-token", token)
    ssh_key = os.environ.get("GIT_SSH_KEY_PATH")
    ssh_pub = os.environ.get("GIT_SSH_PUB_PATH", "")
    if ssh_key:
        return pygit2.Keypair("git", ssh_pub, ssh_key, "")
    return None

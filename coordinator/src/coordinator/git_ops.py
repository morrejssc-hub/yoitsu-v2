"""Git operations for the Coordinator: clone, branch, push, and PR helpers."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
import pygit2
from loguru import logger

_GITHUB_REPO_PATTERN = re.compile(
    r"(?:github\.com[:/]|ssh://git@github\.com/)(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$"
)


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
    pygit2.clone_repository(
        clone_url,
        str(dest_path),
        checkout_branch=branch,
        callbacks=callbacks,
    )
    logger.info(f"Cloned {url} @ {read_head_sha(dest_path)[:12]}")
    return dest_path


def git_checkout_ref(repo_path: Path, ref: str) -> None:
    """Checkout a specific immutable ref after clone.

    The checkout is detached so jobs are anchored to the supplied commit/ref
    instead of whatever the remote's default branch points at later.
    """
    if not ref:
        return
    candidates = [ref]
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", ref) and not ref.startswith("origin/"):
        candidates.append(f"origin/{ref}")

    errors: list[str] = []
    for candidate in candidates:
        try:
            subprocess.run(
                ["git", "checkout", "--detach", candidate],
                cwd=repo_path,
                check=True,
                capture_output=True,
                text=True,
            )
            logger.info(f"Checked out bundle ref {ref!r} in {repo_path}")
            return
        except subprocess.CalledProcessError as exc:
            errors.append(exc.stderr.strip() or exc.stdout.strip() or str(exc))
    raise RuntimeError(f"Failed to checkout ref {ref!r}: {'; '.join(errors)}")


def git_push(
    repo_path: Path,
    remote_url: str,
    *,
    branch: str = "main",
    author_name: str = "Yoitsu Coordinator",
    author_email: str = "coordinator@yoitsu.local",
    force_with_lease: bool = False,
) -> None:
    """Push HEAD to the remote. Creates the branch if it doesn't exist."""
    repo = pygit2.Repository(str(repo_path))
    if repo.head_is_unborn:
        logger.debug(f"Skipping push — repo at {repo_path} has no commits")
        return

    if force_with_lease:
        authenticated_remote = _with_cli_credentials(remote_url)
        try:
            subprocess.run(
                ["git", "push", "--force-with-lease", authenticated_remote, f"HEAD:refs/heads/{branch}"],
                cwd=repo_path,
                check=True,
                capture_output=True,
                text=True,
            )
            logger.info(f"Force-pushed {branch} → {remote_url}")
            return
        except subprocess.CalledProcessError as exc:
            message = exc.stderr.strip() or exc.stdout.strip() or str(exc)
            logger.error(f"Force push failed: {message}")
            raise RuntimeError(message) from exc

    callbacks = pygit2.RemoteCallbacks(credentials=_make_credentials(remote_url))
    remote = repo.remotes.create_anonymous(remote_url)
    refspec = f"refs/heads/{branch}:refs/heads/{branch}"
    try:
        remote.push([refspec], callbacks=callbacks)
        logger.info(f"Pushed {branch} → {remote_url}")
    except pygit2.GitError as exc:
        logger.error(f"Push failed: {exc}")
        raise


def git_fetch_pr(repo_path: Path, pr_number: int) -> None:
    """Fetch a pull request head into FETCH_HEAD."""
    try:
        subprocess.run(
            ["git", "fetch", "origin", f"pull/{pr_number}/head"],
            cwd=repo_path,
            check=True,
            capture_output=True,
            text=True,
        )
        logger.info(f"Fetched PR #{pr_number} into FETCH_HEAD")
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip() or exc.stdout.strip() or str(exc)
        logger.error(f"PR fetch failed: {message}")
        raise RuntimeError(message) from exc


def git_rebase_onto(repo_path: Path, onto: str = "origin/main") -> bool:
    """Rebase the current branch onto the given ref. Returns False on conflict."""
    try:
        subprocess.run(
            ["git", "rebase", onto],
            cwd=repo_path,
            check=True,
            capture_output=True,
            text=True,
        )
        logger.info(f"Rebased current branch onto {onto}")
        return True
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip() or exc.stdout.strip() or str(exc)
        if "conflict" in message.lower() or "could not apply" in message.lower():
            logger.warning(f"Rebase onto {onto} reported conflicts: {message}")
            return False
        logger.error(f"Rebase onto {onto} failed: {message}")
        raise RuntimeError(message) from exc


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


def create_pull_request(
    remote_url: str,
    head: str,
    base: str,
    title: str,
    body: str,
) -> dict[str, str | int]:
    """Create a GitHub pull request for the pushed work branch."""
    owner, repo = parse_github_remote(remote_url)
    with httpx.Client(base_url="https://api.github.com", timeout=30.0) as client:
        response = client.post(
            f"/repos/{owner}/{repo}/pulls",
            headers=_github_headers(),
            json={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
            },
        )
        response.raise_for_status()
    payload = response.json()
    return {
        "url": payload["url"],
        "number": payload["number"],
        "html_url": payload["html_url"],
        "node_id": payload["node_id"],
    }


def enable_pr_auto_merge(pr_node_id: str, merge_method: str = "SQUASH") -> dict[str, object]:
    """Enable GitHub auto-merge for a pull request via GraphQL."""
    mutation = """
    mutation EnableAutoMerge($pullRequestId: ID!, $mergeMethod: PullRequestMergeMethod!) {
      enablePullRequestAutoMerge(input: {
        pullRequestId: $pullRequestId,
        mergeMethod: $mergeMethod
      }) {
        pullRequest {
          id
          autoMergeRequest {
            enabledAt
            mergeMethod
          }
        }
      }
    }
    """
    with httpx.Client(base_url="https://api.github.com", timeout=30.0) as client:
        response = client.post(
            "/graphql",
            headers=_github_headers(),
            json={
                "query": mutation,
                "variables": {
                    "pullRequestId": pr_node_id,
                    "mergeMethod": merge_method.upper(),
                },
            },
        )
        response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise RuntimeError(f"GitHub auto-merge failed: {payload['errors']}")
    return payload["data"]["enablePullRequestAutoMerge"]


def parse_github_remote(remote_url: str) -> tuple[str, str]:
    """Extract (owner, repo) from HTTPS or SSH GitHub remotes."""
    match = _GITHUB_REPO_PATTERN.search(remote_url)
    if not match:
        raise ValueError(f"Unsupported GitHub remote URL: {remote_url}")
    return match.group("owner"), match.group("repo")


def read_head_sha(repo_path: Path) -> str:
    """Return HEAD commit SHA, or '' if not a repo or has no commits."""
    try:
        repo = pygit2.Repository(str(repo_path))
        if repo.head_is_unborn:
            return ""
        return str(repo.head.target)
    except pygit2.GitError:
        return ""


def _github_headers() -> dict[str, str]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GIT_TOKEN")
    if not token:
        raise RuntimeError("GITHUB_TOKEN or GIT_TOKEN is required for GitHub API operations")
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _make_credentials(url: str) -> pygit2.Keypair | pygit2.UserPass | None:
    """Build credentials for the remote URL using environment variables."""
    token = os.environ.get("GIT_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token and ("https://" in url or "http://" in url):
        return pygit2.UserPass("x-access-token", token)
    ssh_key = os.environ.get("GIT_SSH_KEY_PATH")
    ssh_pub = os.environ.get("GIT_SSH_PUB_PATH", "")
    if ssh_key:
        return pygit2.Keypair("git", ssh_pub, ssh_key, "")
    return None


def _with_cli_credentials(remote_url: str) -> str:
    """Embed token credentials into HTTPS remotes for git subprocess usage."""
    token = os.environ.get("GIT_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token or not remote_url.startswith(("https://", "http://")):
        return remote_url

    parts = urlsplit(remote_url)
    netloc = parts.netloc
    if "@" in netloc:
        netloc = netloc.split("@", 1)[1]
    auth_netloc = f"x-access-token:{quote(token, safe='')}@{netloc}"
    return urlunsplit((parts.scheme, auth_netloc, parts.path, parts.query, parts.fragment))

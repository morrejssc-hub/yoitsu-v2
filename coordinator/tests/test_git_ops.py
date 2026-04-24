from __future__ import annotations

import httpx
import pytest
import subprocess

from coordinator import git_ops


@pytest.mark.parametrize(
    ("remote_url", "expected"),
    [
        ("https://github.com/acme/widgets.git", ("acme", "widgets")),
        ("git@github.com:acme/widgets.git", ("acme", "widgets")),
        ("ssh://git@github.com/acme/widgets.git", ("acme", "widgets")),
    ],
)
def test_parse_github_remote_supports_common_formats(
    remote_url: str,
    expected: tuple[str, str],
) -> None:
    assert git_ops.parse_github_remote(remote_url) == expected


def test_parse_github_remote_rejects_non_github_url() -> None:
    with pytest.raises(ValueError, match="Unsupported GitHub remote URL"):
        git_ops.parse_github_remote("https://gitlab.com/acme/widgets.git")


def test_create_pull_request_posts_expected_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers["Authorization"]
        captured["body"] = request.read().decode()
        return httpx.Response(
            201,
            json={
                "url": "https://api.github.com/repos/acme/widgets/pulls/7",
                "number": 7,
                "html_url": "https://github.com/acme/widgets/pull/7",
                "node_id": "PR_kwDOAAABCD",
            },
        )

    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: client)

    pr = git_ops.create_pull_request(
        remote_url="git@github.com:acme/widgets.git",
        head="job/job-123",
        base="main",
        title="[job-123] Automated changes",
        body="Summary",
    )

    assert pr["number"] == 7
    assert pr["html_url"] == "https://github.com/acme/widgets/pull/7"
    assert captured["path"] == "/repos/acme/widgets/pulls"
    assert captured["auth"] == "Bearer secret-token"
    assert '"head":"job/job-123"' in captured["body"]


def test_enable_pr_auto_merge_posts_graphql_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers["Authorization"]
        captured["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={
                "data": {
                    "enablePullRequestAutoMerge": {
                        "pullRequest": {
                            "id": "PR_kwDOAAABCD",
                            "autoMergeRequest": {
                                "enabledAt": "2026-04-20T00:00:00Z",
                                "mergeMethod": "SQUASH",
                            },
                        }
                    }
                }
            },
        )

    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: client)

    result = git_ops.enable_pr_auto_merge("PR_kwDOAAABCD", merge_method="squash")

    assert captured["path"] == "/graphql"
    assert captured["auth"] == "Bearer secret-token"
    assert '"pullRequestId":"PR_kwDOAAABCD"' in captured["body"]
    assert '"mergeMethod":"SQUASH"' in captured["body"]
    assert result["pullRequest"]["autoMergeRequest"]["mergeMethod"] == "SQUASH"



def test_enable_pr_auto_merge_raises_on_graphql_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"errors": [{"message": "auto-merge disabled"}]},
        )

    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: client)

    with pytest.raises(RuntimeError, match="GraphQL auto-merge failed|GitHub auto-merge failed"):
        git_ops.enable_pr_auto_merge("PR_kwDOAAABCD")


def test_https_token_credentials_use_github_access_token_username(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_TOKEN", "secret-token")

    credentials = git_ops._make_credentials("https://github.com/acme/widgets.git")

    assert credentials is not None
    assert credentials.credential_tuple == ("x-access-token", "secret-token")


def test_cli_credentials_embed_github_access_token_username(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_TOKEN", "secret/token")

    remote = git_ops._with_cli_credentials("https://github.com/acme/widgets.git")

    assert remote == "https://x-access-token:secret%2Ftoken@github.com/acme/widgets.git"


def test_git_checkout_ref_detaches_requested_ref(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    git_ops.git_checkout_ref(tmp_path, "abc123")

    assert calls == [["git", "checkout", "--detach", "abc123"]]


def test_git_checkout_ref_falls_back_to_origin_branch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[-1] == "feature":
            raise subprocess.CalledProcessError(1, cmd, stderr="missing")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    git_ops.git_checkout_ref(tmp_path, "feature")

    assert calls == [
        ["git", "checkout", "--detach", "feature"],
        ["git", "checkout", "--detach", "origin/feature"],
    ]

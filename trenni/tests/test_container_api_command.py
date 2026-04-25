import asyncio

from fastapi import HTTPException

from trenni import container_api


class _FakeControlPlane:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.tokens = {"valid-token": "pod-1"}

    def resolve_pod_by_token(self, token: str) -> str | None:
        return self.tokens.get(token)

    def start_container_in_pod(
        self,
        pod_id: str,
        *,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
    ) -> str:
        self.calls.append(
            {
                "pod_id": pod_id,
                "name": name,
                "image": image,
                "env": env,
                "volumes": volumes,
                "command": command,
                "ports": ports,
            }
        )
        return "container-1"

    def get_evolution_state(self) -> dict:
        return {
            "accepted_baseline_sha": "a" * 40,
            "latest_candidate_sha": "b" * 40,
            "last_audit": None,
            "unreviewed_head_sha": "b" * 40,
            "recommended_audit_candidate_sha": "b" * 40,
        }


def _body() -> container_api.StartContainerRequest:
    return container_api.StartContainerRequest(
        name="agent",
        image="localhost/runner:dev",
        env={"A": "1"},
        volumes=["v1:/x:rw"],
        command=["python", "-m", "runner", "--bundle", "/volumes/bundle"],
        ports=[],
    )


def test_start_container_passes_command_to_control_plane() -> None:
    fake = _FakeControlPlane()
    container_api.init(fake)

    pod_id = container_api.require_pod(authorization="Bearer valid-token")
    resp = asyncio.run(container_api.start_container(_body(), pod_id=pod_id))

    assert resp.container_id == "container-1"
    assert fake.calls
    assert fake.calls[0]["pod_id"] == "pod-1"
    assert fake.calls[0]["command"] == _body().command


def test_require_pod_rejects_missing_token() -> None:
    fake = _FakeControlPlane()
    container_api.init(fake)

    raised = None
    try:
        container_api.require_pod(authorization=None)
    except HTTPException as exc:
        raised = exc
    assert raised is not None
    assert raised.status_code == 401


def test_require_pod_rejects_unknown_token() -> None:
    fake = _FakeControlPlane()
    container_api.init(fake)

    raised = None
    try:
        container_api.require_pod(authorization="Bearer wrong-token")
    except HTTPException as exc:
        raised = exc
    assert raised is not None
    assert raised.status_code == 401


def test_evolution_state_forwards_to_control_plane() -> None:
    fake = _FakeControlPlane()
    container_api.init(fake)

    resp = asyncio.run(container_api.evolution_state())

    assert resp["accepted_baseline_sha"] == "a" * 40
    assert resp["recommended_audit_candidate_sha"] == "b" * 40

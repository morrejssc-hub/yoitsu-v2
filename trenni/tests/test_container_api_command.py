import asyncio
from types import SimpleNamespace

from trenni import container_api


class _FakePodManager:
    def __init__(self) -> None:
        self.calls: list[dict] = []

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


def test_start_container_passes_command_to_pod_manager() -> None:
    fake = _FakePodManager()
    container_api.init(fake, SimpleNamespace(jobs={}))
    body = container_api.StartContainerRequest(
        name="agent",
        image="localhost/runner:dev",
        env={"A": "1"},
        volumes=["v1:/x:rw"],
        command=["python", "-m", "runner", "--bundle", "/volumes/bundle"],
        ports=[],
    )

    resp = asyncio.run(container_api.start_container("pod-1", body))

    assert resp.container_id == "container-1"
    assert fake.calls
    assert fake.calls[0]["command"] == body.command

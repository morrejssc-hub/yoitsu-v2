from types import SimpleNamespace

from trenni.control_plane import ControlPlane


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.state = SimpleNamespace(
            jobs={
                "job-1": SimpleNamespace(job_id="job-1", pod_id="pod-1"),
                "job-2": SimpleNamespace(job_id="job-2", pod_id="pod-2"),
            },
            cursor=None,
        )
        self.started: list[dict] = []
        self.stopped: list[tuple[str, str]] = []
        self.stop_result = True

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
        self.started.append({
            "pod_id": pod_id,
            "name": name,
            "image": image,
            "env": env,
            "volumes": volumes,
            "command": command,
            "ports": ports,
        })
        return f"{pod_id}-{name}"

    def stop_container(self, pod_id: str, container_id: str) -> bool:
        self.stopped.append((pod_id, container_id))
        return self.stop_result

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        return {"state": "running"}

    def resolve_pod_by_token(self, token: str) -> str | None:
        return None

    def drain_emissions(self) -> list[tuple[str, dict]]:
        return []

    def _requeue_emissions(self, emissions: list[tuple[str, dict]]) -> None:
        raise AssertionError(f"unexpected requeue: {emissions}")

    def process_events(self, events: list[dict]) -> None:
        pass

    def launch_ready_jobs(self) -> None:
        pass

    def pending_backfill_jobs(self, now: float, window: float) -> list[tuple[str, str, int]]:
        return []

    def handle_backfill_result(self, job_id: str, event_types: set[str], exit_code: int) -> None:
        pass

    def emit_pending_task_terminals(self) -> None:
        pass

    def replay(self, events: list[dict]) -> None:
        pass

    def emit_pending_task_creations(self) -> None:
        pass


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        pasloe_url="http://pasloe.test",
        poll_interval_seconds=1.0,
        supervisor_backfill_seconds=30.0,
    )


def test_start_container_emits_supervisor_container_started(monkeypatch) -> None:
    tm = _FakeOrchestrator()
    cp = ControlPlane(_settings(), tm)
    emitted: list[tuple[str, dict]] = []
    monkeypatch.setattr(cp._pasloe, "append_event", lambda event_type, *, data: emitted.append((event_type, data)))

    container_id = cp.start_container_in_pod(
        "pod-1",
        name="sidecar",
        image="example/sidecar:latest",
        env={"A": "1"},
        volumes=["/tmp:/tmp"],
        command=["serve"],
        ports=["8080:8080"],
    )

    assert container_id == "pod-1-sidecar"
    assert emitted == [
        (
            "supervisor.container_started",
            {
                "pod_id": "pod-1",
                "job_id": "job-1",
                "container_id": "pod-1-sidecar",
                "name": "sidecar",
                "image": "example/sidecar:latest",
            },
        )
    ]


def test_stop_container_emits_only_when_removed(monkeypatch) -> None:
    tm = _FakeOrchestrator()
    cp = ControlPlane(_settings(), tm)
    emitted: list[tuple[str, dict]] = []
    monkeypatch.setattr(cp._pasloe, "append_event", lambda event_type, *, data: emitted.append((event_type, data)))

    cp.stop_container("pod-1", "pod-1-sidecar")

    assert tm.stopped == [("pod-1", "pod-1-sidecar")]
    assert emitted == [
        (
            "supervisor.container_stopped",
            {
                "pod_id": "pod-1",
                "job_id": "job-1",
                "container_id": "pod-1-sidecar",
            },
        )
    ]

    tm.stop_result = False
    emitted.clear()
    cp.stop_container("pod-1", "pod-1-sidecar")

    assert tm.stopped[-1] == ("pod-1", "pod-1-sidecar")
    assert emitted == []


def test_container_audit_emit_failure_does_not_raise(monkeypatch) -> None:
    tm = _FakeOrchestrator()
    cp = ControlPlane(_settings(), tm)

    def fail(event_type: str, *, data: dict) -> None:
        raise RuntimeError("pasloe down")

    monkeypatch.setattr(cp._pasloe, "append_event", fail)

    container_id = cp.start_container_in_pod(
        "pod-1",
        name="sidecar",
        image="example/sidecar:latest",
        env={},
        volumes=[],
    )
    cp.stop_container("pod-1", container_id)

    assert container_id == "pod-1-sidecar"
    assert tm.started[0]["name"] == "sidecar"
    assert tm.stopped == [("pod-1", "pod-1-sidecar")]

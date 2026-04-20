"""Job lifecycle management: pod create + coordinator boot + watcher.

Backend: Podman CLI via subprocess. Owns pod-scoped credentials and the
mapping pod_id → coordinator container, so the Orchestrator only sees
the high-level launch_job / destroy_job interface.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from loguru import logger

from trenni.state import JobState


def _run(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    """Run a podman command. Logs and raises on failure."""
    cmd = ["podman"] + args
    logger.debug(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(
            f"podman {args[0]} failed (rc={result.returncode}): {result.stderr.strip()}"
        )
    return result


class Supervisor:
    def __init__(
        self,
        *,
        pasloe_url: str,
        trenni_url: str,
        coordinator_image: str,
        agent_image: str,
    ) -> None:
        self._pasloe_url = pasloe_url
        self._trenni_url = trenni_url
        self._coordinator_image = coordinator_image
        self._agent_image = agent_image
        # Per-pod bearer tokens. Coordinator receives its token via POD_TOKEN
        # env; container_api uses resolve_pod_by_token() for inbound auth.
        # In-memory only — Trenni crash means all pods die anyway.
        self._token_to_pod: dict[str, str] = {}
        self._pod_to_token: dict[str, str] = {}
        # pod_id → coordinator container name (used by watcher).
        self._coordinator_containers: dict[str, str] = {}

    # ------------------------------------------------------------------
    # High-level: Orchestrator calls these.
    # ------------------------------------------------------------------

    def launch_job(
        self,
        job: JobState,
        *,
        on_exit: Callable[[str, str, int], None],
        emit_event: Callable[[str, dict], None] | None = None,
    ) -> str:
        """Create the pod, start its Coordinator, and begin watching for exit.

        Raises on any setup failure. On success, emits supervisor.job.launched
        via emit_event (if provided) — keeping the emitter co-located with the
        pod lifecycle operation. The failure path (supervisor.job.failed) remains
        in Orchestrator since it catches the exception from this call.
        """
        pod_id = self._pod_id_for_job(job.job_id)
        self._create_pod(pod_id)
        coordinator_name = self._start_coordinator(pod_id, job)
        self._coordinator_containers[pod_id] = coordinator_name
        self._watch_pod_async(pod_id, job.job_id, coordinator_name, on_exit=on_exit)
        if emit_event is not None:
            emit_event("supervisor.job.launched", {
                "job_id": job.job_id,
                "task_id": job.task_id,
                "pod_id": pod_id,
                "role": job.role,
            })
        return pod_id

    def destroy_job(self, pod_id: str) -> None:
        """Tear down the pod and revoke its credentials."""
        _run(["pod", "stop", pod_id, "--time", "10"], check=False)
        _run(["pod", "rm", "-f", pod_id], check=False)
        self._coordinator_containers.pop(pod_id, None)
        self._revoke_pod_token(pod_id)
        logger.info(f"Destroyed pod: {pod_id}")

    # ------------------------------------------------------------------
    # Container primitives: container_api forwards Coordinator requests here.
    # ------------------------------------------------------------------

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
        """Start an arbitrary container in a pod."""
        container_name = f"{pod_id}-{name}"
        args = [
            "run", "--detach",
            "--pod", pod_id,
            "--name", container_name,
        ]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        for v in volumes:
            args += ["-v", v]
        for p in (ports or []):
            args += ["-p", p]
        args.append(image)
        if command:
            args += command

        _run(args)
        logger.info(f"Started container {name!r} in pod {pod_id}")
        return container_name

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        """Return {state, exit_code?} for a container."""
        result = _run(
            ["inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", container_id],
            check=False,
        )
        if result.returncode != 0:
            return {"state": "unknown"}
        parts = result.stdout.strip().split()
        state = parts[0] if parts else "unknown"
        exit_code = int(parts[1]) if len(parts) > 1 else None
        if state in ("running",):
            return {"state": "running"}
        return {"state": "exited", "exit_code": exit_code}

    def stop_container(self, pod_id: str, container_id: str) -> bool:
        """Stop and remove a container. Returns True iff rm succeeded.

        A False return means the container did not exist or removal failed —
        callers relying on this for audit emission must not treat it as
        a successful stop.
        """
        _run(["stop", container_id], check=False)
        rm = _run(["rm", "-f", container_id], check=False)
        return rm.returncode == 0

    # ------------------------------------------------------------------
    # Authn: container_api dependency calls this on inbound requests.
    # ------------------------------------------------------------------

    def resolve_pod_by_token(self, token: str) -> str | None:
        """Reverse-lookup the pod_id for a bearer token. None on miss."""
        return self._token_to_pod.get(token)

    # ------------------------------------------------------------------
    # Internal helpers.
    # ------------------------------------------------------------------

    def _create_pod(self, pod_id: str) -> str:
        """Create a named Podman pod with host network. Returns the pod token."""
        _run(["pod", "create", "--name", pod_id, "--network", "host"])
        for vol in self._pod_volumes(pod_id):
            _run(["volume", "create", vol], check=False)
        token = self._issue_pod_token(pod_id)
        logger.info(f"Created pod: {pod_id}")
        return token

    def _issue_pod_token(self, pod_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._token_to_pod[token] = pod_id
        self._pod_to_token[pod_id] = token
        return token

    def _revoke_pod_token(self, pod_id: str) -> None:
        token = self._pod_to_token.pop(pod_id, None)
        if token is not None:
            self._token_to_pod.pop(token, None)

    def _start_coordinator(self, pod_id: str, job: JobState) -> str:
        """Start the Coordinator container inside pod. Returns container name."""
        container_name = f"{pod_id}-coordinator"
        env = self._coordinator_env(job, pod_id=pod_id)
        mounts = self._coordinator_mounts(pod_id)

        args = [
            "run", "--detach",
            "--pod", pod_id,
            "--name", container_name,
        ]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        for m in mounts:
            args += ["-v", m]
        args.append(self._coordinator_image)

        _run(args)
        logger.info(f"Started Coordinator in pod {pod_id}: {container_name}")
        return container_name

    def _watch_pod_async(
        self,
        pod_id: str,
        job_id: str,
        coordinator_container: str,
        on_exit: Callable[[str, str, int], None],
    ) -> None:
        """Background thread: poll Coordinator container until it exits."""
        def _watch() -> None:
            while True:
                status = self.get_container_status(pod_id, coordinator_container)
                if status.get("state") == "exited":
                    exit_code = status.get("exit_code", -1) or 0
                    logger.info(
                        f"Pod {pod_id} Coordinator exited (code={exit_code})"
                    )
                    on_exit(pod_id, job_id, exit_code)
                    return
                time.sleep(5)

        t = threading.Thread(target=_watch, daemon=True, name=f"watch-{pod_id[:8]}")
        t.start()

    def _coordinator_env(
        self,
        job: JobState,
        *,
        pod_id: str | None = None,
    ) -> dict[str, str]:
        import os
        resolved_pod_id = pod_id or job.pod_id or ""
        # POD_TOKEN is the auth credential the Coordinator presents back
        # to Trenni's container API. POD_ID is kept only for log/diagnostic
        # readability — it's not a secret and not accepted as auth.
        # POD_*_VOL and POD_TRENNI_URL are injected for fail-fast validation
        # in the Coordinator.
        token = self._pod_to_token.get(resolved_pod_id, "")
        env = {
            "BUNDLE_REPO": job.bundle_url,
            "WORKSPACE_REPO": job.workspace_repo or job.bundle_url,
            "JOB_ID": job.job_id,
            "TASK_ID": job.task_id,
            "ROLE": job.role,
            "GOAL": job.goal,
            "PASLOE_URL": self._pasloe_url,
            "POD_ID": resolved_pod_id,
            "POD_TOKEN": token,
            "POD_TRENNI_URL": self._trenni_url,
            "POD_BUNDLE_VOL": f"{resolved_pod_id}-bundle-vol",
            "POD_TARGET_VOL": f"{resolved_pod_id}-target-vol",
            "POD_COMMS_VOL": f"{resolved_pod_id}-comms-vol",
            "AGENT_IMAGE": self._agent_image,
        }
        for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "GIT_TOKEN", "RUNNER_LLM_MODEL"):
            val = os.environ.get(key)
            if val:
                env[key] = val
        return env

    def _coordinator_mounts(self, pod_id: str) -> list[str]:
        return [
            f"{pod_id}-bundle-vol:/volumes/bundle:rw",
            f"{pod_id}-target-vol:/volumes/target:rw",
            f"{pod_id}-artifacts-vol:/volumes/artifacts:rw",
            f"{pod_id}-comms-vol:/volumes/comms:rw",
        ]

    def _pod_volumes(self, pod_id: str) -> list[str]:
        return [
            f"{pod_id}-bundle-vol",
            f"{pod_id}-target-vol",
            f"{pod_id}-artifacts-vol",
            f"{pod_id}-comms-vol",
        ]

    @staticmethod
    def _pod_id_for_job(job_id: str) -> str:
        return f"yoitsu-{job_id[:12]}"

"""Podman pod and container lifecycle management.

Uses the Podman CLI via subprocess rather than podman-py, which avoids
SDK version fragility and works wherever `podman` is in PATH.
"""

from __future__ import annotations

import subprocess
import threading
import time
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


class PodManager:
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

    def create_pod(self, pod_id: str) -> None:
        """Create a named Podman pod with host network."""
        _run(["pod", "create", "--name", pod_id, "--network", "host"])
        for vol in self._pod_volumes(pod_id):
            _run(["volume", "create", vol], check=False)
        logger.info(f"Created pod: {pod_id}")

    def start_coordinator(self, pod_id: str, job: JobState) -> str:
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
        """Container primitives API: start an arbitrary container in a pod."""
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
        # Normalize podman states to running / exited
        if state in ("running",):
            return {"state": "running"}
        return {"state": "exited", "exit_code": exit_code}

    def stop_container(self, pod_id: str, container_id: str) -> None:
        _run(["stop", container_id], check=False)
        _run(["rm", "-f", container_id], check=False)

    def watch_pod_async(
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

    def destroy_pod(self, pod_id: str) -> None:
        """Stop and remove the pod and its containers."""
        _run(["pod", "stop", pod_id, "--time", "10"], check=False)
        _run(["pod", "rm", "-f", pod_id], check=False)
        logger.info(f"Destroyed pod: {pod_id}")

    def _coordinator_env(
        self,
        job: JobState,
        *,
        pod_id: str | None = None,
    ) -> dict[str, str]:
        import os
        env = {
            "BUNDLE_REPO": job.bundle_url,
            "TARGET_REPO": job.target_repo or job.bundle_url,
            "JOB_ID": job.job_id,
            "TASK_ID": job.task_id,
            "ROLE": job.role,
            "GOAL": job.goal,
            "PASLOE_URL": self._pasloe_url,
            "TRENNI_API_URL": self._trenni_url,
            "POD_ID": pod_id or job.pod_id or "",
            "AGENT_IMAGE": self._agent_image,
        }
        for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "GIT_TOKEN"):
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

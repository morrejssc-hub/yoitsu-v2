"""Job lifecycle management: pod create + coordinator boot + watcher.

Backend: pluggable ContainerRuntime (injected at construction). Owns
pod-scoped credentials and the mapping pod_id → coordinator container,
so the Orchestrator only sees the high-level launch_job / destroy_job
interface.
"""

from __future__ import annotations

import os
import json
import secrets
import threading
import time
from typing import Callable

from loguru import logger

from trenni.runtime import ContainerRuntime
from trenni.state import JobState


class Supervisor:
    def __init__(
        self,
        *,
        pasloe_url: str,
        trenni_url: str,
        runtime: ContainerRuntime,
        coordinator_image: str,
        agent_image: str,
        default_llm_model: str = "qwen-plus",
        default_llm_base: str = "",
    ) -> None:
        self._pasloe_url = pasloe_url
        self._trenni_url = trenni_url
        self._runtime = runtime
        self._coordinator_image = coordinator_image
        self._agent_image = agent_image
        self._default_llm_model = default_llm_model
        self._default_llm_base = default_llm_base
        self._pasloe_push_keys: dict[str, str] = {}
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
        self._runtime.stop_pod(pod_id, timeout=10)
        self._runtime.remove_pod(pod_id, force=True)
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
        container_name = self._runtime.run_container(
            pod_id=pod_id,
            name=name,
            image=image,
            env=env,
            volumes=volumes,
            command=command,
            ports=ports,
        )
        logger.info(f"Started container {name!r} in pod {pod_id}")
        return container_name

    def get_container_status(self, pod_id: str, container_id: str) -> dict:
        """Return {state, exit_code?} for a container."""
        state = self._runtime.inspect_container(container_id)
        if state.status == "running":
            return {"state": "running"}
        return {"state": state.status, "exit_code": state.exit_code}

    def stop_container(self, pod_id: str, container_id: str) -> bool:
        """Stop and remove a container. Returns True iff rm succeeded.

        A False return means the container did not exist or removal failed —
        callers relying on this for audit emission must not treat it as
        a successful stop.
        """
        self._runtime.stop_container(container_id)
        return self._runtime.remove_container(container_id, force=True)

    # ------------------------------------------------------------------
    # Authn: container_api dependency calls this on inbound requests.
    # ------------------------------------------------------------------

    def resolve_pod_by_token(self, token: str) -> str | None:
        """Reverse-lookup the pod_id for a bearer token. None on miss."""
        return self._token_to_pod.get(token)

    def configure_pasloe_push_keys(self, keys: dict[str, str]) -> None:
        """Install per-source Pasloe push keys for child containers."""
        self._pasloe_push_keys = dict(keys)

    # ------------------------------------------------------------------
    # Internal helpers.
    # ------------------------------------------------------------------

    def _create_pod(self, pod_id: str) -> str:
        """Create a named pod (per-pod netns). Returns the pod token.

        Pods get isolated network namespaces so concurrent jobs do not contend
        for host ports (e.g. Factorio/RCON). Containers within the same pod
        still share the netns, so intra-pod RCON over localhost continues to
        work.
        """
        self._runtime.create_pod(pod_id)
        for vol in self._pod_volumes(pod_id):
            self._runtime.create_volume(vol)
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
        env = self._coordinator_env(job, pod_id=pod_id)
        mounts = self._coordinator_mounts(pod_id)

        container_name = self._runtime.run_container(
            pod_id=pod_id,
            name="coordinator",
            image=self._coordinator_image,
            env=env,
            volumes=mounts,
        )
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
                state = self._runtime.inspect_container(coordinator_container)
                if state.status == "exited":
                    exit_code = state.exit_code if state.exit_code is not None else 0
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
        resolved_pod_id = pod_id or job.pod_id or ""
        # POD_TOKEN is the auth credential the Coordinator presents back
        # to Trenni's container API. POD_ID is kept only for log/diagnostic
        # readability — it's not a secret and not accepted as auth.
        # POD_*_VOL and POD_TRENNI_URL are injected for fail-fast validation
        # in the Coordinator.
        token = self._pod_to_token.get(resolved_pod_id, "")
        env = {
            "BUNDLE_REPO": job.bundle_url,
            "BUNDLE_REF": job.bundle_ref,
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
            "RUNNER_LLM_MODEL": self._default_llm_model,
        }
        if job.task_env_ref:
            env["TASK_ENV_REF"] = json.dumps(job.task_env_ref, sort_keys=True)
        if self._default_llm_base:
            env["OPENAI_BASE_URL"] = self._default_llm_base
        coordinator_push_key = self._pasloe_push_keys.get("coordinator")
        runner_push_key = self._pasloe_push_keys.get("runner")
        if coordinator_push_key and coordinator_push_key == runner_push_key:
            env["PASLOE_PUSH_KEY"] = coordinator_push_key
            env["PASLOE_SOURCE_ID"] = "yoitsu-internal"
        elif coordinator_push_key:
            env["PASLOE_PUSH_KEY_COORDINATOR"] = coordinator_push_key
        if runner_push_key and runner_push_key != coordinator_push_key:
            env["PASLOE_PUSH_KEY_RUNNER"] = runner_push_key

        for key in (
            "OPENAI_API_KEY",
            "GIT_TOKEN",
            "S3_ENDPOINT",
            "S3_ACCESS_KEY",
            "S3_SECRET_KEY",
            "S3_BUCKET",
            "S3_REGION",
        ):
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

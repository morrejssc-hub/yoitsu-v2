"""Podman CLI backend for ContainerRuntime.

Implements ContainerRuntime by shelling out to the ``podman`` binary.  When a
``podman_socket`` is configured, all commands use ``podman --remote --url …``
to talk to a remote Podman service over a Unix socket.  When the socket is
empty, commands target the local Podman engine directly (preferred when Trenni
runs as a native host process).
"""

from __future__ import annotations

import subprocess

from loguru import logger

from trenni.runtime import ContainerState


class PodmanCliRuntime:
    """ContainerRuntime backed by ``podman`` CLI subprocess calls."""

    def __init__(self, *, podman_socket: str = "") -> None:
        self._socket = podman_socket

    # -- Internal helpers ----------------------------------------------------

    def _cmd(self, args: list[str]) -> list[str]:
        """Build the full command list, prepending remote flags if needed."""
        cmd = ["podman"]
        if self._socket:
            url = self._socket
            if "://" not in url:
                url = f"unix://{url}"
            cmd += ["--remote", "--url", url]
        cmd += args
        return cmd

    def _exec(
        self,
        args: list[str],
        *,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Run a podman command. Logs the invocation; raises on failure when
        *check* is True."""
        cmd = self._cmd(args)
        logger.debug(f"$ {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True)
        if check and result.returncode != 0:
            raise RuntimeError(
                f"podman {args[0]} failed (rc={result.returncode}): "
                f"{result.stderr.strip()}"
            )
        return result

    # -- Pod lifecycle -------------------------------------------------------

    def create_pod(self, pod_id: str, *, network: str | None = None) -> None:
        args = ["pod", "create", "--name", pod_id]
        if network is not None:
            args += ["--network", network]
        self._exec(args)

    def create_volume(self, name: str) -> None:
        self._exec(["volume", "create", name], check=False)

    def stop_pod(self, pod_id: str, *, timeout: int = 10) -> None:
        self._exec(
            ["pod", "stop", pod_id, "--time", str(timeout)], check=False
        )

    def remove_pod(self, pod_id: str, *, force: bool = True) -> None:
        args = ["pod", "rm", pod_id]
        if force:
            args.append("-f")
        self._exec(args, check=False)

    # -- Container lifecycle -------------------------------------------------

    def run_container(
        self,
        *,
        pod_id: str,
        name: str,
        image: str,
        env: dict[str, str],
        volumes: list[str],
        command: list[str] | None = None,
        ports: list[str] | None = None,
        detach: bool = True,
    ) -> str:
        container_name = f"{pod_id}-{name}"
        args = ["run"]
        if detach:
            args.append("--detach")
        args += ["--pod", pod_id, "--name", container_name]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        for v in volumes:
            args += ["-v", v]
        for p in ports or []:
            args += ["-p", p]
        args.append(image)
        if command:
            args += command
        self._exec(args)
        return container_name

    def inspect_container(self, container_id: str) -> ContainerState:
        result = self._exec(
            [
                "inspect",
                "--format",
                "{{.State.Status}} {{.State.ExitCode}}",
                container_id,
            ],
            check=False,
        )
        if result.returncode != 0:
            return ContainerState(status="unknown")
        parts = result.stdout.strip().split()
        status = parts[0] if parts else "unknown"
        exit_code = int(parts[1]) if len(parts) > 1 else None
        if status == "running":
            return ContainerState(status="running")
        return ContainerState(status="exited", exit_code=exit_code)

    def stop_container(self, container_id: str) -> None:
        self._exec(["stop", container_id], check=False)

    def remove_container(
        self, container_id: str, *, force: bool = False
    ) -> bool:
        args = ["rm", container_id]
        if force:
            args.append("-f")
        result = self._exec(args, check=False)
        return result.returncode == 0

"""Unix socket server: waits for the Agent container to send its completion signal."""

from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import dataclass

from loguru import logger


@dataclass
class AgentResult:
    success: bool
    job_id: str = ""
    git_ref: str = ""
    summary: str = ""
    error: str = ""


def bind_socket(socket_path: str) -> socket.socket:
    """Create and bind unix socket server. Call BEFORE starting Agent container.

    This ensures the socket is ready when the Agent attempts to connect,
    avoiding the race condition where Agent exits before bind completes.
    """
    # Remove stale socket if present
    try:
        os.unlink(socket_path)
    except FileNotFoundError:
        pass

    os.makedirs(os.path.dirname(socket_path), exist_ok=True)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    server.listen(1)
    logger.info(f"Socket bound at {socket_path}")
    return server


def accept_agent_result(
    server: socket.socket,
    socket_path: str,
    *,
    timeout_seconds: float,
    read_timeout: float = 60,
) -> AgentResult:
    """Wait for Agent to connect on pre-bound socket. Call AFTER starting Agent.

    The server socket must be already bound via bind_socket().

    Args:
        server: Pre-bound server socket.
        socket_path: Path to the socket file.
        timeout_seconds: Timeout for accepting a connection. Must be > 0.
        read_timeout: Maximum total time for reading data (default 60s). Must be > 0.
    """
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be > 0")
    if read_timeout <= 0:
        raise ValueError("read_timeout must be > 0")

    server.settimeout(timeout_seconds)
    logger.info(f"Waiting for Agent on {socket_path} (timeout={timeout_seconds}s)")

    try:
        conn, _ = server.accept()
    except socket.timeout:
        logger.error(f"Timed out waiting for Agent connection after {timeout_seconds}s")
        return AgentResult(success=False, error=f"Agent connection timed out after {timeout_seconds}s")
    finally:
        server.close()
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass

    # Connection established, now read with deadline-based timeout
    data = b""
    deadline = time.monotonic() + read_timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout("read timeout exceeded")
            conn.settimeout(max(0.1, remaining))
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
    except socket.timeout:
        logger.error(f"Timed out reading Agent data after {read_timeout}s")
        return AgentResult(success=False, error=f"Agent read timed out after {read_timeout}s")
    except Exception as exc:
        logger.error(f"Error reading Agent data: {exc}")
        return AgentResult(success=False, error=str(exc))
    finally:
        conn.close()

    try:
        payload = json.loads(data.decode().strip())
        result = AgentResult(**{k: v for k, v in payload.items() if k in AgentResult.__dataclass_fields__})
        logger.info(f"Agent result: success={result.success} git_ref={result.git_ref!r}")
        return result
    except Exception as exc:
        logger.error(f"Error parsing Agent result: {exc}")
        return AgentResult(success=False, error=str(exc))


# Backward-compatible wrapper for existing callers
def wait_for_agent(socket_path: str, *, timeout_seconds: float) -> AgentResult:
    """Legacy wrapper: bind + accept in one call. Prefer bind_socket + accept_agent_result."""
    server = bind_socket(socket_path)
    return accept_agent_result(server, socket_path, timeout_seconds=timeout_seconds)

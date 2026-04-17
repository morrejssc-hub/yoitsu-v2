"""Unix socket server: waits for the Agent container to send its completion signal."""

from __future__ import annotations

import json
import os
import socket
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
    timeout_seconds: int,
) -> AgentResult:
    """Wait for Agent to connect on pre-bound socket. Call AFTER starting Agent.

    The server socket must be already bound via bind_socket().
    """
    server.settimeout(timeout_seconds)
    logger.info(f"Waiting for Agent on {socket_path} (timeout={timeout_seconds}s)")

    try:
        conn, _ = server.accept()
        data = b""
        conn.settimeout(30.0)
        try:
            while chunk := conn.recv(4096):
                data += chunk
        finally:
            conn.close()
        payload = json.loads(data.decode().strip())
        result = AgentResult(**{k: v for k, v in payload.items() if k in AgentResult.__dataclass_fields__})
        logger.info(f"Agent result: success={result.success} git_ref={result.git_ref!r}")
        return result
    except socket.timeout:
        logger.error(f"Timed out waiting for Agent signal after {timeout_seconds}s")
        return AgentResult(success=False, error=f"Agent timed out after {timeout_seconds}s")
    except Exception as exc:
        logger.error(f"Error receiving Agent signal: {exc}")
        return AgentResult(success=False, error=str(exc))
    finally:
        server.close()
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass


# Backward-compatible wrapper for existing callers
def wait_for_agent(socket_path: str, *, timeout_seconds: int) -> AgentResult:
    """Legacy wrapper: bind + accept in one call. Prefer bind_socket + accept_agent_result."""
    server = bind_socket(socket_path)
    return accept_agent_result(server, socket_path, timeout_seconds=timeout_seconds)

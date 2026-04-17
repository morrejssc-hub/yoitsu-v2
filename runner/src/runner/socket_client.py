"""Unix socket client for notifying the Coordinator of Agent completion.

The Coordinator starts a unix socket server before launching the Agent container.
When the Agent finishes (success or failure), it connects and sends a JSON line.
"""

from __future__ import annotations

import json
import socket

from loguru import logger


def notify_coordinator(
    socket_path: str,
    *,
    job_id: str,
    success: bool,
    git_ref: str = "",
    summary: str = "",
    error: str = "",
) -> None:
    """Send completion signal to Coordinator via unix socket. Best-effort."""
    if not socket_path:
        return
    msg = json.dumps({
        "job_id": job_id,
        "success": success,
        "git_ref": git_ref,
        "summary": summary,
        "error": error,
    })
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(10.0)
            s.connect(socket_path)
            s.sendall(msg.encode() + b"\n")
        logger.debug(f"[{job_id}] Notified Coordinator via {socket_path}")
    except Exception as exc:
        logger.warning(f"[{job_id}] Failed to notify Coordinator at {socket_path}: {exc}")

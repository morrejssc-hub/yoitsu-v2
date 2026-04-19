"""Tests for socket_server module."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from coordinator.socket_server import accept_agent_result, bind_socket


def test_accept_agent_result_slow_trickle_triggers_read_timeout(tmp_path: Path) -> None:
    """Test that slow trickle of data triggers overall read timeout.

    If agent sends data slowly (e.g., 1 byte every few seconds), each recv
    might succeed, but the total read time should still be bounded.
    """
    socket_path = str(tmp_path / "test.sock")
    server = bind_socket(socket_path)

    # Start a client that connects and trickles data very slowly
    def slow_trickle_client() -> None:
        # Wait for server to be ready
        time.sleep(0.1)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(socket_path)

        payload = {"success": True, "job_id": "test-job", "git_ref": "abc123", "summary": "done"}

        try:
            # Send the payload one byte at a time with delays
            data = json.dumps(payload).encode()
            for byte in data:
                try:
                    client.send(bytes([byte]))
                except (BrokenPipeError, ConnectionResetError):
                    break  # Server closed connection due to timeout
                time.sleep(0.15)  # Each byte takes 0.15s, much longer than read_timeout
        finally:
            try:
                client.close()
            except Exception:
                pass

    client_thread = threading.Thread(target=slow_trickle_client)
    client_thread.start()

    try:
        # With read_timeout=0.3, the slow trickle (0.15s per byte for ~50+ bytes)
        # should cause a read timeout before completion
        result = accept_agent_result(
            server,
            socket_path,
            timeout_seconds=5,
            read_timeout=0.3,
        )

        # The result should indicate failure due to read timeout
        assert result.success is False
        assert "read" in result.error.lower() and "timed out" in result.error.lower()
    finally:
        client_thread.join(timeout=2)


def test_accept_agent_result_fast_data_within_read_timeout(tmp_path: Path) -> None:
    """Test that fast data transfer within read timeout succeeds."""
    socket_path = str(tmp_path / "test.sock")
    server = bind_socket(socket_path)

    def fast_client() -> None:
        time.sleep(0.1)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(socket_path)

        payload = {"success": True, "job_id": "test-job", "git_ref": "abc123", "summary": "done"}
        try:
            client.send(json.dumps(payload).encode())
        finally:
            client.close()

    client_thread = threading.Thread(target=fast_client)
    client_thread.start()

    try:
        result = accept_agent_result(
            server,
            socket_path,
            timeout_seconds=5,
            read_timeout=10,
        )

        assert result.success is True
        assert result.job_id == "test-job"
        assert result.git_ref == "abc123"
    finally:
        client_thread.join(timeout=2)


def test_accept_agent_result_read_timeout_enforced_not_per_recv(tmp_path: Path) -> None:
    """Test that read timeout is total, not per recv call.

    This verifies the fix: agent cannot extend timeout indefinitely by
    sending small chunks periodically.
    """
    socket_path = str(tmp_path / "test.sock")
    server = bind_socket(socket_path)

    def trickling_client() -> None:
        time.sleep(0.1)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(socket_path)

        payload = {"success": True, "job_id": "test-job", "git_ref": "abc123", "summary": "done"}
        data = json.dumps(payload).encode()

        try:
            # Send first half quickly
            for i in range(len(data) // 2):
                try:
                    client.send(data[i : i + 1])
                except (BrokenPipeError, ConnectionResetError):
                    break  # Server closed connection due to timeout

            # Then slow down significantly for the rest
            for i in range(len(data) // 2, len(data)):
                try:
                    client.send(data[i : i + 1])
                except (BrokenPipeError, ConnectionResetError):
                    break  # Server closed connection due to timeout
                time.sleep(0.2)  # Much longer than total read_timeout
        finally:
            try:
                client.close()
            except Exception:
                pass

    client_thread = threading.Thread(target=trickling_client)
    client_thread.start()

    try:
        start_time = time.monotonic()
        result = accept_agent_result(
            server,
            socket_path,
            timeout_seconds=5,
            read_timeout=0.3,
        )
        elapsed = time.monotonic() - start_time

        # Should timeout quickly (within ~0.5s), not wait for all data
        assert elapsed < 2.0, f"Should have timed out quickly, but took {elapsed:.2f}s"
        assert result.success is False
        assert "read" in result.error.lower() and "timed out" in result.error.lower()
    finally:
        client_thread.join(timeout=2)


def test_accept_agent_result_connection_timeout(tmp_path: Path) -> None:
    """Test that connection timeout is reported correctly."""
    socket_path = str(tmp_path / "test.sock")
    server = bind_socket(socket_path)

    # No client connects, so accept should timeout
    result = accept_agent_result(
        server,
        socket_path,
        timeout_seconds=0.1,
        read_timeout=10,
    )

    assert result.success is False
    assert "connection" in result.error.lower() and "timed out" in result.error.lower()


def test_accept_agent_result_rejects_non_positive_timeouts(tmp_path: Path) -> None:
    socket_path = str(tmp_path / "test.sock")
    server = bind_socket(socket_path)

    with pytest.raises(ValueError, match="timeout_seconds must be > 0"):
        accept_agent_result(server, socket_path, timeout_seconds=0, read_timeout=10)

    server = bind_socket(socket_path)
    with pytest.raises(ValueError, match="read_timeout must be > 0"):
        accept_agent_result(server, socket_path, timeout_seconds=1, read_timeout=0)

from __future__ import annotations

import pytest

from runner.emit import TraceEmitter
from runner.tools import ToolDispatcher, ToolResult
from yoitsu_contracts.config import PasloeConfig


class _Emitter:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def emit_event(self, event_type: str, job_id: str, data: dict) -> None:
        self.events.append((event_type, job_id, data))


def test_execute_returns_argument_error_for_non_object_args() -> None:
    dispatcher = ToolDispatcher({"bash": _never_called_tool}, emitter=_Emitter())

    result = dispatcher.execute(
        "bash",
        "call-1",
        [],
        workspace="/tmp",
        job_id="job-1",
    )

    assert result.success is False
    assert result.kind == "argument_error"
    assert "arguments must be a JSON object" in result.output


def test_execute_returns_argument_error_without_calling_tool_for_missing_required_field() -> None:
    called = False

    def fake_tool(command: str) -> str:
        nonlocal called
        called = True
        return command

    fake_tool.__tool_schema__ = {
        "type": "function",
        "function": {
            "name": "fake_tool",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                },
                "required": ["command"],
            },
        },
    }

    dispatcher = ToolDispatcher({"fake_tool": fake_tool}, emitter=_Emitter())
    result = dispatcher.execute(
        "fake_tool",
        "call-1",
        {},
        workspace="/tmp",
        job_id="job-1",
    )

    assert called is False
    assert result.success is False
    assert result.kind == "argument_error"
    assert result.output == "[argument_error] missing required field: command"


def test_execute_returns_unknown_tool_kind() -> None:
    dispatcher = ToolDispatcher({}, emitter=_Emitter())

    result = dispatcher.execute(
        "missing",
        "call-1",
        {},
        workspace="/tmp",
        job_id="job-1",
    )

    assert result.success is False
    assert result.kind == "unknown_tool"
    assert result.output == "[unknown_tool] Unknown tool: 'missing'"


def test_execute_reclassifies_failed_toolresult_without_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_tool() -> ToolResult:
        return ToolResult(success=False, output="tool failed")

    fake_tool.__tool_schema__ = {
        "type": "function",
        "function": {
            "name": "fake_tool",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    }

    emitted: list[tuple[str, dict]] = []
    emitter = TraceEmitter(PasloeConfig(url="", source_id="test"))
    monkeypatch.setattr(
        emitter._client,
        "append_event",
        lambda event_type, data: emitted.append((event_type, data)),
    )
    dispatcher = ToolDispatcher({"fake_tool": fake_tool}, emitter=emitter)

    result = dispatcher.execute(
        "fake_tool",
        "call-1",
        {},
        workspace="/tmp",
        job_id="job-1",
    )

    assert result.success is False
    assert result.kind == "runtime_error"
    assert result.output == "tool failed"
    assert emitted[-1][0] == "agent.tool.result"
    assert emitted[-1][1]["kind"] == "runtime_error"


def test_execute_redacts_secret_tool_output(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_tool() -> str:
        return (
            "OPENAI_API_KEY=sk-test-secret-value-1234567890\n"
            "GIT_TOKEN=ghp_testsecretvalue1234567890\n"
            "visible=value\n"
        )

    fake_tool.__tool_schema__ = {
        "type": "function",
        "function": {
            "name": "fake_tool",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    }

    emitted: list[tuple[str, dict]] = []
    emitter = TraceEmitter(PasloeConfig(url="", source_id="test"))
    monkeypatch.setattr(
        emitter._client,
        "append_event",
        lambda event_type, data: emitted.append((event_type, data)),
    )
    dispatcher = ToolDispatcher({"fake_tool": fake_tool}, emitter=emitter)

    result = dispatcher.execute(
        "fake_tool",
        "call-1",
        {},
        workspace="/tmp",
        job_id="job-1",
    )

    assert "sk-test-secret" not in result.output
    assert "ghp_testsecret" not in result.output
    assert "OPENAI_API_KEY=[redacted]" in result.output
    assert "GIT_TOKEN=[redacted]" in result.output
    assert "visible=value" in result.output
    assert emitted[-1][1]["output_preview"] == result.output[:512]


def test_execute_serializes_non_string_toolresult_output() -> None:
    def fake_tool() -> ToolResult:
        return ToolResult(success=True, output=["one", "two"])  # type: ignore[arg-type]

    fake_tool.__tool_schema__ = {
        "type": "function",
        "function": {
            "name": "fake_tool",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    }

    dispatcher = ToolDispatcher({"fake_tool": fake_tool}, emitter=_Emitter())
    result = dispatcher.execute(
        "fake_tool",
        "call-1",
        {},
        workspace="/tmp",
        job_id="job-1",
    )

    assert result.success is True
    assert result.output == '["one", "two"]'


def _never_called_tool(**kwargs: object) -> str:
    raise AssertionError(f"tool should not be called: {kwargs}")


_never_called_tool.__tool_schema__ = {
    "type": "function",
    "function": {
        "name": "bash",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
            },
            "required": ["command"],
        },
    },
}

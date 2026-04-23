"""Tests for ToolDetail kind extraction."""

from __future__ import annotations

import sys

sys.modules["pasloe.database"] = type(sys)("pasloe.database")
sys.modules["pasloe.database"].get_session = lambda: None

from pasloe.domains.tools import ToolDetail


def test_tool_result_extracts_kind() -> None:
    detail = ToolDetail.from_event(
        event_id="e1",
        event_type="agent.tool.result",
        data={
            "job_id": "j1",
            "tool_name": "bash",
            "tool_call_id": "call-1",
            "success": False,
            "duration_ms": 12,
            "kind": "timeout",
        },
    )

    assert detail.kind == "timeout"
    assert detail.to_payload()["kind"] == "timeout"


def test_tool_called_has_no_kind() -> None:
    detail = ToolDetail.from_event(
        event_id="e2",
        event_type="agent.tool.called",
        data={
            "job_id": "j1",
            "tool_name": "bash",
            "tool_call_id": "call-1",
        },
    )

    assert detail.kind is None
    assert "kind" not in detail.to_payload()

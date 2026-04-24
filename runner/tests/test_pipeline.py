from __future__ import annotations

from dataclasses import dataclass

from runner.llm import IterationLimitReached
from runner.pipeline import _run_agent_loop


@dataclass
class _FakeResponse:
    raw_message: dict
    tool_calls: list
    finish_reason: str
    text: str | None = None


class _FakeLLM:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[list[dict]] = []

    def call(self, messages: list[dict], tools: list[dict]) -> _FakeResponse:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("No fake responses left")
        return self._responses.pop(0)


class _FakeTools:
    def schemas(self) -> list[dict]:
        return []


class _FakeEmitter:
    pass


class _ExplodingLLM:
    def call(self, messages: list[dict], tools: list[dict]) -> _FakeResponse:
        raise AssertionError("noop role must not call LLM")


def test_run_agent_loop_noop_role_skips_llm() -> None:
    result = _run_agent_loop(
        job_id="job-1",
        system_prompt="__YOITSU_NOOP__",
        task_content="task",
        workspace="/tmp",
        llm=_ExplodingLLM(),
        tools=_FakeTools(),
        emitter=_FakeEmitter(),
    )

    assert result["status"] == "complete"
    assert result["summary"] == "No-op role completed."


def test_run_agent_loop_retries_when_finish_reason_tool_calls_but_none_parseable() -> None:
    llm = _FakeLLM(
        [
            _FakeResponse(
                raw_message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "bash", "arguments": "{bad json"},
                        }
                    ],
                },
                tool_calls=[],
                finish_reason="tool_calls",
            ),
            _FakeResponse(
                raw_message={"role": "assistant", "content": "All done."},
                tool_calls=[],
                finish_reason="stop",
                text="All done.",
            ),
        ]
    )

    result = _run_agent_loop(
        job_id="job-1",
        system_prompt="system",
        task_content="task",
        workspace="/tmp",
        llm=llm,
        tools=_FakeTools(),
        emitter=_FakeEmitter(),
    )

    assert result["status"] == "complete"
    assert result["summary"] == "All done."
    assert len(llm.calls) == 2
    assert llm.calls[1][-1] == {
        "role": "user",
        "content": "Your last response declared tool_calls but none were parseable — please retry using the proper tool calling API.",
    }


def test_run_agent_loop_surfaces_abnormal_finish_reason() -> None:
    llm = _FakeLLM(
        [
            _FakeResponse(
                raw_message={"role": "assistant", "content": None},
                tool_calls=[],
                finish_reason="length",
                text=None,
            )
        ]
    )

    result = _run_agent_loop(
        job_id="job-1",
        system_prompt="system",
        task_content="task",
        workspace="/tmp",
        llm=llm,
        tools=_FakeTools(),
        emitter=_FakeEmitter(),
    )

    assert result["status"] == "length"
    assert result["summary"] == "Terminated: length"


class _AlwaysLimitLLM:
    def call(self, messages: list[dict], tools: list[dict]) -> _FakeResponse:
        raise IterationLimitReached("budget exhausted")


def test_run_agent_loop_returns_partial_on_iteration_limit() -> None:
    result = _run_agent_loop(
        job_id="job-1",
        system_prompt="system",
        task_content="task",
        workspace="/tmp",
        llm=_AlwaysLimitLLM(),
        tools=_FakeTools(),
        emitter=_FakeEmitter(),
    )

    assert result["status"] == "partial"
    assert result["summary"] == "Iteration limit reached."

"""LLM client — OpenAI-compatible interface only.

Wraps the OpenAI SDK with:
  - Trace emission (llm.request, llm.response)
  - Iteration budget enforcement
  - Simple exponential backoff retry
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import openai
from loguru import logger

from yoitsu_contracts.config import LLMConfig


class IterationLimitReached(Exception):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResponse:
    text: str | None
    tool_calls: list[ToolCall]
    finish_reason: str
    input_tokens: int
    output_tokens: int
    raw_message: dict  # assistant message dict — append directly to history


class LLMClient:
    """Synchronous LLM client backed by the OpenAI SDK."""

    def __init__(self, config: LLMConfig, emitter: object, job_id: str = "") -> None:
        api_key = os.environ.get(config.api_key_env, "")
        self._client = openai.OpenAI(
            api_key=api_key or "placeholder",
            base_url=config.api_base or None,
            timeout=config.timeout_seconds,
        )
        self._config = config
        self._emitter = emitter
        self._job_id = job_id
        self.total_iterations = 0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self._prev_messages_count = 0  # tracks delta for incremental request logging

    def call(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        """Make one LLM call. Emits traces. Raises IterationLimitReached if over budget."""
        if self.total_iterations >= self._config.max_iterations:
            raise IterationLimitReached(
                f"Reached max_iterations={self._config.max_iterations}"
            )

        # Normalize tool schemas to the exact OpenAI format
        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "parameters": t["function"].get("parameters", {}),
                },
            }
            for t in tools
        ] if tools else []

        self.total_iterations += 1

        from runner.emit import TraceEmitter
        emitter = self._emitter if isinstance(self._emitter, TraceEmitter) else None

        # Emit llm.request trace — incremental: only new messages since last call,
        # tool results and pure-tool-call assistant turns stripped (too large, low signal)
        new_msgs = _extract_text_messages(messages[self._prev_messages_count:])
        self._prev_messages_count = len(messages)
        if emitter:
            data: dict = {
                "model": self._config.model,
                "messages_count": len(messages),
                "tools_count": len(oai_tools),
                "iteration": self.total_iterations,
            }
            if new_msgs:
                data["new_messages"] = new_msgs
            emitter.emit_event("agent.llm.request", job_id=self._job_id, data=data)

        # Call with retry
        start_ns = time.monotonic_ns()
        response = self._call_with_retry(messages, oai_tools)
        duration_ms = (time.monotonic_ns() - start_ns) // 1_000_000

        msg = response.choices[0].message
        usage = response.usage
        finish_reason = response.choices[0].finish_reason or "stop"

        input_tokens = usage.prompt_tokens if usage else 0
        output_tokens = usage.completion_tokens if usage else 0
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens

        # Parse tool calls
        tool_calls: list[ToolCall] = []
        if msg.tool_calls:
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    args = {}
                tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        # Build the raw assistant message dict for appending to history
        raw_message: dict = {"role": "assistant"}
        if msg.content:
            raw_message["content"] = msg.content
        else:
            raw_message["content"] = None
        if msg.tool_calls:
            raw_message["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg.tool_calls
            ]

        # Emit llm.response trace — text content only, tool_calls excluded
        if emitter:
            resp_data: dict = {
                "model": self._config.model,
                "finish_reason": finish_reason,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "duration_ms": duration_ms,
            }
            if isinstance(msg.content, str) and msg.content:
                resp_data["response_text"] = msg.content
            emitter.emit_event("agent.llm.response", job_id=self._job_id, data=resp_data)

        text = msg.content if isinstance(msg.content, str) else None
        logger.debug(
            f"LLM iter={self.total_iterations} finish={finish_reason} "
            f"tools={len(tool_calls)} tokens={input_tokens}+{output_tokens}"
        )

        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            raw_message=raw_message,
        )

    def _call_with_retry(self, messages: list[dict], tools: list[dict]) -> object:
        kwargs: dict = {
            "model": self._config.model,
            "messages": messages,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
        }
        if tools:
            kwargs["tools"] = tools

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                return self._client.chat.completions.create(**kwargs)
            except (openai.RateLimitError, openai.APIConnectionError) as exc:
                last_exc = exc
                wait = 2 ** attempt
                logger.warning(f"LLM error (attempt {attempt + 1}/3), retrying in {wait}s: {exc}")
                time.sleep(wait)
            except openai.APIStatusError as exc:
                if exc.status_code and exc.status_code >= 500:
                    last_exc = exc
                    wait = 2 ** attempt
                    logger.warning(f"LLM 5xx (attempt {attempt + 1}/3), retrying in {wait}s: {exc}")
                    time.sleep(wait)
                else:
                    raise
        raise last_exc  # type: ignore[misc]


def _extract_text_messages(msgs: list[dict]) -> list[dict]:
    """Return only human-readable messages from a delta slice.

    Drops role=tool (tool results, often large) and role=assistant messages
    that have no text content (pure tool_call turns). Keeps system/user as-is,
    and assistant messages that carry text (thinking/planning narration).
    """
    result = []
    for m in msgs:
        role = m.get("role", "")
        if role == "tool":
            continue
        if role == "assistant":
            content = m.get("content")
            if content and isinstance(content, str):
                result.append({"role": "assistant", "content": content})
            # pure tool-call turns (content=None) are skipped
        else:
            result.append(m)
    return result

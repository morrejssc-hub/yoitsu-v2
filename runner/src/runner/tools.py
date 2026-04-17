"""Tool framework and built-in tools.

The @tool decorator lives in yoitsu_contracts.bundle so bundles can use it
without importing runner. This module provides the ToolDispatcher and
built-in tool implementations.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from loguru import logger

from yoitsu_contracts.bundle import _INJECTED_PARAMS


@dataclass
class ToolResult:
    success: bool
    output: str


# ---------------------------------------------------------------------------
# Built-in: bash
# ---------------------------------------------------------------------------

def _bash(command: str, workspace: str) -> ToolResult:
    """Execute a shell command in the workspace directory.

    Use this to run any shell commands, inspect files, write files,
    or interact with the environment.
    """
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            cwd=workspace,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(success=False, output="Command timed out (60s limit)")
    except Exception as exc:
        return ToolResult(success=False, output=f"Failed to run command: {exc}")

    output = (result.stdout + result.stderr)[:8192]
    return ToolResult(success=result.returncode == 0, output=output or "(no output)")


_bash.__is_tool__ = True  # type: ignore[attr-defined]
_bash.__tool_schema__ = {  # type: ignore[attr-defined]
    "type": "function",
    "function": {
        "name": "bash",
        "description": "Execute a shell command in the workspace directory. Use this to run any shell commands, inspect files, write files, or interact with the environment.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to execute"},
            },
            "required": ["command"],
        },
    },
}


# ---------------------------------------------------------------------------
# Built-in: spawn
# ---------------------------------------------------------------------------

def _spawn(tasks: list, emitter: object, job_id: str) -> ToolResult:
    """Request spawning of child jobs to accomplish sub-tasks.

    In Phase 0, spawn requests are logged as traces but not executed.
    """
    try:
        tasks_json = json.dumps(tasks, indent=None)
    except Exception:
        tasks_json = str(tasks)

    from runner.emit import TraceEmitter
    if isinstance(emitter, TraceEmitter):
        emitter.emit_trace("job.spawn_request", job_id=job_id, data={"tasks_json": tasks_json})

    count = len(tasks) if isinstance(tasks, list) else 1
    return ToolResult(
        success=True,
        output=f"Spawn request logged for {count} task(s). (Phase 0: not consumed by scheduler)",
    )


_spawn.__is_tool__ = True  # type: ignore[attr-defined]
_spawn.__tool_schema__ = {  # type: ignore[attr-defined]
    "type": "function",
    "function": {
        "name": "spawn",
        "description": "Request spawning of child jobs to accomplish sub-tasks in parallel.",
        "parameters": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "description": "List of tasks to spawn",
                    "items": {
                        "type": "object",
                        "properties": {
                            "goal": {"type": "string"},
                            "role": {"type": "string"},
                        },
                        "required": ["goal", "role"],
                    },
                },
            },
            "required": ["tasks"],
        },
    },
}


# ---------------------------------------------------------------------------
# Built-in registry
# ---------------------------------------------------------------------------

BUILTIN_TOOLS: dict[str, Callable] = {
    "bash": _bash,
    "spawn": _spawn,
}


# ---------------------------------------------------------------------------
# Bundle tool loader
# ---------------------------------------------------------------------------

def _load_module(path: Path, module_name: str) -> object:
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def load_bundle_tools(bundle_path: Path, requested: list[str]) -> dict[str, Callable]:
    """Load @tool-decorated functions from bundle/tools/*.py."""
    tools_dir = bundle_path / "tools"
    found: dict[str, Callable] = {}
    requested_set = set(requested)

    if not tools_dir.is_dir():
        return found

    for py_file in sorted(tools_dir.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        try:
            module = _load_module(py_file, f"_bundle_tool_{py_file.stem}")
        except Exception as exc:
            logger.warning(f"Failed to load bundle tool module {py_file}: {exc}")
            continue

        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if callable(attr) and getattr(attr, "__is_tool__", False):
                name = getattr(attr, "__name__", attr_name)
                if name in requested_set:
                    found[name] = attr
                    logger.debug(f"Loaded bundle tool: {name} from {py_file}")

    return found


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

class ToolDispatcher:
    """Routes LLM tool calls to the right function."""

    def __init__(
        self,
        tools: dict[str, Callable],
        emitter: object,
    ) -> None:
        self._tools = tools
        self._emitter = emitter

    def schemas(self) -> list[dict]:
        """Return OpenAI-formatted tool schemas."""
        return [fn.__tool_schema__ for fn in self._tools.values()]

    def execute(
        self,
        name: str,
        call_id: str,
        args: dict,
        workspace: str,
        job_id: str,
    ) -> ToolResult:
        """Dispatch a tool call. Emits tool.called and tool.result traces."""
        from runner.emit import TraceEmitter

        emitter = self._emitter if isinstance(self._emitter, TraceEmitter) else None

        if emitter:
            emitter.emit_trace("tool.called", job_id=job_id, data={
                "tool_name": name,
                "call_id": call_id,
                "arguments_preview": str(args)[:256],
            })

        func = self._tools.get(name)
        if func is None:
            result = ToolResult(success=False, output=f"Unknown tool: {name!r}")
        else:
            start_ns = time.monotonic_ns()
            try:
                sig = inspect.signature(func)
                kwargs = dict(args)
                if "workspace" in sig.parameters:
                    kwargs["workspace"] = workspace
                if "emitter" in sig.parameters:
                    kwargs["emitter"] = self._emitter
                if "job_id" in sig.parameters:
                    kwargs["job_id"] = job_id
                raw = func(**kwargs)
                if isinstance(raw, ToolResult):
                    result = raw
                else:
                    result = ToolResult(success=True, output=str(raw))
            except Exception as exc:
                result = ToolResult(success=False, output=f"Tool error: {exc}")
            duration_ms = (time.monotonic_ns() - start_ns) // 1_000_000

        if emitter:
            emitter.emit_trace("tool.result", job_id=job_id, data={
                "tool_name": name,
                "call_id": call_id,
                "success": result.success,
                "duration_ms": duration_ms if func else 0,
                "output_preview": result.output[:512],
            })

        logger.debug(f"Tool {name!r}: success={result.success}")
        return result


def build_dispatcher(
    spec_tools: list[str],
    bundle_path: Path,
    emitter: object,
) -> ToolDispatcher:
    """Construct a ToolDispatcher from a role's tool list."""
    tools: dict[str, Callable] = {}

    for name in spec_tools:
        if name in BUILTIN_TOOLS:
            tools[name] = BUILTIN_TOOLS[name]

    # Bundle tools (anything not built-in)
    bundle_requested = [n for n in spec_tools if n not in BUILTIN_TOOLS]
    if bundle_requested:
        bundle_tools = load_bundle_tools(bundle_path, bundle_requested)
        tools.update(bundle_tools)
        missing = set(bundle_requested) - set(bundle_tools)
        if missing:
            logger.warning(f"Requested tools not found in bundle: {missing}")

    return ToolDispatcher(tools, emitter)

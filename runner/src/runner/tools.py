"""Tool framework and built-in tools.

The @tool decorator lives in yoitsu_contracts.bundle so bundles can use it
without importing runner. This module provides the ToolDispatcher and
built-in tool implementations.
"""

from __future__ import annotations

import importlib.util
import inspect
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

from loguru import logger

from yoitsu_contracts.bundle import _INJECTED_PARAMS


@dataclass
class ToolResult:
    success: bool
    output: str
    kind: Literal["ok", "argument_error", "runtime_error", "timeout", "unknown_tool"] = field(default="ok")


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
        return ToolResult(success=False, output="Command timed out (60s limit)", kind="timeout")
    except Exception as exc:
        return ToolResult(success=False, output=f"Failed to run command: {exc}", kind="runtime_error")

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
# Built-in: spawn_job — request sibling jobs under same task
# ---------------------------------------------------------------------------

def _spawn_job(
    jobs: list, emitter: object, job_id: str
) -> ToolResult:
    """Request spawning of sibling jobs under the same parent task.

    Emits agent.job.requested with a `jobs` list; each job inherits
    bundle/target from the parent. Optional `after` field for in-batch deps.
    """
    if not isinstance(jobs, list):
        return ToolResult(success=False, output="spawn_job(): jobs must be a list", kind="argument_error")

    from runner.emit import TraceEmitter
    if isinstance(emitter, TraceEmitter):
        emitter.emit_event("agent.job.requested", job_id=job_id, data={"jobs": jobs})

    return ToolResult(
        success=True,
        output=f"Spawn request submitted for {len(jobs)} sibling job(s).",
    )


_spawn_job.__is_tool__ = True  # type: ignore[attr-defined]
_spawn_job.__tool_schema__ = {  # type: ignore[attr-defined]
    "type": "function",
    "function": {
        "name": "spawn_job",
        "description": "Request spawning of sibling jobs under the same parent task. Each job inherits bundle/target from the parent.",
        "parameters": {
            "type": "object",
            "properties": {
                "jobs": {
                    "type": "array",
                    "description": "List of jobs to spawn",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string"},
                            "sub_goal": {"type": "string"},
                            "after": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Roles to wait for before launching",
                            },
                        },
                        "required": ["role"],
                    },
                },
            },
            "required": ["jobs"],
        },
    },
}


# ---------------------------------------------------------------------------
# Built-in: spawn_task — request a new independent task
# ---------------------------------------------------------------------------

def _spawn_task(
    tasks: list, emitter: object, job_id: str
) -> ToolResult:
    """Request spawning of new independent tasks.

    Emits agent.task.requested with a full `tasks` list including goal, role,
    bundle_url, and target_repo.
    """
    if not isinstance(tasks, list):
        return ToolResult(success=False, output="spawn_task(): tasks must be a list", kind="argument_error")

    from runner.emit import TraceEmitter
    if isinstance(emitter, TraceEmitter):
        emitter.emit_event("agent.task.requested", job_id=job_id, data={"tasks": tasks})

    return ToolResult(
        success=True,
        output=f"Spawn request submitted for {len(tasks)} new task(s).",
    )


_spawn_task.__is_tool__ = True  # type: ignore[attr-defined]
_spawn_task.__tool_schema__ = {  # type: ignore[attr-defined]
    "type": "function",
    "function": {
        "name": "spawn_task",
        "description": "Request spawning of new independent tasks with full spec (goal, role, bundle_url, target_repo).",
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
                            "bundle_url": {"type": "string"},
                            "target_repo": {"type": "string"},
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
    "spawn_job": _spawn_job,
    "spawn_task": _spawn_task,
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
# Argument validation
# ---------------------------------------------------------------------------

_TYPE_MAP: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "boolean": bool,
    "array": list,
    "object": dict,
    "integer": int,   # handled specially to exclude bool
    "number": (int, float),  # handled specially to exclude bool
}


def _validate_args(schema: dict, args: object) -> tuple[bool, str]:
    """Lightweight arg validation against a tool's JSON schema. No external deps."""
    if not isinstance(args, dict):
        return False, f"arguments must be a JSON object, got {type(args).__name__}"

    try:
        params = schema["function"]["parameters"]
    except (KeyError, TypeError):
        return True, ""

    required: list[str] = params.get("required", [])
    properties: dict = params.get("properties", {})

    for field_name in required:
        if field_name not in args:
            return False, f"missing required field: {field_name}"

    for field_name, value in args.items():
        prop = properties.get(field_name)
        if not prop:
            continue
        expected = prop.get("type")
        if not expected:
            continue
        if expected == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                return False, f"wrong type for {field_name}: expected integer"
        elif expected == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False, f"wrong type for {field_name}: expected number"
        elif expected in _TYPE_MAP:
            if not isinstance(value, _TYPE_MAP[expected]):
                return False, f"wrong type for {field_name}: expected {expected}"

    return True, ""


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
            emitter.emit_event("agent.tool.called", job_id=job_id, data={
                "tool_name": name,
                "call_id": call_id,
                "arguments_preview": str(args)[:256],
            })

        duration_ms = 0
        func = self._tools.get(name)
        if func is None:
            result = ToolResult(success=False, output=f"[unknown_tool] Unknown tool: {name!r}", kind="unknown_tool")
        else:
            valid, msg = _validate_args(getattr(func, "__tool_schema__", {}), args)
            if not valid:
                result = ToolResult(success=False, output=f"[argument_error] {msg}", kind="argument_error")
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
                        # Fallback: tools that return ToolResult(success=False) without setting
                        # kind still carry kind="ok" (the dataclass default). Reclassify so
                        # callers and traces always see a meaningful kind on failures.
                        if not result.success and result.kind == "ok":
                            result = ToolResult(success=False, output=result.output, kind="runtime_error")
                    else:
                        result = ToolResult(success=True, output=str(raw), kind="ok")
                except Exception as exc:
                    result = ToolResult(success=False, output=f"[runtime_error] Tool error: {exc}", kind="runtime_error")
                duration_ms = (time.monotonic_ns() - start_ns) // 1_000_000

        if emitter:
            emitter.emit_event("agent.tool.result", job_id=job_id, data={
                "tool_name": name,
                "call_id": call_id,
                "success": result.success,
                "kind": result.kind,
                "duration_ms": duration_ms,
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

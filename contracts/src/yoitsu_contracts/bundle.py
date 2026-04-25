"""Bundle decorators, JobSpec, and BundleYaml for yoitsu-v2.

These live in contracts/ (not runner/) so bundle code can import them
without depending on the runner package — critical for Phase 1 container
isolation where bundles run in a separate image.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, get_type_hints

from pydantic import BaseModel, Field as PydanticField, ValidationError, field_validator


# ---------------------------------------------------------------------------
# JobSpec
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# BundleYaml — parsed from bundle.yaml
# ---------------------------------------------------------------------------

class BundleEnvelope(BaseModel):
    allowed_images: list[str] = []
    cpu_limit: str = "2"
    memory_limit: str = "4Gi"

    model_config = {"extra": "ignore"}


class CapabilityDecl(BaseModel):
    """Declaration of a capability in bundle.yaml.

    ``roles`` is the list of role names for which this capability should be
    loaded. ``None`` means "all roles". Capability code that needs finer
    intra-capability gating (e.g. git clone-for-all but push-for-some) keeps
    its own role check.
    """
    name: str
    roles: list[str] | None = None

    model_config = {"extra": "ignore"}


class BundleEnvironment(BaseModel):
    envelope: BundleEnvelope = PydanticField(default_factory=BundleEnvelope)

    model_config = {"extra": "ignore"}


class BundleRoles(BaseModel):
    """Role declarations in bundle.yaml.

    names:      list of role identifiers defined by this bundle (e.g. ["worker", "reviewer"]).
    default_entry:  role name used when an external trigger creates a task without
                    specifying a role — serves as the entry point.
    default_exit:   role name whose job determines the task's terminal state.
    capabilities: role-scoped capability declarations. Values may be either
                  ["capability"] or [{"name": "capability"}].
    """
    names: list[str] = []
    default_entry: str
    default_exit: str
    capabilities: dict[str, list[CapabilityDecl]] = PydanticField(default_factory=dict)

    model_config = {"extra": "ignore"}

    @field_validator("capabilities", mode="before")
    @classmethod
    def _coerce_capabilities(cls, v: object) -> object:
        if isinstance(v, dict):
            out: dict[str, list[object]] = {}
            for role, items in v.items():
                if isinstance(items, list):
                    out[str(role)] = [
                        {"name": item} if isinstance(item, str) else item
                        for item in items
                    ]
                else:
                    out[str(role)] = items
            return out
        return v

    def capabilities_for_role(self, role: str) -> list[str]:
        """Return capability names applicable to *role*, in declaration order."""
        return [cap.name for cap in self.capabilities.get(role, [])]


class BundleScheduling(BaseModel):
    max_concurrent_jobs: int = 1

    model_config = {"extra": "ignore"}


class BundleObservation(BaseModel):
    analyzers: list[str] = []
    accumulate: int = 20
    cooldown_minutes: int = 30

    model_config = {"extra": "ignore"}


class BundleYaml(BaseModel):
    name: str
    description: str = ""
    environment: BundleEnvironment = PydanticField(default_factory=BundleEnvironment)
    scheduling: BundleScheduling = PydanticField(default_factory=BundleScheduling)
    observation: BundleObservation = PydanticField(default_factory=BundleObservation)
    roles: BundleRoles | None = None

    model_config = {"extra": "ignore"}

    def capabilities_for_role(self, role: str) -> list[str]:
        if self.roles is None:
            return []
        return self.roles.capabilities_for_role(role)


def load_bundle_yaml(bundle_path: Path) -> BundleYaml:
    """Load and validate bundle.yaml from a bundle directory.

    - If bundle.yaml does not exist, returns a minimal BundleYaml with roles=None.
    - If bundle.yaml exists but the ``roles`` section is missing / malformed,
      pydantic.ValidationError is caught and roles is set to None so the rest
      of the bundle can still load.
    - ValidationErrors on any field *other* than ``roles`` are re-raised.
    """
    import yaml  # pyyaml; deferred so bundles without yaml still work
    yaml_path = bundle_path / "bundle.yaml"
    if not yaml_path.exists():
        return BundleYaml(name=bundle_path.name)
    with open(yaml_path) as f:
        raw = yaml.safe_load(f) or {}
    try:
        return BundleYaml.model_validate(raw)
    except ValidationError as exc:
        # If the error is solely about the ``roles`` field, strip it and retry.
        _roles_locs = {("roles",), ("roles", "default_entry"), ("roles", "default_exit"), ("roles", "names")}
        if any(e["loc"] in _roles_locs for e in exc.errors()):
            raw.pop("roles", None)
            return BundleYaml.model_validate(raw)
        raise


# ---------------------------------------------------------------------------
# JobSpec
# ---------------------------------------------------------------------------

@dataclass
class JobSpec:
    """Specification produced by a @role function.

    system_prompt: path relative to bundle root (e.g. "prompts/worker.md")
                   OR a literal prompt string.
    tools:         list of tool names to expose ("bash", "spawn", or bundle tools).
    context_sections: list of context provider names from bundle contexts/.
    preparation_fn: optional callable called before the agent loop.
    finalization_fn: optional callable called after the agent loop.
    """

    system_prompt: str
    tools: list[str] = field(default_factory=list)
    context_sections: list[str] = field(default_factory=list)
    preparation_fn: Callable[..., None] | None = None
    finalization_fn: Callable[..., None] | None = None


# ---------------------------------------------------------------------------
# @role decorator
# ---------------------------------------------------------------------------

def role(*, name: str, description: str = "") -> Callable:
    """Mark a function as a role definition.

    Usage in bundle roles/worker.py:

        from yoitsu_contracts.bundle import role, JobSpec

        @role(name="worker", description="Main task worker")
        def worker() -> JobSpec:
            return JobSpec(
                system_prompt="prompts/worker.md",
                tools=["bash"],
            )
    """
    def decorator(func: Callable) -> Callable:
        func.__is_role__ = True
        func.__role_name__ = name
        func.__role_description__ = description
        return func
    return decorator


# ---------------------------------------------------------------------------
# @tool decorator
# ---------------------------------------------------------------------------

# These parameter names are injected by the runner at dispatch time,
# not exposed in the tool's JSON schema.
_INJECTED_PARAMS = frozenset({"workspace", "emitter", "job_id"})

_PY_TO_JSON: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _build_tool_schema(func: Callable) -> dict:
    """Generate an OpenAI-compatible tool schema from a function's signature."""
    sig = inspect.signature(func)
    hints = get_type_hints(func)
    doc = inspect.getdoc(func) or func.__name__
    description = doc.split("\n\n")[0].strip()

    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in sig.parameters.items():
        if param_name in _INJECTED_PARAMS:
            continue
        py_type = hints.get(param_name, str)
        json_type = _PY_TO_JSON.get(py_type, "string")
        properties[param_name] = {"type": json_type}
        if param.default is inspect.Parameter.empty:
            required.append(param_name)

    return {
        "type": "function",
        "function": {
            "name": func.__name__,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def tool(func: Callable) -> Callable:
    """Mark a function as an agent tool and generate its JSON schema.

    Usage in bundle tools/my_tool.py:

        from yoitsu_contracts.bundle import tool

        @tool
        def read_file(path: str, workspace: str) -> str:
            '''Read a file from the workspace.'''
            with open(f"{workspace}/{path}") as f:
                return f.read()
    """
    func.__is_tool__ = True
    func.__tool_schema__ = _build_tool_schema(func)
    return func


# ---------------------------------------------------------------------------
# @context_provider decorator
# ---------------------------------------------------------------------------

def context_provider(*, name: str = "") -> Callable:
    """Mark a function as a context provider.

    Context providers are called during the Context stage to assemble
    additional sections passed to the LLM (beyond the system prompt).

    Usage in bundle contexts/task_history.py:

        from yoitsu_contracts.bundle import context_provider

        @context_provider(name="task_history")
        def provide_history(workspace: str, goal: str) -> str:
            ...
    """
    def decorator(func: Callable) -> Callable:
        func.__is_context_provider__ = True
        func.__context_provider_name__ = name or func.__name__
        return func
    return decorator

"""Bundle loading: roles, system prompts, and context providers."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from loguru import logger

from yoitsu_contracts.bundle import JobSpec


# ---------------------------------------------------------------------------
# Module loader (shared by role + tool + context loaders)
# ---------------------------------------------------------------------------

def _load_module(path: Path, module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


# ---------------------------------------------------------------------------
# Role loader
# ---------------------------------------------------------------------------

def load_role(bundle_path: Path, role_name: str) -> JobSpec:
    """Load a @role-decorated function from bundle/roles/{role_name}.py and call it."""
    role_file = bundle_path / "roles" / f"{role_name}.py"
    if not role_file.exists():
        raise FileNotFoundError(
            f"Role {role_name!r} not found at {role_file}. "
            f"Available roles: {[f.stem for f in (bundle_path / 'roles').glob('*.py')]}"
        )

    module = _load_module(role_file, f"_bundle_role_{role_name}")

    for attr_name in dir(module):
        attr = getattr(module, attr_name)
        if callable(attr) and getattr(attr, "__is_role__", False):
            if getattr(attr, "__role_name__", None) == role_name:
                spec = attr()
                if not isinstance(spec, JobSpec):
                    raise TypeError(
                        f"Role function {attr_name!r} must return a JobSpec, got {type(spec)}"
                    )
                logger.debug(f"Loaded role {role_name!r} from {role_file}")
                return spec

    raise ValueError(
        f"No @role-decorated function with name={role_name!r} found in {role_file}"
    )


# ---------------------------------------------------------------------------
# System prompt resolution
# ---------------------------------------------------------------------------

def resolve_system_prompt(spec: JobSpec, bundle_path: Path) -> str:
    """Resolve the system prompt from the JobSpec.

    If system_prompt ends with .md or .txt, load that file from bundle_path.
    Otherwise treat as a literal prompt string.
    """
    prompt = spec.system_prompt
    if prompt.endswith((".md", ".txt")):
        prompt_file = bundle_path / prompt
        if not prompt_file.exists():
            raise FileNotFoundError(
                f"System prompt file not found: {prompt_file}"
            )
        return prompt_file.read_text(encoding="utf-8")
    return prompt


# ---------------------------------------------------------------------------
# Context providers
# ---------------------------------------------------------------------------

def run_context_providers(
    spec: JobSpec,
    bundle_path: Path,
    *,
    workspace: str,
    goal: str,
) -> str:
    """Run all @context_provider functions listed in spec.context_sections.

    Returns a combined string to append to the user message as additional context.
    """
    if not spec.context_sections:
        return ""

    contexts_dir = bundle_path / "contexts"
    if not contexts_dir.is_dir():
        logger.warning("No contexts/ directory in bundle; skipping context providers")
        return ""

    parts: list[str] = []

    for name in spec.context_sections:
        py_file = contexts_dir / f"{name}.py"
        if not py_file.exists():
            logger.warning(f"Context provider {name!r} not found at {py_file}")
            continue

        try:
            module = _load_module(py_file, f"_bundle_ctx_{name}")
        except Exception as exc:
            logger.warning(f"Failed to load context provider {name!r}: {exc}")
            continue

        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if callable(attr) and getattr(attr, "__is_context_provider__", False):
                provider_name = getattr(attr, "__context_provider_name__", attr_name)
                if provider_name == name:
                    try:
                        import inspect
                        sig = inspect.signature(attr)
                        kwargs: dict = {}
                        if "workspace" in sig.parameters:
                            kwargs["workspace"] = workspace
                        if "goal" in sig.parameters:
                            kwargs["goal"] = goal
                        result = attr(**kwargs)
                        if result:
                            parts.append(str(result))
                    except Exception as exc:
                        logger.warning(f"Context provider {name!r} failed: {exc}")
                    break

    return "\n\n".join(parts)

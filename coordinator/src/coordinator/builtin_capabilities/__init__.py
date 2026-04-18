"""Built-in capabilities available to all bundles.

These capabilities are provided by the coordinator and don't need to be
included in each bundle's capabilities/ directory. Bundles just declare
them in their bundle.yaml capabilities list.

Available built-in capabilities:
- git: target workspace clone/push lifecycle
"""

from __future__ import annotations

from types import ModuleType

# Registry of built-in capability modules
# Key: capability name, Value: module or module import path
BUILTIN_CAPABILITIES: dict[str, str] = {
    "git": "coordinator.builtin_capabilities.git",
}


def get_builtin_capability(name: str) -> ModuleType | None:
    """Get a built-in capability module by name.

    Returns None if not a built-in capability.
    """
    if name not in BUILTIN_CAPABILITIES:
        return None

    import importlib
    module_path = BUILTIN_CAPABILITIES[name]
    return importlib.import_module(module_path)
"""Load and invoke bundle capability modules."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from loguru import logger


def load_capabilities(bundle_path: Path, names: list[str]) -> list[ModuleType]:
    """Load capability modules from bundle/capabilities/. Returns list in order."""
    caps_dir = bundle_path / "capabilities"
    modules = []
    for name in names:
        cap_file = caps_dir / f"{name}.py"
        if not cap_file.exists():
            raise FileNotFoundError(
                f"Capability {name!r} not found at {cap_file}"
            )
        module = _load_module(cap_file, f"_cap_{name}")
        if not hasattr(module, "setup") or not hasattr(module, "finalize"):
            raise AttributeError(
                f"Capability {name!r} must expose setup() and finalize() at module level"
            )
        modules.append(module)
        logger.debug(f"Loaded capability: {name}")
    return modules


def run_capability_setup(
    caps: list[ModuleType],
    *,
    job_id: str,
    trenni_url: str,
    pod_token: str,
) -> None:
    """Call setup() on each capability. Raises on first failure.

    Capabilities receive pod_token (the bearer credential issued by Trenni
    at pod creation) rather than pod_id, since pod_id is no longer part of
    Trenni's container API URLs.
    """
    for cap in caps:
        name = getattr(cap, "__name__", "?")
        logger.info(f"Running capability setup: {name}")
        cap.setup(job_id=job_id, trenni_url=trenni_url, pod_token=pod_token)


def run_capability_finalize(caps: list[ModuleType], *, job_id: str) -> None:
    """Call finalize() on each capability. Raises on first failure."""
    for cap in caps:
        name = getattr(cap, "__name__", "?")
        logger.info(f"Running capability finalize: {name}")
        cap.finalize(job_id=job_id)


def _load_module(path: Path, module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module

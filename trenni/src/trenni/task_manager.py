"""Bundle validation and task-level management utilities for Trenni.

Provides fail-fast bundle validation at load time.  When a bundle is
rejected the ``trenni.bundle.rejected`` event is enqueued for
ControlPlane to persist to Pasloe (never emitted directly over HTTP).
"""

from __future__ import annotations

from typing import Callable

try:
    from yoitsu_contracts.events import EventTypes
except ImportError:  # pragma: no cover — fallback for non-workspace environments
    class _EventTypes:  # type: ignore[no-redef]
        TRENNI_BUNDLE_REJECTED = "trenni.bundle.rejected"
        TRIGGER_REJECTED = "trigger.validation.rejected"
    EventTypes = _EventTypes

# Type alias for an emit callback that ControlPlane / Orchestrator can
# pass in so validation results can be queued into the emission buffer.
_EmitFn = Callable[[str, dict], None] | None


def validate_bundle(
    bundle_yaml: dict,
    *,
    emit: _EmitFn = None,
) -> list[str]:
    """Validate a parsed bundle.yaml dict against the fail-fast rules.

    Checks
    ------
    * ``roles.default_entry`` must be present and reference a role in
      ``roles.names``.
    * ``roles.default_exit`` must be present and reference a role in
      ``roles.names``.

    Returns
    -------
    List of human-readable error strings.  An empty list means the
    bundle is valid.

    Side effects
    ------------
    When the bundle is invalid and an *emit* callback is provided, a
    ``trenni.bundle.rejected`` event is queued via that callback.
    """
    errors: list[str] = []

    roles_section = bundle_yaml.get("roles")
    if roles_section is None or not isinstance(roles_section, dict):
        errors.append("roles.default_entry missing")
        errors.append("roles.default_exit missing")
        if emit:
            emit(
                EventTypes.TRENNI_BUNDLE_REJECTED,
                {
                    "bundle": bundle_yaml.get("name", "<unknown>"),
                    "reason": "; ".join(errors),
                },
            )
        return errors

    role_names_raw = roles_section.get("names")
    role_names: set[str] = set()
    if isinstance(role_names_raw, list):
        try:
            role_names = set(role_names_raw)
        except TypeError:
            pass  # unhashable entries (e.g. [{role: worker}]) — treat names as empty
    default_entry = roles_section.get("default_entry")
    default_exit = roles_section.get("default_exit")

    if default_entry is None:
        errors.append(
            "roles.default_entry is required but missing"
        )
    elif not isinstance(default_entry, str) or not default_entry.strip():
        errors.append(
            "roles.default_entry must be a non-empty string"
        )
    elif default_entry not in role_names:
        errors.append(
            f"roles.default_entry = {default_entry!r} "
            f"is not defined in roles.names ({role_names})"
        )

    if default_exit is None:
        errors.append(
            "roles.default_exit is required but missing"
        )
    elif not isinstance(default_exit, str) or not default_exit.strip():
        errors.append(
            "roles.default_exit must be a non-empty string"
        )
    elif default_exit not in role_names:
        errors.append(
            f"roles.default_exit = {default_exit!r} "
            f"is not defined in roles.names ({role_names})"
        )

    if errors and emit:
        emit(
            EventTypes.TRENNI_BUNDLE_REJECTED,
            {
                "bundle": bundle_yaml.get("name", "<unknown>"),
                "reason": "; ".join(errors),
            },
        )

    return errors

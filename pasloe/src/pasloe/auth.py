"""Pasloe source key helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from pasloe.settings import Settings


def new_push_key() -> str:
    return f"psk_{secrets.token_urlsafe(32)}"


def key_secret(settings: Settings) -> str:
    secret = settings.source_key_secret
    if not secret:
        raise RuntimeError("PASLOE_SOURCE_KEY_SECRET is required")
    return secret


def hash_push_key(push_key: str, settings: Settings) -> str:
    digest = hmac.new(
        key_secret(settings).encode("utf-8"),
        push_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"hmac-sha256:{digest}"


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


def event_type_allowed(source: Any, event_type: str) -> bool:
    exact = source.allowed_event_types or []
    prefixes = source.allowed_type_prefixes or []
    if event_type in exact:
        return True
    return any(event_type.startswith(prefix) for prefix in prefixes)

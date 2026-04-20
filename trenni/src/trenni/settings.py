"""Trenni scheduler configuration from environment variables."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class TrenniSettings(BaseSettings):
    pasloe_url: str
    podman_socket: str = "/run/user/1000/podman/podman.sock"
    coordinator_image: str = "localhost/yoitsu-v2-coordinator:dev"
    agent_image: str = "localhost/yoitsu-v2-runner:dev"
    api_port: int = 9090
    api_host: str = "0.0.0.0"
    poll_interval_seconds: float = 2.0
    supervisor_backfill_seconds: float = 30.0
    checkpoint_enabled: bool = True
    checkpoint_interval_seconds: float = 60.0
    watchdog_timeout_seconds: float = 300.0
    watchdog_check_interval_seconds: float = 30.0

    model_config = SettingsConfigDict(
        env_prefix="TRENNI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

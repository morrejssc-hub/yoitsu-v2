"""Pasloe configuration via environment variables."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    pg_user: str = "yoitsu"
    pg_password: str = "yoitsu"
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432
    pg_db: str = "pasloe_v2"
    source_registration_key: str = ""
    source_key_secret: str = ""
    bootstrap_push_key: str = ""
    bootstrap_source_id: str = "yoitsu-internal"

    model_config = SettingsConfigDict(env_prefix="PASLOE_")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_db}"
        )

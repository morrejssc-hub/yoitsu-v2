"""Shared configuration models for yoitsu-v2."""

from __future__ import annotations

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMConfig(BaseModel):
    model: str = "gpt-4o-mini"
    api_base: str = ""               # OpenAI-compatible base URL override
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.0
    max_tokens: int = 8192
    max_iterations: int = 30
    timeout_seconds: int = 300

    model_config = {"extra": "forbid"}


class PasloeConfig(BaseModel):
    url: str = ""                    # empty → no-op emitter
    source_id: str = "runner"

    model_config = {"extra": "forbid"}


class RunnerConfig(BaseModel):
    job_id: str = ""                 # generated if empty
    task_id: str = ""
    bundle_path: str                 # Phase 0: local path; Phase 1+: /volumes/bundle mount
    target_path: str = ""            # Phase 1+: /volumes/target mount
    role: str = "worker"
    goal: str
    llm: LLMConfig = Field(default_factory=LLMConfig)
    pasloe: PasloeConfig = Field(default_factory=PasloeConfig)
    workspace_path: str = ""         # override; empty = use target_path or create tempdir
    git_user_name: str = "Yoitsu Agent"
    git_user_email: str = "agent@yoitsu.local"
    comms_socket: str = ""           # Phase 1+: unix socket path to notify Coordinator
    job_timeout_seconds: int = 28800  # 8h wall-clock budget

    model_config = {"extra": "forbid"}


class TrenniConfig(BaseSettings):
    """Configuration for the Trenni scheduler service."""

    pasloe_url: str
    podman_socket: str = "/run/user/1000/podman/podman.sock"
    coordinator_image: str = "localhost/yoitsu-v2-coordinator:dev"
    agent_image: str = "localhost/yoitsu-v2-runner:dev"
    api_port: int = 9090
    api_host: str = "0.0.0.0"
    poll_interval_seconds: float = 2.0
    supervisor_backfill_seconds: float = 30.0

    model_config = SettingsConfigDict(
        env_prefix="TRENNI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

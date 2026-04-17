"""Shared configuration models for yoitsu-v2 runner."""

from __future__ import annotations

from pydantic import BaseModel, Field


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
    bundle_path: str
    role: str = "worker"
    goal: str
    llm: LLMConfig = Field(default_factory=LLMConfig)
    pasloe: PasloeConfig = Field(default_factory=PasloeConfig)
    workspace_path: str = ""         # override; empty = create tempdir
    git_user_name: str = "Yoitsu Agent"
    git_user_email: str = "agent@yoitsu.local"

    model_config = {"extra": "forbid"}

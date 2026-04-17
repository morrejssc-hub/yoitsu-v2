"""Runner configuration from environment variables.

CLI flags take precedence; env vars provide defaults so the runner works
out of a .env file or systemd EnvironmentFile without extra flags.

Priority (highest → lowest):
  CLI flag  >  environment variable  >  code default
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class RunnerSettings(BaseSettings):
    # LLM
    llm_model: str = "gpt-4o-mini"
    llm_api_base: str = ""          # also checked: OPENAI_BASE_URL (OpenAI SDK standard)
    llm_api_key_env: str = "OPENAI_API_KEY"
    llm_max_iterations: int = 30
    llm_temperature: float = 0.0
    llm_max_tokens: int = 8192
    llm_timeout_seconds: int = 300

    # Pasloe
    pasloe_url: str = ""            # e.g. http://127.0.0.1:8080

    # Git
    git_user_name: str = "Yoitsu Agent"
    git_user_email: str = "agent@yoitsu.local"

    # Phase 1+: volume-based paths (set by Coordinator)
    bundle_path: str = ""           # /volumes/bundle (read-only)
    target_path: str = ""           # /volumes/target (read-write workspace)
    comms_socket: str = ""          # /volumes/comms/agent.sock
    job_timeout_seconds: int = 28800  # 8h wall-clock budget

    model_config = SettingsConfigDict(
        env_prefix="RUNNER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def effective_api_base(self) -> str:
        """Return the LLM API base URL.

        Checks RUNNER_LLM_API_BASE first, then OPENAI_BASE_URL (the standard
        env var the OpenAI SDK itself reads), so either works.
        """
        if self.llm_api_base:
            return self.llm_api_base
        import os
        return os.environ.get("OPENAI_BASE_URL", "")

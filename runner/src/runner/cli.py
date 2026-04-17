"""Command-line interface for the yoitsu-v2 runner.

Priority for all config values (highest → lowest):
  CLI flag  >  RUNNER_* env var / .env file  >  code default
"""

from __future__ import annotations

import argparse
import sys
import uuid

from dotenv import load_dotenv
from loguru import logger

from yoitsu_contracts.config import LLMConfig, PasloeConfig, RunnerConfig
from runner.settings import RunnerSettings


def build_parser(settings: RunnerSettings) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="runner",
        description="Yoitsu v2 — run a single agent job",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--bundle", required=True, metavar="PATH",
                        help="Path to the bundle git repository")
    parser.add_argument("--role", default="worker", metavar="NAME",
                        help="Role name to execute")
    parser.add_argument("--goal", required=True, metavar="TEXT",
                        help="Goal description for the job")
    parser.add_argument("--model", default=settings.llm_model, metavar="MODEL",
                        help="LLM model  [env: RUNNER_LLM_MODEL]")
    parser.add_argument("--api-base", default=settings.effective_api_base(), metavar="URL",
                        help="OpenAI-compatible base URL  [env: RUNNER_LLM_API_BASE or OPENAI_BASE_URL]")
    parser.add_argument("--max-iterations", type=int, default=settings.llm_max_iterations,
                        help="Max LLM iterations  [env: RUNNER_LLM_MAX_ITERATIONS]")
    parser.add_argument("--pasloe-url", default=settings.pasloe_url, metavar="URL",
                        help="Pasloe v2 URL  [env: RUNNER_PASLOE_URL]")
    parser.add_argument("--job-id", default="", metavar="ID",
                        help="Job ID (auto-generated if omitted)")
    parser.add_argument("--workspace", default="", metavar="PATH",
                        help="Workspace directory (temp dir if omitted)")
    parser.add_argument("--git-name", default=settings.git_user_name,
                        help="Git author name  [env: RUNNER_GIT_USER_NAME]")
    parser.add_argument("--git-email", default=settings.git_user_email,
                        help="Git author email  [env: RUNNER_GIT_USER_EMAIL]")
    parser.add_argument("--target", default=settings.target_path, metavar="PATH",
                        help="Target repo workspace directory  [env: RUNNER_TARGET_PATH]")
    parser.add_argument("--comms-socket", default=settings.comms_socket, metavar="PATH",
                        help="Unix socket path to notify Coordinator  [env: RUNNER_COMMS_SOCKET]")
    parser.add_argument("--job-timeout", type=int, default=settings.job_timeout_seconds,
                        help="Wall-clock timeout in seconds  [env: RUNNER_JOB_TIMEOUT_SECONDS]")
    parser.add_argument("--task-id", default="", metavar="ID",
                        help="Task ID this job belongs to")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Enable debug logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Load .env into os.environ first so the OpenAI SDK (and everything else
    # that reads os.environ directly) picks up OPENAI_API_KEY etc.
    load_dotenv()
    settings = RunnerSettings()
    parser = build_parser(settings)
    args = parser.parse_args(argv)

    logger.remove()
    level = "DEBUG" if args.verbose else "INFO"
    logger.add(sys.stderr, level=level, format="<level>{level:<8}</level> {message}")

    config = RunnerConfig(
        job_id=args.job_id or f"job-{uuid.uuid4().hex[:12]}",
        task_id=args.task_id,
        bundle_path=args.bundle,
        target_path=args.target,
        role=args.role,
        goal=args.goal,
        workspace_path=args.workspace,
        comms_socket=args.comms_socket,
        job_timeout_seconds=args.job_timeout,
        llm=LLMConfig(
            model=args.model,
            api_base=args.api_base,
            api_key_env=settings.llm_api_key_env,
            max_iterations=args.max_iterations,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
        ),
        pasloe=PasloeConfig(url=args.pasloe_url),
        git_user_name=args.git_name,
        git_user_email=args.git_email,
    )

    if config.llm.api_base:
        logger.info(f"LLM base URL: {config.llm.api_base}")

    logger.info(
        f"Starting job {config.job_id!r} | role={config.role!r} | "
        f"model={config.llm.model} | bundle={config.bundle_path}"
    )

    try:
        from runner.pipeline import run_pipeline
        run_pipeline(config)
        return 0
    except KeyboardInterrupt:
        logger.warning("Interrupted")
        return 130
    except Exception as exc:
        logger.error(f"Job failed: {exc}")
        return 1

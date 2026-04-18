"""4-stage job execution pipeline.

Stages:
  1. Preparation  — validate environment, set up workspace
  2. Context      — load role, assemble LLM context
  3. Agent Loop   — LLM + tool dispatch
  4. Finalization — git commit, emit terminal event
"""

from __future__ import annotations

import signal
import tempfile
import traceback
import uuid
from pathlib import Path

from loguru import logger

from yoitsu_contracts.config import RunnerConfig

from runner.context import load_role, resolve_system_prompt, run_context_providers
from runner.emit import TraceEmitter
from runner.git_ops import commit_all_changes, ensure_identity, read_bundle_sha
from runner.llm import IterationLimitReached, LLMClient
from runner.socket_client import notify_coordinator
from runner.tools import ToolDispatcher, build_dispatcher

class JobTimeoutExceeded(Exception):
    pass


def _install_timeout(seconds: int, job_id: str) -> None:
    """Install a SIGALRM handler that raises JobTimeoutExceeded after `seconds`."""
    def _handler(signum: int, frame: object) -> None:
        raise JobTimeoutExceeded(
            f"Job wall-clock timeout exceeded ({seconds}s)"
        )
    signal.signal(signal.SIGALRM, _handler)
    signal.alarm(seconds)


def _cancel_timeout() -> None:
    signal.alarm(0)


def run_pipeline(config: RunnerConfig) -> None:
    """Execute a single Job from start to finish."""
    job_id = config.job_id or f"job-{uuid.uuid4().hex[:12]}"
    emitter = TraceEmitter(config.pasloe)

    bundle_path = Path(config.bundle_path).resolve()

    workspace_was_temp = False
    # Workspace resolution order: explicit > target_path volume > tempdir
    workspace: str = config.workspace_path or config.target_path

    # Install wall-clock timeout (SIGALRM; Unix only)
    if config.job_timeout_seconds > 0:
        try:
            _install_timeout(config.job_timeout_seconds, job_id)
        except (OSError, AttributeError):
            logger.warning(f"[{job_id}] Could not install SIGALRM timeout (not Unix?)")

    try:
        # ----------------------------------------------------------------
        # Stage 1: Preparation
        # ----------------------------------------------------------------
        _emit_stage(emitter, job_id, "init", "preparation")
        logger.info(f"[{job_id}] Stage 1: Preparation")

        if not bundle_path.is_dir():
            raise FileNotFoundError(f"Bundle path not found: {bundle_path}")

        roles_dir = bundle_path / "roles"
        if not roles_dir.is_dir():
            raise FileNotFoundError(f"Bundle has no roles/ directory: {bundle_path}")

        if not workspace:
            workspace = tempfile.mkdtemp(prefix="yoitsu-ws-")
            workspace_was_temp = True
            logger.info(f"[{job_id}] Created temp workspace: {workspace}")
        else:
            workspace = str(Path(workspace).resolve())
            logger.info(f"[{job_id}] Using workspace: {workspace}")

        # Load role early to validate it exists (fast failure)
        spec = load_role(bundle_path, config.role)
        if spec.preparation_fn:
            spec.preparation_fn(workspace=workspace, job_id=job_id)

        bundle_sha = read_bundle_sha(bundle_path)

        emitter.emit_event("agent.job.started", job_id=job_id, data={
            "bundle_path": str(bundle_path),
            "bundle_sha": bundle_sha,
            "role": config.role,
            "goal": config.goal,
            "workspace": workspace,
        })

        # ----------------------------------------------------------------
        # Stage 2: Context
        # ----------------------------------------------------------------
        _emit_stage(emitter, job_id, "preparation", "context")
        logger.info(f"[{job_id}] Stage 2: Context")

        system_prompt = resolve_system_prompt(spec, bundle_path)
        extra_context = run_context_providers(
            spec, bundle_path, workspace=workspace, goal=config.goal
        )

        task_content = config.goal
        if extra_context:
            task_content = f"{config.goal}\n\n---\n\n{extra_context}"

        # ----------------------------------------------------------------
        # Stage 3: Agent Loop
        # ----------------------------------------------------------------
        _emit_stage(emitter, job_id, "context", "agent_loop")
        logger.info(f"[{job_id}] Stage 3: Agent Loop")

        llm = LLMClient(config.llm, emitter, job_id=job_id)

        tools = build_dispatcher(spec.tools, bundle_path, emitter)

        result = _run_agent_loop(
            job_id=job_id,
            system_prompt=system_prompt,
            task_content=task_content,
            workspace=workspace,
            llm=llm,
            tools=tools,
            emitter=emitter,
        )

        # ----------------------------------------------------------------
        # Stage 4: Finalization
        # ----------------------------------------------------------------
        _emit_stage(emitter, job_id, "agent_loop", "finalization")
        logger.info(f"[{job_id}] Stage 4: Finalization")

        if spec.finalization_fn:
            spec.finalization_fn(workspace=workspace, job_id=job_id, result=result)

        git_ref = _try_git_commit(workspace, config, job_id)

        # Check hallucination gate: require_commit enforced here
        if spec.require_commit and not git_ref:
            raise RuntimeError(
                f"Role '{config.role}' requires a git commit (require_commit=True) but none was produced"
            )

        summary = result.get("summary", "")
        emitter.emit_event("agent.job.completed", job_id=job_id, data={
            "job_id": job_id,
            "task_id": config.task_id,
            "summary": summary,
            "status": result.get("status", "complete"),
            "git_ref": git_ref or "",
            "bundle_sha": read_bundle_sha(bundle_path),
        })

        _cancel_timeout()
        notify_coordinator(
            config.comms_socket,
            job_id=job_id,
            success=True,
            git_ref=git_ref or "",
            summary=summary,
        )

        logger.success(
            f"[{job_id}] Job completed. status={result.get('status')} git_ref={git_ref}"
        )

    except JobTimeoutExceeded as exc:
        tb = traceback.format_exc()
        logger.error(f"[{job_id}] Job timed out: {exc}")
        emitter.emit_event("agent.job.failed", job_id=job_id, data={
            "job_id": job_id,
            "task_id": config.task_id,
            "error": str(exc),
            "traceback": tb,
            "code": "JobTimeoutExceeded",
        })
        notify_coordinator(
            config.comms_socket,
            job_id=job_id,
            success=False,
            error=str(exc),
        )
        raise

    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"[{job_id}] Job failed: {exc}")
        emitter.emit_event("agent.job.failed", job_id=job_id, data={
            "job_id": job_id,
            "task_id": config.task_id,
            "error": str(exc),
            "traceback": tb,
            "code": type(exc).__name__,
        })
        _cancel_timeout()
        notify_coordinator(
            config.comms_socket,
            job_id=job_id,
            success=False,
            error=str(exc),
        )
        raise
    finally:
        emitter.close()
        if workspace_was_temp:
            logger.debug(f"[{job_id}] Temp workspace preserved at {workspace} (not deleted)")


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------

def _run_agent_loop(
    *,
    job_id: str,
    system_prompt: str,
    task_content: str,
    workspace: str,
    llm: LLMClient,
    tools: ToolDispatcher,
    emitter: TraceEmitter,
) -> dict:
    """Core LLM + tool loop with finish_reason-driven termination.

    Exits when:
    - finish_reason == 'stop' and no tool_calls: normal completion
    - finish_reason == 'tool_calls' but tool_calls empty: retry with guidance
    - Other finish_reason (length, content_filter, etc.): terminate with summary
    - IterationLimitReached: partial completion
    """
    messages: list[dict] = [{"role": "user", "content": task_content}]
    system_messages = [{"role": "system", "content": system_prompt}]

    try:
        while True:
            response = llm.call(system_messages + messages, tools.schemas())
            messages.append(response.raw_message)

            # Handle tool calls
            if response.tool_calls:
                for tc in response.tool_calls:
                    result = tools.execute(
                        tc.name, tc.id, tc.arguments, workspace, job_id
                    )
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result.output,
                    })
                continue

            # No tool calls: decide based on finish_reason
            text = (response.text or "").strip()

            if response.finish_reason == "stop":
                # Normal completion
                summary = text or "Task complete."
                return {"summary": summary, "status": "complete", "messages": messages}

            if response.finish_reason == "tool_calls":
                # Malformed: declared tool_calls but none parseable
                messages.append({
                    "role": "user",
                    "content": "Your last response declared tool_calls but none were parseable — please retry using the proper tool calling API.",
                })
                continue

            # Abnormal finish_reason (length, content_filter, etc.): terminate but
            # surface the reason so callers can distinguish from clean completion.
            reason = response.finish_reason or "unknown"
            logger.warning(f"[{job_id}] Agent loop ended with finish_reason={reason!r}")
            summary = text or f"Terminated: {reason}"
            return {"summary": summary, "status": reason, "messages": messages}

    except IterationLimitReached as exc:
        logger.warning(f"[{job_id}] {exc}")
        return {
            "summary": "Iteration limit reached.",
            "status": "partial",
            "messages": messages,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _emit_stage(emitter: TraceEmitter, job_id: str, from_: str, to: str) -> None:
    # Per event-taxonomy.md §3.5 (Scheme A): runner emits coordinator.stage.*
    # source = coordinator (logical归属), not agent (physical emitter)
    emitter.emit_event("coordinator.stage.entered", job_id=job_id, data={
        "job_id": job_id,
        "stage": to,
    })


def _try_git_commit(workspace: str, config: RunnerConfig, job_id: str) -> str | None:
    """Attempt to commit all changes in the workspace. Returns SHA or None."""
    import pygit2

    workspace_path = Path(workspace)
    try:
        pygit2.Repository(str(workspace_path))
    except pygit2.GitError:
        logger.debug(f"[{job_id}] Workspace is not a git repo; skipping commit")
        return None

    ensure_identity(
        workspace_path,
        name=config.git_user_name,
        email=config.git_user_email,
    )

    goal_slug = config.goal[:40].replace(" ", "-").replace("/", "-").lower()
    message = f"yoitsu: {config.role}/{job_id[:8]} — {goal_slug}"

    sha = commit_all_changes(
        workspace_path,
        message=message,
        author_name=config.git_user_name,
        author_email=config.git_user_email,
    )

    if sha:
        logger.info(f"[{job_id}] Git commit: {sha[:12]}")
    else:
        logger.info(f"[{job_id}] No changes to commit")

    return sha

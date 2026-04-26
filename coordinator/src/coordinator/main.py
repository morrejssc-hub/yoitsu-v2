"""Coordinator container entry point.

Lifecycle:
  PREPARE  → git clone bundle + target → capability setup → start Agent
  WAIT     → unix socket: wait for Agent completion signal
  FINALIZE → capability finalize → git push → emit coordinator.job.completed/failed
  POST-SUCCESS (Phase 2) → run observation analyzers (soft phase)

Stage events: coordinator.stage.entered/completed/failed emitted per phase.
"""

from __future__ import annotations

import importlib.util
import multiprocessing
import os
import queue
import socket
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from loguru import logger
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from yoitsu_contracts.artifacts import (
    ArtifactsYaml,
    diff_artifacts,
    load_artifacts_yaml,
)
from yoitsu_contracts.bundle import load_bundle_yaml

from coordinator.capability import (
    CapabilityContext,
    CapabilityError,
    EventSpec,
    load_capabilities,
    run_capability_finalize,
    run_capability_setup,
)
from coordinator.emit import CoordinatorEmitter
from coordinator.git_ops import git_checkout_ref, git_clone, read_head_sha
from coordinator.s3_ops import build_s3_client_from_env
from coordinator.socket_server import accept_agent_result, bind_socket
from coordinator.trenni_client import TrenniContainerClient

if TYPE_CHECKING:
    from coordinator.s3_ops import S3Client


class CoordinatorConfig(BaseSettings):
    bundle_repo: str
    bundle_ref: str = Field(default="", validation_alias=AliasChoices("BUNDLE_REF", "bundle_ref"))
    workspace_repo: str
    job_id: str
    task_id: str = ""
    role: str = "worker"
    goal: str = ""
    pasloe_url: str = ""
    llm_model: str = Field(default="qwen-plus", validation_alias=AliasChoices("RUNNER_LLM_MODEL", "llm_model"))
    llm_base: str = Field(default="", validation_alias=AliasChoices("OPENAI_BASE_URL", "llm_base"))

    # POD_* env vars injected by Trenni - validated at startup for fail-fast
    # Default to empty string so pydantic construction succeeds; validated in main()
    pod_id: str = Field(default="", validation_alias=AliasChoices("POD_ID", "pod_id"))
    pod_token: str = Field(default="", validation_alias=AliasChoices("POD_TOKEN", "pod_token"))
    trenni_api_url: str = Field(default="", validation_alias=AliasChoices("POD_TRENNI_URL", "TRENNI_API_URL", "trenni_api_url"))

    # Volume names from POD_*_VOL env vars - used only for agent launch mount config
    bundle_vol_name: str = Field(default="", validation_alias=AliasChoices("POD_BUNDLE_VOL", "bundle_vol_name"))
    target_vol_name: str = Field(default="", validation_alias=AliasChoices("POD_TARGET_VOL", "target_vol_name"))
    comms_vol_name: str = Field(default="", validation_alias=AliasChoices("POD_COMMS_VOL", "comms_vol_name"))

    # Container mount paths - FIXED, not from env. Coordinator and Runner both use these.
    bundle_volume: str = "/volumes/bundle"
    target_volume: str = "/volumes/target"
    comms_volume: str = "/volumes/comms"

    agent_image: str = "localhost/yoitsu-v2-runner:dev"
    job_timeout_seconds: int = 28800
    task_env_ref: dict[str, Any] | None = Field(default=None, validation_alias=AliasChoices("TASK_ENV_REF", "task_env_ref"))

    # Git identity
    git_user_name: str = "Yoitsu Agent"
    git_user_email: str = "agent@yoitsu.local"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    def validate_pod_env(self) -> None:
        """Fail-fast if required POD_* environment variables are missing.

        Trenni is responsible for injecting these at pod creation. Missing values
        indicate the Coordinator was not launched properly by Trenni.
        """
        missing: list[str] = []
        if not self.pod_id:
            missing.append("POD_ID")
        if not self.pod_token:
            missing.append("POD_TOKEN")
        if not self.trenni_api_url:
            missing.append("POD_TRENNI_URL")
        if not self.bundle_vol_name:
            missing.append("POD_BUNDLE_VOL")
        if not self.target_vol_name:
            missing.append("POD_TARGET_VOL")
        if not self.comms_vol_name:
            missing.append("POD_COMMS_VOL")

        if missing:
            raise RuntimeError(
                f"Missing required POD_* environment variables: {', '.join(missing)}. "
                "Coordinator must be launched by Trenni which injects these at pod creation."
            )


# -----------------------------------------------------------------------------
# Stage result dataclasses
# -----------------------------------------------------------------------------


@dataclass
class PrepareResult:
    """Result of the PREPARE stage."""
    bundle_sha: str
    bundle_yaml: Any  # BundleYaml type
    caps: list[Any]  # List of capability modules
    s3: S3Client | None
    old_artifacts: ArtifactsYaml


@dataclass
class StageStartResult:
    """Result of the START stage (bind socket + start agent)."""
    server: socket.socket
    bundle_sha: str


def _build_agent_launch(cfg: CoordinatorConfig) -> tuple[list[str], list[str]]:
    """Build Agent container volume mounts and command arguments.

    The runner image uses `ENTRYPOINT ["runner"]`, so the command here must
    contain only CLI flags, not an extra executable prefix.

    Volume names (POD_*_VOL) are the source side of mounts; destinations are
    fixed paths that coordinator and runner both agree on.
    """
    # Mount destinations are fixed paths - coordinator and runner use these
    bundle_mount = "/volumes/bundle"
    target_mount = "/volumes/target"
    comms_mount = "/volumes/comms"

    comms_socket = str(Path(comms_mount) / "agent.sock")
    # Volume names from POD_*_VOL env vars (source), fixed mount paths (dest)
    volumes = [
        f"{cfg.bundle_vol_name}:{bundle_mount}:ro",
        f"{cfg.target_vol_name}:{target_mount}:rw",
        f"{cfg.comms_vol_name}:{comms_mount}:rw",
    ]
    command = [
        "--bundle",
        bundle_mount,
        "--role",
        cfg.role,
        "--goal",
        cfg.goal,
        "--job-id",
        cfg.job_id,
        "--task-id",
        cfg.task_id,
        "--workspace",
        target_mount,
        "--comms-socket",
        comms_socket,
        "--job-timeout",
        str(cfg.job_timeout_seconds),
    ]
    if cfg.pasloe_url:
        command += ["--pasloe-url", cfg.pasloe_url]
    return volumes, command


class AnalyzerExecutionError(RuntimeError):
    """Analyzer subprocess failed while loading or running analyze()."""

    def __init__(self, error: str, traceback_text: str = "") -> None:
        super().__init__(error)
        self.traceback_text = traceback_text


def _load_module_from_path(module_key: str, module_path: Path):
    spec = importlib.util.spec_from_file_location(module_key, str(module_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_key] = module
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _analyzer_worker(
    analyzer_path: str,
    job_id: str,
    events: list[dict],
    result_queue,
) -> None:
    try:
        analyzer_file = Path(analyzer_path)
        module = _load_module_from_path(
            f"_obs_worker_{os.getpid()}_{analyzer_file.stem}",
            analyzer_file,
        )
        if not hasattr(module, "analyze"):
            result_queue.put({"status": "missing"})
            return
        result_queue.put(
            {
                "status": "ok",
                "result": module.analyze(events=events, job_id=job_id),
            }
        )
    except Exception as exc:
        result_queue.put(
            {
                "status": "error",
                "error": str(exc),
                "traceback": traceback.format_exc()[:2000],
            }
        )


def _run_analyzer_with_timeout(
    analyzer_file: Path,
    *,
    job_id: str,
    events: list[dict],
    timeout_seconds: float,
):
    """Run a bundle analyzer in a child process and enforce a hard timeout."""
    start_method = "fork" if "fork" in multiprocessing.get_all_start_methods() else "spawn"
    ctx = multiprocessing.get_context(start_method)
    result_queue = ctx.Queue()
    proc = ctx.Process(
        target=_analyzer_worker,
        args=(str(analyzer_file), job_id, events, result_queue),
        daemon=True,
    )

    proc.start()
    try:
        proc.join(timeout_seconds)
        if proc.is_alive():
            proc.terminate()
            proc.join(5.0)
            if proc.is_alive():
                proc.kill()
                proc.join(1.0)
            raise TimeoutError(
                f"Analyzer {analyzer_file.stem!r} timed out after {timeout_seconds:.1f}s"
            )

        try:
            payload = result_queue.get(timeout=1.0)
        except queue.Empty:
            if proc.exitcode == 0:
                return None
            raise RuntimeError(
                f"Analyzer {analyzer_file.stem!r} exited with code {proc.exitcode}"
            ) from None
    finally:
        result_queue.close()
        result_queue.join_thread()

    status = payload.get("status")
    if status == "ok":
        return payload.get("result")
    if status == "missing":
        raise AttributeError(f"Analyzer {analyzer_file.stem!r} has no analyze()")
    if status == "error":
        raise AnalyzerExecutionError(
            payload.get("error", "Analyzer failed"),
            payload.get("traceback", ""),
        )
    raise RuntimeError(f"Analyzer {analyzer_file.stem!r} returned invalid status {status!r}")


# -----------------------------------------------------------------------------
# Stage functions
# -----------------------------------------------------------------------------


def _stage_prepare(
    cfg: CoordinatorConfig,
    bundle_path: Path,
    workspace_path: Path,
    artifacts_path: Path,
    emitter: CoordinatorEmitter,
) -> PrepareResult:
    """PREPARE stage: clone bundle, load bundle yaml, setup S3, run capabilities.

    Note: Target repo clone is handled by git capability (if declared).
    Coordinator only ensures target volume exists and is writable.
    """
    logger.info(f"[{cfg.job_id}] PREPARE: cloning bundle")

    # Clone bundle (coordinator owns bundle lifecycle)
    git_clone(cfg.bundle_repo, str(bundle_path), branch="main")
    if getattr(cfg, "bundle_ref", ""):
        git_checkout_ref(bundle_path, cfg.bundle_ref)

    # Ensure target volume exists (git capability will clone if declared)
    workspace_path.mkdir(parents=True, exist_ok=True)

    bundle_sha = read_head_sha(bundle_path)
    bundle_yaml = load_bundle_yaml(bundle_path)

    logger.info(f"[{cfg.job_id}] Bundle: {bundle_yaml.name} @ {bundle_sha[:12]}")

    # Phase 2: S3 artifact download
    s3 = build_s3_client_from_env()
    old_artifacts = ArtifactsYaml()
    if s3 and artifacts_path.exists():
        old_artifacts = load_artifacts_yaml(artifacts_path)
        artifacts_vol = Path("/volumes/artifacts")
        artifacts_vol.mkdir(parents=True, exist_ok=True)
        for name, entry in old_artifacts.artifacts.items():
            local = artifacts_vol / name
            try:
                s3.download(entry.s3_uri, local, expected_hash=entry.content_hash)
            except Exception as exc:
                logger.warning(f"S3 download failed for {name!r}: {exc}")

    # Load + run capabilities setup with new contract
    caps: list[Any] = []
    cap_names = bundle_yaml.capabilities_for_role(cfg.role)
    if cap_names:
        caps = load_capabilities(bundle_path, cap_names)
        emitter.emit("coordinator.stage.entered", {"job_id": cfg.job_id, "stage": "capabilities"})
        cap_ctx = CapabilityContext(
            job_id=cfg.job_id,
            task_id=cfg.task_id,
            goal=cfg.goal,
            trenni_url=cfg.trenni_api_url,
            pod_token=cfg.pod_token,
            bundle_path=bundle_path,
            workspace_path=workspace_path,
            role=cfg.role,
            bundle_repo=cfg.bundle_repo,
            workspace_repo=cfg.workspace_repo,
            bundle_sha=bundle_sha,
            task_env_ref=getattr(cfg, "task_env_ref", None),
        )
        try:
            events = run_capability_setup(caps, cap_ctx)
            # Emit all events returned by capabilities
            for event in events:
                emitter.emit(event.type, event.data)
        except CapabilityError as exc:
            # Emit events from failed capability (including capability.failed)
            for event in exc.events:
                emitter.emit(event.type, event.data)
            raise
        emitter.emit("coordinator.stage.completed", {"job_id": cfg.job_id, "stage": "capabilities"})

    return PrepareResult(
        bundle_sha=bundle_sha,
        bundle_yaml=bundle_yaml,
        caps=caps,
        s3=s3,
        old_artifacts=old_artifacts,
    )


def _stage_start_agent(
    cfg: CoordinatorConfig,
    bundle_sha: str,
    socket_path: str,
) -> socket.socket:
    """START stage: bind socket and start agent container.

    Returns the bound server socket (caller owns cleanup).
    """
    logger.info(f"[{cfg.job_id}] BIND: creating socket at {socket_path}")
    server = bind_socket(socket_path)

    logger.info(f"[{cfg.job_id}] START: launching agent container")
    agent_env = _build_agent_env(cfg, bundle_sha)
    agent_volumes, agent_command = _build_agent_launch(cfg)

    with TrenniContainerClient(cfg.trenni_api_url, pod_token=cfg.pod_token) as trenni:
        trenni.start_container(
            name="agent",
            image=cfg.agent_image,
            env=agent_env,
            volumes=agent_volumes,
            command=agent_command,
        )

    return server


def _stage_wait(
    cfg: CoordinatorConfig,
    server: socket.socket,
    socket_path: str,
):
    """WAIT stage: accept agent connection and return result."""
    logger.info(f"[{cfg.job_id}] WAIT: accepting Agent connection on {socket_path}")
    return accept_agent_result(
        server,
        socket_path,
        timeout_seconds=cfg.job_timeout_seconds + 300,
    )


def _stage_finalize(
    cfg: CoordinatorConfig,
    result,  # AgentResult type
    prepare_result: PrepareResult,
    bundle_path: Path,
    workspace_path: Path,
    artifacts_path: Path,
    emitter: CoordinatorEmitter,
) -> bool:
    """FINALIZE stage: run capability finalize, upload artifacts, git push.

    Returns True if job completed successfully, False if agent reported failure.
    """
    logger.info(f"[{cfg.job_id}] FINALIZE: capability finalize + git push")

    capability_events: list[EventSpec] = []
    if prepare_result.caps:
        cap_ctx = CapabilityContext(
            job_id=cfg.job_id,
            task_id=cfg.task_id,
            goal=cfg.goal,
            trenni_url=cfg.trenni_api_url,
            pod_token=cfg.pod_token,
            bundle_path=bundle_path,
            workspace_path=workspace_path,
            role=cfg.role,
            bundle_repo=cfg.bundle_repo,
            workspace_repo=cfg.workspace_repo,
            bundle_sha=prepare_result.bundle_sha,
            task_env_ref=getattr(cfg, "task_env_ref", None),
            agent_result=result,
        )
        emitter.emit("coordinator.stage.entered", {"job_id": cfg.job_id, "stage": "capabilities"})
        try:
            capability_events = run_capability_finalize(prepare_result.caps, cap_ctx)
            # Emit all events returned by capabilities
            for event in capability_events:
                emitter.emit(event.type, event.data)
        except CapabilityError as exc:
            # Emit events from failed capability (including capability.failed)
            for event in exc.events:
                emitter.emit(event.type, event.data)
            raise
        emitter.emit("coordinator.stage.completed", {"job_id": cfg.job_id, "stage": "capabilities"})

    # Phase 2: S3 artifact upload for changed artifacts
    if prepare_result.s3 and artifacts_path.exists():
        new_artifacts = load_artifacts_yaml(artifacts_path)
        changed = diff_artifacts(prepare_result.old_artifacts, new_artifacts)
        artifacts_vol = Path("/volumes/artifacts")
        for name in changed:
            entry = new_artifacts.artifacts[name]
            local = artifacts_vol / name
            try:
                prepare_result.s3.upload(
                    local, entry.s3_uri, expected_hash=entry.content_hash
                )
            except Exception as exc:
                raise RuntimeError(f"S3 upload failed for {name!r}: {exc}") from exc

    # Bundle is read-only — workspace push is a capability concern (see factorio-bundle/capabilities/git.py)

    if result.success:
        pr_url = _extract_pr_url(capability_events)
        emitter.emit("coordinator.job.completed", {
            "job_id": cfg.job_id,
            "task_id": cfg.task_id,
            "bundle_sha": prepare_result.bundle_sha,
            "summary": result.summary,
            "git_ref": result.git_ref,
            "published_refs": _build_published_refs(
                prepare_result.bundle_sha, result.git_ref, pr_url=pr_url
            ),
        })
        logger.success(f"[{cfg.job_id}] coordinator.job.completed emitted")
        return True
    else:
        emitter.emit("coordinator.job.failed", {
            "job_id": cfg.job_id,
            "task_id": cfg.task_id,
            "bundle_sha": prepare_result.bundle_sha,
            "error": result.error,
            "stage": "finalize",
        })
        logger.error(f"[{cfg.job_id}] coordinator.job.failed in finalize: {result.error}")
        return False


def _cleanup_socket(server: socket.socket | None, socket_path: str) -> None:
    """Clean up socket resources."""
    if server is not None:
        try:
            server.close()
        except Exception:
            pass
        try:
            os.unlink(socket_path)
        except FileNotFoundError:
            pass


def _emit_job_failed(
    cfg: CoordinatorConfig | None,
    emitter: CoordinatorEmitter | None,
    prepare_result: PrepareResult | None,
    bundle_path: Path | None,
    exc: Exception,
    stage: str,
) -> None:
    """Emit coordinator.job.failed event with stage information.

    Handles cases where config/emitter may not be initialized yet.
    """
    if emitter is None:
        # Cannot emit without emitter - just log
        logger.error(f"Cannot emit coordinator.job.failed: emitter not initialized. Error: {exc}")
        return

    tb = traceback.format_exc()
    bundle_sha = ""
    if prepare_result:
        bundle_sha = prepare_result.bundle_sha
    elif bundle_path and bundle_path.exists():
        bundle_sha = read_head_sha(bundle_path)

    job_id = cfg.job_id if cfg else ""
    task_id = cfg.task_id if cfg else ""

    emitter.emit("coordinator.job.failed", {
        "job_id": job_id,
        "task_id": task_id,
        "bundle_sha": bundle_sha,
        "error": str(exc),
        "traceback": tb,
        "stage": stage,
    })


def main() -> None:
    """Coordinator entry point — orchestrates job lifecycle stages."""
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{level:<8}</level> {message}")

    prepare_result: PrepareResult | None = None
    server: socket.socket | None = None
    current_stage = "init"
    cfg: CoordinatorConfig | None = None
    emitter: CoordinatorEmitter | None = None
    bundle_path: Path | None = None
    workspace_path: Path | None = None
    socket_path: str | None = None

    try:
        # Config construction inside try block so ValidationError is caught
        current_stage = "config"
        cfg = CoordinatorConfig()
        # Fail-fast if required POD_* env vars are missing
        cfg.validate_pod_env()
        emitter = CoordinatorEmitter(cfg.pasloe_url, source_id="coordinator")

        bundle_path = Path(cfg.bundle_volume)
        workspace_path = Path(cfg.target_volume)
        socket_path = str(Path(cfg.comms_volume) / "agent.sock")
        artifacts_path = bundle_path / "artifacts.yaml"

        # PREPARE stage
        current_stage = "prepare"
        emitter.emit("coordinator.stage.entered", {"job_id": cfg.job_id, "stage": "prepare"})
        prepare_result = _stage_prepare(cfg, bundle_path, workspace_path, artifacts_path, emitter)
        emitter.emit("coordinator.stage.completed", {"job_id": cfg.job_id, "stage": "prepare"})

        # START stage (bind + launch agent)
        current_stage = "start"
        server = _stage_start_agent(cfg, prepare_result.bundle_sha, socket_path)

        # WAIT stage
        current_stage = "wait"
        result = _stage_wait(cfg, server, socket_path)

        # FINALIZE stage
        current_stage = "finalize"
        emitter.emit("coordinator.stage.entered", {"job_id": cfg.job_id, "stage": "finalize"})
        success = _stage_finalize(
            cfg, result, prepare_result, bundle_path, workspace_path, artifacts_path, emitter
        )
        if success:
            emitter.emit("coordinator.stage.completed", {"job_id": cfg.job_id, "stage": "finalize"})

        if not success:
            sys.exit(1)

        # POST-SUCCESS soft phase (failures here do NOT affect job terminal state)
        current_stage = "post_success"
        emitter.emit("coordinator.stage.entered", {"job_id": cfg.job_id, "stage": "post_success"})
        _run_post_success(
            cfg, bundle_path, prepare_result.bundle_yaml, prepare_result.bundle_sha, emitter
        )
        emitter.emit("coordinator.stage.completed", {"job_id": cfg.job_id, "stage": "post_success"})

    except Exception as exc:
        tb = traceback.format_exc()
        job_id_for_log = cfg.job_id if cfg else "unknown"
        logger.error(f"[{job_id_for_log}] Coordinator error in stage '{current_stage}': {exc}\n{tb}")
        if emitter and cfg:
            # Map internal main() stages to taxonomy stage names for failed event
            _STAGE_MAP = {
                "start": "prepare",
                "wait": "agent_loop",
            }
            taxonomy_stage = _STAGE_MAP.get(current_stage, current_stage)
            emitter.emit("coordinator.stage.failed", {
                "job_id": cfg.job_id,
                "stage": taxonomy_stage,
                "error": str(exc),
            })
        _emit_job_failed(cfg, emitter, prepare_result, bundle_path, exc, current_stage)
        sys.exit(1)
    finally:
        if server is not None and socket_path is not None:
            _cleanup_socket(server, socket_path)
        if emitter is not None:
            emitter.close()



def _build_agent_env(cfg: CoordinatorConfig, bundle_sha: str) -> dict[str, str]:
    """Build env dict for the Agent container."""
    env: dict[str, str] = {
        "BUNDLE_PATH": cfg.bundle_volume,
        "WORKSPACE_PATH": cfg.target_volume,
        "COMMS_SOCKET": str(Path(cfg.comms_volume) / "agent.sock"),
        "RUNNER_BUNDLE_PATH": cfg.bundle_volume,
        "RUNNER_WORKSPACE_PATH": cfg.target_volume,
        "RUNNER_COMMS_SOCKET": str(Path(cfg.comms_volume) / "agent.sock"),
        "RUNNER_PASLOE_URL": cfg.pasloe_url,
        "RUNNER_JOB_TIMEOUT_SECONDS": str(cfg.job_timeout_seconds),
        "JOB_ID": cfg.job_id,
        "TASK_ID": cfg.task_id,
        "ROLE": cfg.role,
        "GOAL": cfg.goal,
        "PASLOE_URL": cfg.pasloe_url,
        "BUNDLE_REF": getattr(cfg, "bundle_ref", ""),
        "BUNDLE_SHA": bundle_sha,
    }
    task_env_ref = getattr(cfg, "task_env_ref", None)
    if task_env_ref:
        import json
        env["TASK_ENV_REF"] = json.dumps(task_env_ref, sort_keys=True)
    # Pass through API key and model config
    env["RUNNER_LLM_MODEL"] = cfg.llm_model
    if cfg.llm_base:
        env["OPENAI_BASE_URL"] = cfg.llm_base

    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GIT_TOKEN",
        "PASLOE_PUSH_KEY",
        "PASLOE_SOURCE_ID",
        "PASLOE_PUSH_KEY_RUNNER",
    ):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def _build_published_refs(
    bundle_sha: str,
    git_ref: str,
    *,
    pr_url: str = "",
) -> list[dict[str, str]]:
    refs = []
    if bundle_sha:
        refs.append({"name": "bundle_sha", "uri": f"git+bundle@{bundle_sha}"})
    if git_ref:
        refs.append({"name": "target_commit", "uri": f"git+target@{git_ref}"})
    if pr_url:
        refs.append({"name": "pull_request", "uri": pr_url})
    return refs


def _extract_pr_url(events: list[EventSpec]) -> str:
    for event in events:
        if event.type != "coordinator.capability.completed":
            continue
        if event.data.get("name") == "git.pr_opened" and event.data.get("pr_url"):
            return str(event.data["pr_url"])
        details = event.data.get("details")
        if isinstance(details, dict) and details.get("action") == "pr_opened":
            pr_url = event.data.get("pr_url") or details.get("pr_url")
            if pr_url:
                return str(pr_url)
    return ""


def _run_post_success(
    cfg: CoordinatorConfig,
    bundle_path: Path,
    bundle_yaml,
    bundle_sha: str,
    emitter: "CoordinatorEmitter",
) -> None:
    """Post-success observation phase.

    Loads analyzers from bundle/observations/*.py, fetches all events for the
    job from Pasloe, and runs each analyzer. Results are emitted as
    coordinator.analyzer.result events. Failures here are soft — they do not
    change the Job's terminal state.
    """
    from yoitsu_contracts.client import PasloeClient
    from yoitsu_contracts.events import EventTypes

    STAGE_TIMEOUT = 300  # total budget for observation phase, seconds
    ANALYZER_TIMEOUT = 60  # per-analyzer timeout

    # Diagnostic events that should NOT count as "already done" (failed analyzers should retry)
    _ANALYZER_DIAGNOSTICS = frozenset({
        EventTypes.COORDINATOR_ANALYZER_FAILED,
        EventTypes.COORDINATOR_STAGE_FAILED,
    })

    obs_dir = bundle_path / "observations"
    if not obs_dir.is_dir():
        logger.info(f"[{cfg.job_id}] No observations/ dir in bundle — skipping")
        return

    configured = bundle_yaml.observation.analyzers if bundle_yaml.observation.analyzers else []
    if configured:
        analyzer_files = [
            obs_dir / f"{name}.py" for name in configured
            if (obs_dir / f"{name}.py").exists()
        ]
    else:
        analyzer_files = sorted(f for f in obs_dir.glob("*.py") if not f.stem.startswith("_"))
    if not analyzer_files:
        logger.info(f"[{cfg.job_id}] No analyzers found in bundle/observations/")
        return

    # Fetch all events for this job (used by analyzers + idempotency check)
    client = PasloeClient(cfg.pasloe_url, source_id="coordinator")
    try:
        events = client.get_all_job_events(cfg.job_id) if cfg.pasloe_url else []
    except Exception as exc:
        logger.warning(f"[{cfg.job_id}] Could not fetch job events for analyzers: {exc}")
        events = []
    finally:
        client.close()

    # Build idempotency set from already-emitted analyzer results in the job's history
    # Exclude diagnostic events (analyzer.failed, stage.failed) — failed analyzers should retry
    already_done: set[str] = {
        e["data"]["name"]
        for e in events
        if e.get("type", "") == EventTypes.COORDINATOR_ANALYZER_RESULT
        and isinstance(e.get("data"), dict)
        and e["data"].get("name")
    }

    import time as _time
    stage_deadline = _time.monotonic() + STAGE_TIMEOUT

    for analyzer_file in analyzer_files:
        if _time.monotonic() >= stage_deadline:
            logger.warning(f"[{cfg.job_id}] Observation stage timeout reached")
            emitter.emit(EventTypes.COORDINATOR_ANALYZER_FAILED, {
                "job_id": cfg.job_id,
                "name": "<stage_timeout>",
                "error": "timeout",
            })
            return

        analyzer_name = analyzer_file.stem
        if analyzer_name in already_done:
            logger.debug(f"[{cfg.job_id}] Skipping already-run analyzer: {analyzer_name}")
            continue

        logger.info(f"[{cfg.job_id}] Running analyzer: {analyzer_name}")
        try:
            remaining = stage_deadline - _time.monotonic()
            timeout = min(ANALYZER_TIMEOUT, max(1.0, remaining))
            result = _run_analyzer_with_timeout(
                analyzer_file,
                job_id=cfg.job_id,
                events=events,
                timeout_seconds=timeout,
            )

            if result is None:
                logger.debug(f"[{cfg.job_id}] Analyzer {analyzer_name!r} returned None")
                continue

            # One event per analyzer — list results stored under "results" key
            if isinstance(result, list):
                payload: dict = {"results": result}
            else:
                payload = result if isinstance(result, dict) else {}
            emitter.emit(EventTypes.COORDINATOR_ANALYZER_RESULT, {
                **payload,
                "job_id": cfg.job_id,
                "name": analyzer_name,
                "bundle_sha": bundle_sha,
                "audit_run": bool((cfg.task_env_ref or {}).get("audit_run")),
                "observation_config": {
                    "accumulate": bundle_yaml.observation.accumulate,
                    "cooldown_minutes": bundle_yaml.observation.cooldown_minutes,
                },
            })
            logger.info(f"[{cfg.job_id}] Analyzer {analyzer_name!r} emitted observation")

        except TimeoutError:
            logger.warning(f"[{cfg.job_id}] Analyzer {analyzer_name!r} timed out")
            emitter.emit(EventTypes.COORDINATOR_ANALYZER_FAILED, {
                "job_id": cfg.job_id,
                "name": analyzer_name,
                "error": "timeout",
            })
        except AttributeError as exc:
            logger.warning(f"[{cfg.job_id}] {exc}")
        except Exception as exc:
            tb = (
                exc.traceback_text
                if isinstance(exc, AnalyzerExecutionError)
                else traceback.format_exc()
            )
            logger.error(f"[{cfg.job_id}] Analyzer {analyzer_name!r} failed: {exc}")
            emitter.emit(EventTypes.COORDINATOR_ANALYZER_FAILED, {
                "job_id": cfg.job_id,
                "name": analyzer_name,
                "error": str(exc),
                "traceback": tb[:2000],
            })



if __name__ == "__main__":
    main()

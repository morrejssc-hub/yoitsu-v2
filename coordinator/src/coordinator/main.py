"""Coordinator container entry point.

Lifecycle:
  PREPARE  → git clone bundle + target → capability setup → start Agent
  WAIT     → unix socket: wait for Agent completion signal
  FINALIZE → capability finalize → git push → emit runtime.job.completed/failed
  POST-SUCCESS (Phase 2) → run observation analyzers (soft phase)
"""

from __future__ import annotations

import importlib.util
import multiprocessing
import os
import queue
import socket
import sys
import traceback
from pathlib import Path

from loguru import logger
from pydantic_settings import BaseSettings, SettingsConfigDict

from yoitsu_contracts.artifacts import (
    ArtifactsYaml,
    diff_artifacts,
    load_artifacts_yaml,
)
from yoitsu_contracts.bundle import load_bundle_yaml

from coordinator.capability import (
    load_capabilities,
    run_capability_finalize,
    run_capability_setup,
)
from coordinator.emit import CoordinatorEmitter
from coordinator.git_ops import git_clone, git_push, read_head_sha
from coordinator.s3_ops import build_s3_client_from_env
from coordinator.socket_server import accept_agent_result, bind_socket
from coordinator.trenni_client import TrenniContainerClient


class CoordinatorConfig(BaseSettings):
    bundle_repo: str
    target_repo: str
    job_id: str
    task_id: str = ""
    role: str = "worker"
    goal: str = ""
    pasloe_url: str = ""
    trenni_api_url: str = "http://127.0.0.1:9090"
    pod_id: str = ""
    pod_token: str = ""
    agent_image: str = "localhost/yoitsu-v2-runner:dev"
    job_timeout_seconds: int = 28800

    # Volume mount points
    bundle_volume: str = "/volumes/bundle"
    target_volume: str = "/volumes/target"
    comms_volume: str = "/volumes/comms"

    # Git identity
    git_user_name: str = "Yoitsu Agent"
    git_user_email: str = "agent@yoitsu.local"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


def _build_agent_launch(cfg: CoordinatorConfig) -> tuple[list[str], list[str]]:
    """Build Agent container volume mounts and command arguments.

    The runner image uses `ENTRYPOINT ["runner"]`, so the command here must
    contain only CLI flags, not an extra executable prefix.
    """
    comms_socket = str(Path(cfg.comms_volume) / "agent.sock")
    volumes = [
        f"{cfg.pod_id}-bundle-vol:{cfg.bundle_volume}:ro",
        f"{cfg.pod_id}-target-vol:{cfg.target_volume}:rw",
        f"{cfg.pod_id}-comms-vol:{cfg.comms_volume}:rw",
    ]
    command = [
        "--bundle",
        cfg.bundle_volume,
        "--role",
        cfg.role,
        "--goal",
        cfg.goal,
        "--job-id",
        cfg.job_id,
        "--task-id",
        cfg.task_id,
        "--target",
        cfg.target_volume,
        "--comms-socket",
        comms_socket,
        "--job-timeout",
        str(cfg.job_timeout_seconds),
    ]
    if cfg.pasloe_url:
        command += ["--pasloe-url", cfg.pasloe_url]
    return volumes, command


def _resolve_trenni_api_url(cfg: CoordinatorConfig) -> str:
    """Resolve Trenni API URL with a sane local default."""
    url = (cfg.trenni_api_url or "").strip()
    return url or "http://127.0.0.1:9090"


def _resolve_pod_id(cfg: CoordinatorConfig) -> str:
    """Resolve pod id from config, with best-effort environment fallback."""
    if cfg.pod_id:
        return cfg.pod_id
    env_pod_id = os.environ.get("POD_ID", "").strip()
    if env_pod_id:
        return env_pod_id
    # Best effort: if hostname is set to "<pod_id>-coordinator", recover pod id.
    hostname = os.environ.get("HOSTNAME", "").strip()
    if hostname.endswith("-coordinator") and len(hostname) > len("-coordinator"):
        return hostname[: -len("-coordinator")]
    return ""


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


def main() -> None:
    logger.remove()
    logger.add(sys.stderr, level="INFO", format="<level>{level:<8}</level> {message}")

    cfg = CoordinatorConfig()
    emitter = CoordinatorEmitter(
        cfg.pasloe_url, source_id=f"coordinator-{cfg.job_id[:8]}"
    )

    bundle_path = Path(cfg.bundle_volume)
    target_path = Path(cfg.target_volume)
    socket_path = str(Path(cfg.comms_volume) / "agent.sock")

    caps = []
    server: socket.socket | None = None
    runtime_completed = False
    old_artifacts = ArtifactsYaml()
    artifacts_path = bundle_path / "artifacts.yaml"

    try:
        # ----------------------------------------------------------------
        # PREPARE
        # ----------------------------------------------------------------
        logger.info(f"[{cfg.job_id}] PREPARE: cloning bundle and target")

        git_clone(cfg.bundle_repo, str(bundle_path), branch="main")
        git_clone(cfg.target_repo, str(target_path))

        bundle_sha = read_head_sha(bundle_path)
        bundle_yaml = load_bundle_yaml(bundle_path)

        logger.info(
            f"[{cfg.job_id}] Bundle: {bundle_yaml.name} @ {bundle_sha[:12]}"
        )

        # Phase 2: S3 artifact download
        s3 = build_s3_client_from_env()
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

        # Load + run capabilities setup
        # Resolve runtime values with fallback and fail-fast if either is missing.
        cfg.trenni_api_url = _resolve_trenni_api_url(cfg)
        cfg.pod_id = _resolve_pod_id(cfg)
        cfg.pod_token = (cfg.pod_token or os.environ.get("POD_TOKEN", "")).strip()
        if not cfg.pod_id:
            raise RuntimeError(
                "POD_ID is required in Phase 1+ coordinator mode. "
                "Provide POD_ID or run inside '<pod_id>-coordinator' hostname context."
            )
        if not cfg.pod_token:
            raise RuntimeError(
                "POD_TOKEN is required in Phase 1+ coordinator mode. "
                "Trenni issues this token at pod creation; missing it means "
                "the Coordinator was not launched by Trenni."
            )

        cap_names = bundle_yaml.environment.capabilities
        if cap_names:
            caps = load_capabilities(bundle_path, cap_names)
            run_capability_setup(
                caps,
                job_id=cfg.job_id,
                trenni_url=cfg.trenni_api_url,
                pod_token=cfg.pod_token,
            )

        # ----------------------------------------------------------------
        # BIND socket BEFORE starting Agent (avoid race condition)
        # ----------------------------------------------------------------
        logger.info(f"[{cfg.job_id}] BIND: creating socket at {socket_path}")
        server = bind_socket(socket_path)

        # ----------------------------------------------------------------
        # START Agent container via Trenni API
        # ----------------------------------------------------------------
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

        # ----------------------------------------------------------------
        # WAIT for Agent completion on pre-bound socket
        # ----------------------------------------------------------------
        logger.info(f"[{cfg.job_id}] WAIT: accepting Agent connection on {socket_path}")
        result = accept_agent_result(
            server,
            socket_path,
            timeout_seconds=cfg.job_timeout_seconds + 300,
        )

        # ----------------------------------------------------------------
        # FINALIZE (runtime/finalize layer — failures count toward Job terminal state)
        # ----------------------------------------------------------------
        logger.info(f"[{cfg.job_id}] FINALIZE: capability finalize + git push")

        if caps:
            run_capability_finalize(caps, job_id=cfg.job_id)

        # Phase 2: S3 artifact upload for changed artifacts
        if s3 and artifacts_path.exists():
            new_artifacts = load_artifacts_yaml(artifacts_path)
            changed = diff_artifacts(old_artifacts, new_artifacts)
            artifacts_vol = Path("/volumes/artifacts")
            for name in changed:
                entry = new_artifacts.artifacts[name]
                local = artifacts_vol / name
                try:
                    s3.upload(local, entry.s3_uri, expected_hash=entry.content_hash)
                except Exception as exc:
                    logger.warning(f"S3 upload failed for {name!r}: {exc}")

        git_push(bundle_path, cfg.bundle_repo, branch="main")
        git_push(target_path, cfg.target_repo, branch="main")

        if result.success:
            emitter.emit("runtime.job.completed", {
                "job_id": cfg.job_id,
                "task_id": cfg.task_id,
                "bundle_sha": bundle_sha,
                "summary": result.summary,
                "git_ref": result.git_ref,
                "published_refs": _build_published_refs(bundle_sha, result.git_ref),
            })
            runtime_completed = True
            logger.success(f"[{cfg.job_id}] runtime.job.completed emitted")
        else:
            emitter.emit("runtime.job.failed", {
                "job_id": cfg.job_id,
                "task_id": cfg.task_id,
                "bundle_sha": bundle_sha,
                "error": result.error,
            })
            logger.error(f"[{cfg.job_id}] runtime.job.failed: {result.error}")
            sys.exit(1)

        # ----------------------------------------------------------------
        # POST-SUCCESS soft phase (Phase 2 — observation analyzers)
        # Failures here do NOT change Job terminal state.
        # ----------------------------------------------------------------
        if runtime_completed:
            _run_post_success(cfg, bundle_path, bundle_yaml, bundle_sha, emitter)

    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"[{cfg.job_id}] Coordinator error: {exc}\n{tb}")
        if not runtime_completed:
            emitter.emit("runtime.job.failed", {
                "job_id": cfg.job_id,
                "task_id": cfg.task_id,
                "bundle_sha": read_head_sha(bundle_path) if bundle_path.exists() else "",
                "error": str(exc),
                "traceback": tb,
            })
        sys.exit(1)
    finally:
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
            try:
                os.unlink(socket_path)
            except FileNotFoundError:
                pass
        emitter.close()


def _build_agent_env(cfg: CoordinatorConfig, bundle_sha: str) -> dict[str, str]:
    """Build env dict for the Agent container."""
    env: dict[str, str] = {
        "BUNDLE_PATH": cfg.bundle_volume,
        "TARGET_PATH": cfg.target_volume,
        "COMMS_SOCKET": str(Path(cfg.comms_volume) / "agent.sock"),
        "RUNNER_BUNDLE_PATH": cfg.bundle_volume,
        "RUNNER_TARGET_PATH": cfg.target_volume,
        "RUNNER_COMMS_SOCKET": str(Path(cfg.comms_volume) / "agent.sock"),
        "RUNNER_PASLOE_URL": cfg.pasloe_url,
        "RUNNER_JOB_TIMEOUT_SECONDS": str(cfg.job_timeout_seconds),
        "JOB_ID": cfg.job_id,
        "TASK_ID": cfg.task_id,
        "ROLE": cfg.role,
        "GOAL": cfg.goal,
        "PASLOE_URL": cfg.pasloe_url,
    }
    # Pass through API key if set
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def _build_published_refs(bundle_sha: str, git_ref: str) -> list[dict[str, str]]:
    refs = []
    if bundle_sha:
        refs.append({"name": "bundle_sha", "uri": f"git+bundle@{bundle_sha}"})
    if git_ref:
        refs.append({"name": "target_commit", "uri": f"git+target@{git_ref}"})
    return refs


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
    observation.<analyzer_name> events. Failures here are soft — they do not
    change the Job's terminal state.
    """
    from yoitsu_contracts.client import PasloeClient
    from yoitsu_contracts.events import EventTypes

    STAGE_TIMEOUT = 300  # total budget for observation phase, seconds
    ANALYZER_TIMEOUT = 60  # per-analyzer timeout

    # Diagnostic events that should NOT count as "already done" (failed analyzers should retry)
    _OBSERVATION_DIAGNOSTICS = frozenset({
        "observation.analyzer_failed",
        "observation.stage_timeout",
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
    client = PasloeClient(cfg.pasloe_url, source_id=f"coordinator-{cfg.job_id[:8]}")
    try:
        events = client.get_all_job_events(cfg.job_id) if cfg.pasloe_url else []
    except Exception as exc:
        logger.warning(f"[{cfg.job_id}] Could not fetch job events for analyzers: {exc}")
        events = []
    finally:
        client.close()

    # Build idempotency set from already-emitted observation events in the job's history
    # Exclude diagnostic events (analyzer_failed, stage_timeout) — failed analyzers should retry
    already_done: set[str] = {
        e["data"]["analyzer_name"]
        for e in events
        if e.get("type", "").startswith("observation.")
        and e.get("type") not in _OBSERVATION_DIAGNOSTICS
        and isinstance(e.get("data"), dict)
        and e["data"].get("analyzer_name")
    }

    import time as _time
    stage_deadline = _time.monotonic() + STAGE_TIMEOUT

    for analyzer_file in analyzer_files:
        if _time.monotonic() >= stage_deadline:
            logger.warning(f"[{cfg.job_id}] Observation stage timeout reached")
            emitter.emit(EventTypes.OBSERVATION_STAGE_TIMEOUT, {
                "job_id": cfg.job_id,
                "bundle_sha": bundle_sha,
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
            emitter.emit(f"observation.{analyzer_name}", {
                "job_id": cfg.job_id,
                "analyzer_name": analyzer_name,
                "bundle_sha": bundle_sha,
                **payload,
            })
            logger.info(f"[{cfg.job_id}] Analyzer {analyzer_name!r} emitted observation")

        except TimeoutError:
            logger.warning(f"[{cfg.job_id}] Analyzer {analyzer_name!r} timed out")
            emitter.emit(EventTypes.OBSERVATION_ANALYZER_FAILED, {
                "job_id": cfg.job_id,
                "analyzer_name": analyzer_name,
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
            emitter.emit(EventTypes.OBSERVATION_ANALYZER_FAILED, {
                "job_id": cfg.job_id,
                "analyzer_name": analyzer_name,
                "error": str(exc),
                "traceback": tb[:2000],
            })


if __name__ == "__main__":
    main()

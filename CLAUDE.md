# Yoitsu-v2 — Codebase Guide

## Package management

uv workspace. All commands run from the repo root with `uv run`.

```bash
uv sync           # install / sync all workspace members
uv run pytest     # run all tests (see pytest.ini)
```

## Component structure

| Directory | Role |
|---|---|
| `contracts/` | Shared types: `CapabilityContext`, `RunnerConfig`, events, `PasloeClient`. Imported by all other components. |
| `pasloe/` | Event store service. FastAPI + SQLite. Source of truth for all events. |
| `trenni/` | Scheduler / orchestrator. Three layers: `ControlPlane` (I/O) → `Orchestrator` (state/business logic) → `JobManager` (Podman). |
| `coordinator/` | Per-job supervisor. Runs inside a Pod. Loads bundle, runs capabilities, launches agent container, emits events to Pasloe. |
| `runner/` | Agent loop. Runs inside the agent container. LLM ↔ tools ↔ workspace git. |
| `monitor/` | WebSocket event log fan-out (read-only). |
| `factorio-bundle/` | Bundle implementation (gitignored). Capabilities: `git.py` (workspace clone/push), `factorio_server.py` (sidecar). |

## Key concepts

- **Bundle**: read-only config loaded by coordinator at startup. Contains `bundle.yaml`, capabilities, prompts, roles. Never mutated by coordinator.
- **Workspace**: the writable directory the agent operates in. Cloned and pushed by the `git` capability, not by coordinator.
- **Capability**: bundle-defined plugin (`setup` + `finalize`). Returns `CapabilityResult` with events for coordinator to emit.
- **Event names**: `<component>.<noun>.<verb>` — e.g. `coordinator.job.completed`, `orchestrator.task.created`.

## Running tests

```bash
uv run pytest                          # all components
uv run pytest contracts/tests          # single component
uv run pytest trenni/tests -x -q      # stop on first failure, quiet
```

Each component's `pyproject.toml` has `[tool.pytest.ini_options] pythonpath = ["src"]`.
Root `conftest.py` also injects all `*/src` paths for cross-component imports.

## Smoke tests

```bash
bash scripts/smoke-factorio.sh            # basic job smoke
bash scripts/smoke-factorio-evolution.sh  # evolution pipeline (implementer+worker)
```

Smoke scripts require a running Pasloe + Trenni (see `deploy/`). Set `GITHUB_TOKEN` for HTTPS git auth.

## Environment

- Python 3.14 (see `.python-version`)
- `RUNNER_WORKSPACE_PATH` — volume mount for agent workspace (`/volumes/workspace`)
- `RUNNER_BUNDLE_PATH` — volume mount for bundle (`/volumes/bundle`, read-only)
- `TRENNI_PASLOE_URL`, `TRENNI_COORDINATOR_IMAGE`, `TRENNI_AGENT_IMAGE` — Trenni config

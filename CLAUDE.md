# Yoitsu-v2 — Codebase Guide

## Package management

uv workspace. All commands run from the repo root with `uv run`.

```bash
uv sync           # install / sync all workspace members
uv run pytest     # run all tests
```

## Component structure

| Directory | Role |
|---|---|
| `contracts/` | Shared types (events, capability contract, configs). Imported by all components. |
| `pasloe/` | Event store service. FastAPI + PostgreSQL. |
| `trenni/` | Scheduler / orchestrator. Three layers: `ControlPlane` → `Orchestrator` → `Supervisor`. |
| `coordinator/` | Per-job supervisor. Runs inside a Pod. Loads bundle, runs capabilities, launches agent. |
| `runner/` | Agent loop. Runs inside the agent container. LLM ↔ tools ↔ workspace git. |
| `monitor/` | SSE event log viewer (read-only). |
| `ingress/` | GitHub webhook receiver → forwards to Pasloe. |
| `factorio-bundle/` | Example bundle. Capabilities: `git.py`, `factorio_server.py`. |
| `deploy/` | systemd service files + env templates. |

## Key concepts

- **Bundle**: read-only config loaded by coordinator at startup. Contains `bundle.yaml`, capabilities, prompts, roles. Never mutated by coordinator.
- **Workspace**: the writable directory the agent operates in. Cloned and pushed by the `git` capability, not by coordinator.
- **Capability**: bundle-defined plugin (`setup` + `finalize`). Returns `CapabilityResult` with events for coordinator to emit.
- **Event names**: `<source>.<type>.<verb>` — e.g. `coordinator.job.completed`, `orchestrator.task.created`.

## Running tests

```bash
uv run pytest                          # all components
uv run pytest contracts/tests          # single component
uv run pytest trenni/tests -x -q      # stop on first failure, quiet
```

## Smoke tests

```bash
bash scripts/smoke-factorio.sh            # basic job smoke
bash scripts/smoke-factorio-evolution.sh  # evolution pipeline (implementer+worker)
```

Smoke scripts require a running Pasloe + Trenni. Set `GITHUB_TOKEN` for HTTPS git auth.

## Running services

1. **Pasloe**: see `deploy/README.md`
2. **Trenni**: see `docs/design/trenni-host-deploy.md` (host deployment)
3. **Ingress**: standalone FastAPI app, requires `GITHUB_WEBHOOK_SECRET` + `PASLOE_URL` + Pasloe source registration or push-key env
4. **Monitor**: standalone FastAPI app with SSE stream at `/stream`

## Environment

- Python 3.14 (see `.python-version`)
- Container volume mounts: `/volumes/bundle` (ro), `/volumes/target` (rw), `/volumes/comms` (rw)
- Trenni config env: `TRENNI_PASLOE_URL`, `TRENNI_COORDINATOR_IMAGE`, `TRENNI_AGENT_IMAGE`

## Documentation

- `docs/README.md` — index of all design documents
- `docs/design/` — current design contracts
- `docs/reports/` — historical alignment reports
- `redesign.md` — historical draft, not authoritative

## 基础设施改动筛子

新增或修改基础设施层（trenni / pasloe / coordinator / runner 骨架、事件契约、pod runtime）时，改动至少要满足下面三条之一，否则不优先推进：

1. **扩大演化空间**：让 bundle / 语义层能表达之前表达不了的东西。
2. **增强因果归因**：让事件流更能解释"为什么这次结果是这样"。
3. **提高测量可信度**：让同一任务前后比较更可重建、更可验证。

语义层（bundle、prompt、role、capability、observation）不受此约束——语义层的变动本身就是演化。

# Yoitsu-v2 — Agent Instructions

This is a uv workspace monorepo. Read CLAUDE.md first for structure and concepts.

## Before touching code

1. Run `uv run pytest -x -q` to confirm baseline green.
2. Identify which component owns the change (contracts / trenni / coordinator / runner / pasloe).
3. Check `TODO.md` for known deferred work — don't accidentally implement a deferred item mid-task.

## Contracts are shared — change carefully

`contracts/` is imported by all other components. A field rename or type change breaks everything downstream. When modifying `CapabilityContext`, `RunnerConfig`, or event schemas, update all call sites in the same commit.

## Bundle vs workspace

- **Bundle** (`bundle_path`, env `RUNNER_BUNDLE_PATH`): read-only. Coordinator clones it to read `bundle.yaml` and load capability modules. Do not push from coordinator.
- **Workspace** (`workspace_path`, env `RUNNER_WORKSPACE_PATH`): the writable tree the agent modifies. Managed by the `git` capability (`factorio-bundle/capabilities/git.py`), not coordinator core.

## Capability contract

Capabilities live in `bundle/capabilities/<name>.py`. They must expose:

```python
def setup(ctx: CapabilityContext) -> CapabilityResult: ...
def finalize(ctx: CapabilityContext) -> CapabilityResult: ...
```

Only emit event types `coordinator.capability.completed` or `coordinator.capability.failed`. Encode sub-semantics in `data.name`.

## Event naming

`<source>.<type>.<step>` — e.g. `orchestrator.task.created`, `coordinator.job.completed`, `supervisor.job.launched`. See `docs/design/event-taxonomy.md` for the full taxonomy.

## Testing

```bash
uv run pytest -x -q                    # fast feedback loop
uv run pytest trenni/tests -x -q      # component-scoped
```

Tests use lightweight fakes (`_FakeSupervisor` / legacy `_FakeJobManager`, `_FakePasloeClient`), not heavy mocks. Keep that pattern. Trenni tests use `pythonpath = ["src"]` per `trenni/pyproject.toml`.

## Trenni architecture

Three layers — don't cross boundaries:

- `ControlPlane`: owns all Pasloe I/O (poll, append, rebuild). Calls the other layers.
- `Orchestrator`: pure business logic + state. No HTTP. Queues emissions via `_pending_emissions`.
- `Supervisor`: Podman/runtime adapter calls only.

After each `Orchestrator` call, `ControlPlane` drains `_pending_emissions` and writes to Pasloe.

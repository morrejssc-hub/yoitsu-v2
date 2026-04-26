# Factorio Iron Line Smoke Report 2026-04-25

**Status**: passed after bundle fixes

This report records the normal-service smoke sequence for a minimal
`iron-ore -> iron-plate` Factorio task. The purpose was not to manually solve
the game task, but to confirm that the worker can use the Factorio bundle
without unnecessary exploration and that the game world advances naturally.

Times below use the local Alaska work session date, 2026-04-25. Pasloe event
timestamps are UTC on 2026-04-26.

## Scope

- Service path: normal Yoitsu-v2 Pasloe/Trenni deployment, not the isolated
  smoke harness.
- Before each clean smoke, Pasloe history was cleared with
  `./scripts/deploy-quadlet.sh --clear-pasloe`.
- Bundle repo: `morrejssc-hub/factorio-bundle`.
- Task family: build a minimal stone-furnace iron plate line, then verify
  output through bundle scripts.

## Result

Final smoke passed:

| Field | Value |
|---|---|
| task_id | `smoke-factorio-iron-line-autopause-20260425-1950` |
| job_id | `3e7a5184-1719-5fb0-a659-f463228ecd07` |
| bundle_sha | `d320c2a1ba1b858a2f372f75ad625408c869f168` |
| task terminal | `orchestrator.task.completed` |
| job terminal | `agent.job.completed`, `coordinator.job.completed` |
| LLM turns | 4 |
| tool calls | 3 |
| produced item | `iron-plate x10` |

The worker used:

1. `python3 /volumes/bundle/scripts/rcon_run.py build_iron_plate_line.lua`
2. `sleep 5`
3. `python3 /volumes/bundle/scripts/rcon_run.py query_iron_plate_line.lua`

The final verification reported `game_tick: 49505`, `total_iron_plates: 10`,
and the stone furnace output inventory contained `iron-plate x10`. The worker
did not query or create player/character state, did not use host process state,
and did not modify `crafting_progress` or output inventory.

## Failure Sequence

### 1. Prompt-only fix reduced exploration but did not solve the task

Initial normal-service smoke:

| Field | Value |
|---|---|
| task_id | `smoke-factorio-iron-line-promptfix-20260425-1928` |
| job_id | `6ebef3c6-2974-547c-b4d1-f3ecf5857adf` |
| bundle_sha | `051588ab7d0b0e39f086d4dc8fc8ca792d246352` |
| terminal summary | `Iteration limit reached.` |

This run showed the prompt change was directionally useful:

- no repeated player/character exploration;
- no host `podman`/`curl` probing for game state;
- used bundle prompt content from the requested bundle ref.

But it still failed semantically:

- the worker guessed Factorio inventory APIs and indexes repeatedly;
- it did not reliably use `query_iron_plate_line.lua`;
- `rcon_run.py` encoded non-ASCII Lua comments as `\uXXXX`, which Factorio Lua
  rejected as an invalid escape sequence;
- the job reached the iteration limit.

### 2. Branch-only bundle refs are not usable by the current normal service

Follow-up task:

| Field | Value |
|---|---|
| task_id | `smoke-factorio-iron-line-scriptfix-20260425-1939` |
| job_id | `b3004ab3-0ef0-5d52-9e0d-0299407008fa` |
| requested ref | `4d162cb4350e7df7b0120f3cb64df6ee9f2e48e4` |
| terminal | `coordinator.job.failed` |

Coordinator cloned `main` and then tried to checkout the supplied commit SHA.
Because that SHA existed only on the test branch and was not reachable from
`main`, checkout failed:

```text
fatal: unable to read tree (4d162cb4350e7df7b0120f3cb64df6ee9f2e48e4)
```

Operational conclusion: for normal-service smoke, either the bundle commit must
be reachable from `main`, or coordinator needs explicit support for fetching an
arbitrary branch/ref before checkout. For this run, the practical path was PR
merge to `main`.

### 3. Script path fixed, but Factorio did not advance naturally

After PR #12 merged, another normal-service smoke ran against:

| Field | Value |
|---|---|
| task_id | `smoke-factorio-iron-line-main-20260425-1943` |
| job_id | `163693a5-2fc0-5b28-850b-74d4315fbc75` |
| bundle_sha | `f4097ee742514b04f528147104a389e45c19ba3a` |
| terminal | `agent.job.completed`, `coordinator.job.completed` |

This was system-terminal successful but semantically dirty. The worker used the
new build and query scripts, but the game tick barely advanced with no players
connected. It eventually produced `iron-plate x1` by directly setting
`crafting_progress = 1.0`. That proved the line state was close, but it was not
a valid natural-production smoke.

Root cause: `factorio_server.py` still wrote server settings with
`"auto_pause": true`, so the headless server did not advance normally without
players.

This run also exposed stale script assumptions:

- `query_tick.lua` used `game.tick_paused_value`, unavailable in the current
  Factorio runtime.
- `query_all.lua` used the same obsolete field.

## Bundle Changes

### PR #12: prompt and RCON script path

Merged commit: `f4097ee742514b04f528147104a389e45c19ba3a`

Changes:

- tightened `prompts/worker.md` around script-first operation and tool budget;
- added `scripts/rcon_run.py` so bundle Lua scripts can be executed through
  RCON without `require("scripts...")`;
- added `scripts/build_iron_plate_line.lua`;
- made `scripts/query_iron_plate_line.lua` tolerate Factorio 2.x inventory
  behavior by falling back to verified stone-furnace indexes.

Validation:

- `python3 -m py_compile scripts/rcon_run.py`
- `git diff --check`

### PR #13: no-player tick advancement

Merged commit: `d320c2a1ba1b858a2f372f75ad625408c869f168`

Changes:

- set Factorio server `"auto_pause": false`;
- changed `query_tick.lua` to return `game.tick`;
- changed `query_all.lua` to use `game.tick_paused or false`;
- updated script docs to remove `game.tick_paused_value`.

Validation:

- `UV_CACHE_DIR=/tmp/uv-cache uv run pytest coordinator/tests/test_factorio_server_capability.py::test_write_server_settings_disables_public_auth`

The full `coordinator/tests/test_factorio_server_capability.py` file still had
pre-existing failures for removed helper functions
`_ensure_simulation_advances` and `_read_game_tick`; those failures were not
introduced by this smoke fix.

## Parent Repo Change

Parent repo commit:

```text
1b1786b Test Factorio server no-player advancement setting
```

This adds a test assertion that the Factorio server settings keep
`auto_pause` disabled.

## Agent Loop Observations

The final passing task showed the desired behavior:

- 4 LLM turns, 3 tool calls.
- Used `build_iron_plate_line.lua` instead of hand-written Factorio inventory
  API.
- Waited once and verified once.
- Did not explore player/character state.
- Did not use host process state as game-state evidence.
- Did not mutate production progress or output inventory directly.

The earlier failed/dirty runs show why prompt alone is not enough:

- If a known action is required, provide it as a script/capability, not only as
  prose.
- The worker should not be expected to infer Factorio runtime API differences
  during a smoke task.
- Headless progression belongs in `factorio_server` setup, not in ad hoc worker
  recovery attempts.

## Remaining Notes

1. Normal-service smoke with branch-only bundle commits is currently awkward.
   Coordinator clones `main` before checkout, so branch-only SHAs are not
   reachable unless merged or explicitly fetched.
2. `factorio-bundle` should continue moving toward script/capability primitives
   for common tasks. The successful path here is exactly that: action script,
   wait, query script.
3. The report evidence is semantic task evidence, not an audit-suite promotion
   decision. A later audit can use `d320c2a1ba1b858a2f372f75ad625408c869f168`
   as the improved bundle baseline if desired.

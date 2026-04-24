# 历史方案：任务环境指纹入事件

**状态**: ✅ Implemented（已归档）
**归档日期**: 2026-04-23
**日期**: 2026-04-23
**来源**: `docs/gptpro/` 评估（02-§6, 03-§3, 04 第四阶段）
**依赖**: `docs/design/artifact-reference-model.md`

## 实施状态（归档时确认）

- Phase 1: `TaskEnvRef` 模型 → `contracts/src/yoitsu_contracts/events.py` ✅
- Phase 2: orchestrator 合成 `task_env_ref` → `trenni/src/trenni/orchestrator.py` ✅
- Phase 3: bundle.yaml `task_environment` loader → `trenni/src/trenni/control_plane.py` ✅
- Phase 4: `TaskState.task_env_ref` + checkpoint 序列化 → `trenni/src/trenni/state.py` ✅
- Phase 5: factorio-bundle 填 baseline env ✅
- Phase 6: smoke / 单元测试 → `trenni/tests/test_task_env_ref.py` ✅
- Phase 7: 事件契约文档更新 ✅

> **注意**：本文档为历史提案，当前实现以代码为准。如需调整 `task_env_ref` 语义，请另开新提案。
---

## 1. 动机

当前 `orchestrator.task.created.data` 只记录 `bundle_url / bundle_sha / goal`。
这意味着同一 Factorio 任务在以下情况下**实际不可重建**：

- save 文件换了
- mods 列表改了
- Factorio 版本升了
- scenario / map seed 变了
- 验收脚本改了但 bundle sha 未变（验收不在 bundle 内时）
- 预算（时间 / 步数）在 trigger 里隐式变化

这直接阻碍 "这次演化是否更好了" 的比较——也阻碍 `current-invariants` 里"基础设施三原则之测量可信度"。

## 2. 范围

只解决 Factorio 任务宇宙，**不泛化**成普适 benchmark schema。其它 bundle 按需复用字段。

## 3. 设计

### 3.1 新增字段：`task_env_ref`

`orchestrator.task.created.data` 里新增可选字段 `task_env_ref`，结构如下（全部可选，取决于 bundle 语义）：

```json
{
  "task_env_ref": {
    "save_ref": { /* blob_ref */ },
    "mods_ref": { /* blob_ref 或 git_ref */ },
    "factorio_version": "1.1.110",
    "scenario": "freeplay",
    "map_seed": "1234567890",
    "acceptance_ref": { /* git_ref，指向验收脚本 commit */ },
    "budget": { "wall_seconds": 3600, "ticks": 216000 }
  }
}
```

所有 `*_ref` 遵循 `docs/design/artifact-reference-model.md`。

### 3.2 数据来源

两个来源，按优先级：

1. **trigger payload**：`trigger.manual.received.data.task_env` 显式传入，最高优先级。
2. **bundle.yaml**：新增 `task_environment:` 段，作为 bundle 默认。

示例 `bundle.yaml`：

```yaml
task_environment:
  save:
    uri: s3://yoitsu/saves/baseline-v3.zip
    digest: sha256:ab12...
    size: 8421376
  factorio_version: "1.1.110"
  scenario: freeplay
  map_seed: "1234567890"
  acceptance:
    repo: https://github.com/org/factorio-bundle
    path: tests/acceptance.lua
  budget:
    wall_seconds: 3600
```

trigger 覆盖 bundle，在 `orchestrator.task.created` 时合成最终 `task_env_ref` 入 payload。

### 3.3 继承

`spawn_job` 产生的子 job **不重新计算** `task_env_ref`——属于 task 级别，沿用 task 创建时的值。实现方式：不放进 `JobState`，在需要时从 `TaskState` 读。

### 3.4 非目标

- 不做 env 合法性校验（mods 是否真的可加载 / save 是否真的能打开）——这是 capability 的运行时问题。
- 不做 env 自动采集（Factorio 版本自动探测等）——bundle 作者显式声明。
- 不做 env 的独立 detail 表——依然走 `detail_tasks`。

## 4. 实施 phases

| Phase | 内容 | 文件 |
|---|---|---|
| 1 | `contracts` 里加 `TaskEnvRef` dataclass / TypedDict，暂只当 schema 文档 | `contracts/src/yoitsu_contracts/events.py`（或新 `task_env.py`） |
| 2 | `orchestrator.py` 读 trigger payload 的 `task_env`，合成到 `orchestrator.task.created.data.task_env_ref` | `trenni/src/trenni/orchestrator.py` 约 L576-L616 |
| 3 | `bundle.yaml` loader 里加 `task_environment` 段读取（在 coordinator 或 bundle 预加载处）；trigger 未显式传时用它 | `coordinator/` bundle 加载点 + `scripts/yoitsu.py` |
| 4 | `TaskState.task_env_ref` 字段；`apply()` 从 `orchestrator.task.created.data.task_env_ref` 填入；checkpoint `serialize/deserialize` 带上 | `trenni/src/trenni/state.py` + `orchestrator.py` apply 分支 |
| 5 | `factorio-bundle/bundle.yaml` 填一份真实 baseline env | `factorio-bundle/bundle.yaml` |
| 6 | smoke test 验证：trigger 不传 env → 从 bundle.yaml 生效；trigger 传 env → 覆盖 bundle | `scripts/smoke-factorio.sh` / 新测试 |
| 7 | 事件契约更新 | `docs/design/event-taxonomy.md` `orchestrator.task.created` 行补 `task_env_ref` 可选字段 |

## 5. 验收

- `orchestrator.task.created.data` 中存在 `task_env_ref`（至少 `save_ref` + `factorio_version`）
- 重启 Trenni 后，通过 checkpoint 恢复的 `TaskState` 保留 `task_env_ref`
- 两次同 bundle、同 save、同 version 的运行，`task_env_ref.digest` 一致
- bundle.yaml 修改 save digest 后，新 task 的 `task_env_ref` 反映变化

## 6. 风险

- 旧 task（事件流里没有 `task_env_ref`）在比较时应显式忽略，不要把 `None` 当成 "空 env" 误判为相同。
- `blob_ref.digest` 需要 trigger 侧 / bundle loader 侧能算出——初期可容忍手填；后续加 pre-compute 工具。

## 7. 不做

- 不在本计划里实现 epoch / audit suite / promotion rule（见 `TODO.md`）。
- 不在本计划里改存量 `bundle_sha` → `bundle_ref` 的 schema（见 artifact-reference-model.md §6）。

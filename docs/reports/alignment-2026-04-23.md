# 文档对齐记录

**日期**: 2026-04-23
**类型**: Report
**范围**: `docs/`、`redesign.md`、事件契约、Trenni/Runner/Pasloe 小幅实现修正

> 本文是对齐报告，不是当前设计契约。当前契约见 `../README.md` 和 `../design/`。

## 结论

本次对齐采用以下原则：

- 已经由代码、测试和运行路径共同验证的实现，作为当前事实写回文档。
- 文档里更合理且实现成本低、风险可控的契约，补到代码。
- 只存在于早期草案且当前没有入口的临时决策，删除或标为 historical。

## 差异与处理

| 差异 | 判断 | 处理 |
|---|---|---|
| `event-taxonomy.md` 仍写 `spawn_task` / `agent.task.requested`，Runner 实际只有 `spawn_job` | `flat-task-model` 的收敛方向更好，且实现中 `agent.task.requested` 没有入口 | 删除 `AGENT_TASK_REQUESTED` / payload 模型 / Orchestrator handler；文档改为 only `spawn_job` |
| ControlPlane 发 `supervisor.container_started/stopped`，违反三段式事件名 | 文档三段式规则更好 | 代码改为 `supervisor.container.started/stopped`，新增事件常量并更新测试 |
| `spawn_job` 文档支持 `condition`，Runner tool schema 没暴露 | 文档更好，Orchestrator 已支持 | Runner `spawn_job` schema 增加 `condition` |
| `pasloe-tool-kind-column.md` 要求 `/tools/stats` 有 `by_kind`，代码没有 | 文档更好 | Pasloe `/tools/stats` 增加 `by_kind` 聚合 |
| `flat-task-model.md` 要求 `detail_tasks.default_exit_role`，代码没有 | 文档更好 | `TaskDetail` 增加 `default_exit_role` 提取与 payload 输出 |
| `trenni-checkpoint.md` 写 `orchestrator.task.watchdog_spawn`，代码是 `orchestrator.task.stall_recovered` | 代码更好，表达恢复动作而不只 spawn | 文档改为 `stall_recovered` + `action` |
| checkpoint 文档写失败事件，代码只 log | 文档更好 | `_write_checkpoint()` 失败时尽力 emit `trenni.checkpoint.failed` |
| ControlPlane lifecycle 文档有 `started`，代码未发 | 文档更好 | `ControlPlane.run()` rebuild/register 后 emit `trenni.control_plane.started` |
| Pasloe analyzer 文档要求改名 `detail_analyzers`，代码/monitor 使用 `detail_observations` | 代码更好，避免破坏 monitor 和现有 API | 文档说明 `coordinator.analyzer.*` 仍路由到 `detail_observations` |
| `coordinator-main-decouple.md` 仍是待办口吻，且含旧事件名 | 代码更好 | 文档标为 historical / mostly implemented，并修正当前事件名 |
| `trenni-layered-architecture.md` 保留旧 `TaskManager` / `JobManager` 模型和全 job 合取终态 | 代码更好 | 重写为 ControlPlane / Orchestrator / Supervisor 当前结构 |
| `phase1-smoke-test-fix-report.md` 是历史排障报告，包含旧事件名 | 保留历史价值，但不应作为契约 | 标为 Historical，并指向当前文档 |
| `redesign.md` 含大量早期设计和临时决策 | 保留背景，不作为当前契约 | 顶部标为 Historical draft，并修正 P5 spawn 推论 |

## 当前权威文档

- `docs/design/event-taxonomy.md`
- `docs/design/flat-task-model.md`
- `docs/design/trenni-checkpoint.md`
- `docs/design/trenni-layered-architecture.md`
- `docs/design/trenni-pod-runtime.md`
- `docs/design/trenni-host-deploy.md`
- `docs/design/github-pr-ingress.md`

## 明确保留的技术债

- `redesign.md` 后文仍保留历史叙述；顶部已声明非当前契约。
- 旧 backlog 文档已删除；仍有效的暂缓项保留在根目录 `TODO.md`。
- Pasloe 当前没有 Alembic；涉及旧数据库 schema 的列新增仍需手工迁移或重建库。
- `trenni.task_manager.validate_bundle()` 是校验工具，不是当前 trigger 路径里的强制远程 bundle loader。

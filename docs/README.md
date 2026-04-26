# Yoitsu-v2 文档索引

**状态**: Active
**日期**: 2026-04-23

`docs/` 按用途分层：

- `architecture-overview.md`: 系统组件关系和数据流全景。
- `design/`: 当前设计契约。实现和测试应优先与这里对齐。
- `reports/`: 历史报告和对齐记录。它们解释某次判断背景，不作为当前契约。

`redesign.md` 保留系统设计背景，但不是当前权威文档。taskplane 已废弃；仍有效的信息已经并入 `design/github-pr-ingress.md` 和根目录 `TODO.md`。

## 架构概览

- [architecture-overview.md](architecture-overview.md): 组件关系图、数据流、设计文档速查。

## 当前设计

- `design/event-taxonomy.md`: 事件命名、payload 归属、Pasloe detail 路由。
- `design/flat-task-model.md`: Task / Job / `spawn_job` / exit role 终态模型。
- `design/trenni-layered-architecture.md`: ControlPlane / Orchestrator / Supervisor 分层。
- `design/trenni-pod-runtime.md`: Pod runtime adapter 与 container primitives。
- `design/trenni-checkpoint.md`: checkpoint、rebuild、watchdog hook。
- `design/trenni-host-deploy.md`: Trenni host 部署模型。
- `design/github-pr-ingress.md`: GitHub PR、webhook ingress、PR resolver 当前边界。
- `design/artifact-reference-model.md`: `git_ref` / `blob_ref` 二元引用契约，外部内容入事件的最小规范。
- `design/factorio-bundle.md`: Factorio bundle 的职责、结构、发布路径、audit 边界和讨论点。

## 当前不变量

快速聚合入口，避免讨论被早期草案带偏：

- **事件权威**：Pasloe 事件流是唯一因果真相；外部系统只承载字节，引用必须不可变。见 `design/event-taxonomy.md §0`。
- **命名**：事件名三段式 `source.type.step`；废弃前缀见 `design/event-taxonomy.md §1` / `§6`。
- **Task/Job**：只允许 `spawn_job`；task 终态由 `default_exit_role` 决定。见 `design/flat-task-model.md`。
- **Trenni 分层**：ControlPlane / Orchestrator / Supervisor 边界不合并。见 `design/trenni-layered-architecture.md`。
- **Pod 模型**：Job = Pod；Coordinator 是 Pod 内唯一动态拉起 container 的角色。见 `design/trenni-pod-runtime.md`。
- **Observation**：`coordinator.analyzer.*` 属软阶段，不反转 job 终态，路由到 `detail_observations` 表。见 `design/event-taxonomy.md §5`。
- **Checkpoint**：加速恢复点，不是新的事实源。见 `design/trenni-checkpoint.md`。
- **基础设施筛子**：改动必须扩大演化空间 / 增强因果归因 / 提高测量可信度三者之一。见 `/CLAUDE.md`。
- **暂缓项**：根目录 `TODO.md`；不作为当前契约。

## 报告

- `reports/alignment-2026-04-23.md`: 文档/代码对齐记录。
- `reports/phase1-smoke-test-fix-report.md`: Phase 1 smoke test 排障报告。
- `reports/factorio-iron-line-smoke-2026-04-25.md`: Factorio 最小铁板生产线 normal-service smoke 报告。

## 草案提案

`proposals/` 下的文档是待评估输入，不是当前契约：

- `proposals/2026-04-24-git-forge-gitea-support.md`: GitHub + 本机 Gitea 多来源支持草案。
- `proposals/2026-04-24-lck-slow-audit-search.md`: 慢 audit 环境下的 LCK 搜索组织草案。

## 已删除或吸收

- `coordinator-main-decouple.md`: 内容已经落到当前 Coordinator / Trenni 分层实现和事件契约。
- `pasloe-tool-kind-column.md`: `detail_tools.kind` 与 `/tools/stats.by_kind` 已并入事件体系文档和代码。
- `runner-loop-improvements.md`: Runner loop 现状由代码、测试和事件体系文档覆盖。
- `trenni-event-work-items.md`: 旧 backlog 已过期；仍有效的暂缓项移到根目录 `TODO.md`。
- `taskplane-tasks/`: taskplane 不再维护，GitHub PR/Ingress 相关有效内容已融合。

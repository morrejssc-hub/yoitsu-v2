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

## 报告

- `reports/alignment-2026-04-23.md`: 文档/代码对齐记录。
- `reports/phase1-smoke-test-fix-report.md`: Phase 1 smoke test 排障报告。

## 已删除或吸收

- `coordinator-main-decouple.md`: 内容已经落到当前 Coordinator / Trenni 分层实现和事件契约。
- `pasloe-tool-kind-column.md`: `detail_tools.kind` 与 `/tools/stats.by_kind` 已并入事件体系文档和代码。
- `runner-loop-improvements.md`: Runner loop 现状由代码、测试和事件体系文档覆盖。
- `trenni-event-work-items.md`: 旧 backlog 已过期；仍有效的暂缓项移到根目录 `TODO.md`。
- `taskplane-tasks/`: taskplane 不再维护，GitHub PR/Ingress 相关有效内容已融合。

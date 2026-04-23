# Yoitsu-v2

事件驱动的异步 agent 编排系统。外部 trigger → Task → Job DAG → Agent 执行 → PR 发布，全链路由事件流串联。

## 架构概览

```
trigger / webhook → ingress → pasloe (event store)
                                 ↑
trenni (scheduler) ──────────────┘
  │
  └─ supervisor creates Pod per job
       │
       └─ coordinator (Pod 内)
            ├─ load bundle, run capabilities
            ├─ start runner (agent container)
            └─ finalize, emit events
```

7 个组件职责见 `docs/architecture-overview.md`，设计契约见 `docs/design/`。

## 快速开始

```bash
# 1. 同步依赖
uv sync

# 2. 运行测试
uv run pytest

# 3. 冒烟测试（需要 Pasloe + Trenni 运行中）
bash scripts/smoke-factorio.sh
```

## 目录

| 目录 | 职责 |
|---|---|
| `contracts/` | 共享类型（事件、能力契约、配置） |
| `pasloe/` | 事件存储服务 |
| `trenni/` | 调度器 / 编排器 |
| `coordinator/` | 每个 Job 的 Pod 内主管 |
| `runner/` | Agent 循环（LLM ↔ 工具） |
| `monitor/` | SSE 事件流查看器 |
| `ingress/` | GitHub webhook 接收器 |
| `deploy/` | systemd 服务文件 + env 模板 |
| `docs/` | 设计文档与报告 |
| `factorio-bundle/` | 示例 bundle |

## 文档索引

- [docs/README.md](docs/README.md) — 设计文档索引
- [docs/architecture-overview.md](docs/architecture-overview.md) — 系统架构全景
- [redesign.md](redesign.md) — 历史草案（非权威）

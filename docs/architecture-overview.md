# 系统架构概览

Yoitsu-v2 是一个事件驱动的异步 agent 编排系统。所有事实通过 Pasloe 事件流传递，组件之间无直接 RPC。

## 组件关系

```
 ┌──────────┐     ┌──────────┐     ┌─────────────────┐
 │ trigger   │────→│ ingress  │────→│                 │
 │ (manual/  │     │ (GitHub  │     │                 │
 │  script)  │     │ webhook) │     │                 │
 └──────────┘     └──────────┘     │                 │
                                    │    Pasloe       │
 ┌──────────┐     ┌──────────┐     │  (event store)  │
 │ trenni   │←────│ monitor  │←────│                 │
 │(scheduler)│    │ (SSE UI) │     │                 │
 └──────────┘     └──────────┘     │                 │
       │                           │                 │
       │ creates Pod               └────────┬────────┘
       ↓                                    │
 ┌──────────────────┐                       │
 │ coordinator      │  events               │
 │ (inside Pod)     │───────────────────────┘
 │ ├─ capabilities  │
 │ ├─ runner        │
 │ └─ finalize      │
 └──────────────────┘
```

## 组件职责

### contracts

共享类型库。定义事件常量、Payload 模型、Capability 契约、配置类。所有组件都依赖它。

### pasloe

事件存储服务。FastAPI + PostgreSQL。提供 append、poll、查询、domain detail 表路由。是系统的事实来源。

### trenni

调度 / 编排器。三层结构：
- **ControlPlane**: I/O 层，对接 Pasloe，驱动 tick loop
- **Orchestrator**: 状态机，维护 Task/Job 状态，处理 DAG 调度
- **Supervisor**: Pod 创建、Coordinator 启动、container primitives

设计见 `docs/design/trenni-layered-architecture.md`。

### coordinator

每个 Job Pod 内的主管容器。生命周期：
1. PREPARE: clone bundle, run capability setup
2. START: 启动 runner 容器
3. WAIT: 等待 agent 结果
4. FINALIZE: capability finalize, emit 终态事件
5. POST-SUCCESS: 运行 analyzers（软阶段）

### runner

Agent 循环，运行在 Pod 内的工作容器中。LLM → 工具调用 → 结果返回。内置工具：`bash`、`spawn_job`。

### monitor

只读事件查看器。通过 SSE (`/stream`) 实时推送 Pasloe 事件，并代理 Pasloe 查询 API。

### ingress

GitHub webhook 接收器。校验 GitHub 签名后，使用 Pasloe source push key 将原始
payload 转发到 Pasloe `/webhooks/github/{source_id}`；Pasloe 再把符合条件的
merge webhook 写成 canonical `evolution.candidate.produced`。

### deploy

systemd service 文件和 env 模板，用于宿主机部署 Trenni。

## 数据流

1. **Trigger** (手动或 webhook) → Pasloe
2. **Trenni** poll Pasloe → Orchestrator 处理 → 创建 Task/Job
3. **Supervisor** 创建 Pod → 启动 Coordinator
4. **Coordinator** 加载 bundle → 启动 Runner
5. **Runner** 执行 agent loop → 可 `spawn_job` 追加 sibling
6. 各层 emit 事件 → Pasloe → 状态合成 → Task 终态
7. **Monitor** 从 Pasloe 读取事件流 → SSE 推送

## 设计文档

| 文档 | 覆盖范围 |
|---|---|
| [event-taxonomy.md](design/event-taxonomy.md) | 事件命名、Payload、Pasloe 路由 |
| [flat-task-model.md](design/flat-task-model.md) | Task/Job 模型、spawn_job、终态规则 |
| [trenni-layered-architecture.md](design/trenni-layered-architecture.md) | Trenni 三层结构、边界、事件流 |
| [trenni-pod-runtime.md](design/trenni-pod-runtime.md) | Pod / Container 生命周期、API 语义 |
| [trenni-checkpoint.md](design/trenni-checkpoint.md) | Checkpoint 恢复、watchdog |
| [trenni-host-deploy.md](design/trenni-host-deploy.md) | 宿主机部署步骤 |
| [github-pr-ingress.md](design/github-pr-ingress.md) | Branch/PR 流程、webhook ingress |

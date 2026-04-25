# Yoitsu-v2 事件体系

**状态**: Active
**日期**: 2026-04-23
**范围**: 事件命名、payload 归属、Pasloe detail 路由、Trenni / Coordinator / Runner 事件边界

## 0. 事件流的权威边界

事件流是**因果真相**，不要求是**字节载体**。

具体说：

- 所有影响后续决策的事实，必须经由事件流锚定，`Pasloe` 是唯一事实源。
- 但外部系统（Git 远端、对象存储、GitHub PR、Factorio save 仓库）**可以**承载字节内容；事件通过**不可变引用**（commit sha、内容 digest、固定 URI + 版本号）指回。
- 外部内容读取 `latest` 不是合法路径——latest 会漂移，漂移会破坏因果重建。

换句话说：**事件流决定"发生了什么"，外部存储只承载"字节是什么"，两者通过不可变引用绑定。**

artifact 的谱系（lineage）来自事件图，而不是外部存储自己的版本图。详见 `docs/design/artifact-reference-model.md`。

## 1. 命名规则

所有事件必须使用三段式命名：

```text
source.type.step
```

含义：

| 段 | 语义 |
|---|---|
| `source` | 发出事实的组件或逻辑子系统 |
| `type` | 稳定领域对象，使用名词单数 |
| `step` | 该对象上发生的事实，使用过去式或状态词 |

禁止：

- 少于或多于 3 段，如 `supervisor.container_started`
- 把变体塞进事件名，如 `observation.complexity.result`
- 使用已废弃事件：`runtime.job.*`、`agent.stage.*`、`agent.job.spawn_request`、`agent.task.requested`、`capability.*`、`observation.*`

变体统一进入 `data`，例如 analyzer 名称放在 `data.name`。

## 2. Source

| source | 代码位置 | 职责 |
|---|---|---|
| `trigger` | 外部调用方 / `scripts/yoitsu.py` | 外部触发与校验拒绝 |
| `ingress` | `ingress` 服务 | Webhook 输入缓冲 |
| `trenni` | `trenni.control_plane.ControlPlane` | Trenni 进程生命周期、bundle/checkpoint |
| `orchestrator` | `trenni.orchestrator.Orchestrator` | Task 语义、Job DAG、review/stall 恢复 |
| `supervisor` | `trenni.supervisor.Supervisor` + ControlPlane 审计 | Job Pod 与 Pod 内 container 生命周期 |
| `coordinator` | `coordinator.main` 和 capability/analyzer 阶段 | Coordinator 逻辑阶段、capability、analyzer、job 终态 |
| `agent` | `runner.pipeline` | Runner LLM loop、工具调用、spawn job 请求 |

## 3. 当前事件清单

### Trigger / Ingress

| 事件 | 说明 |
|---|---|
| `trigger.manual.received` | 手动触发 |
| `trigger.external.received` | 外部触发 |
| `trigger.validation.rejected` | 触发校验失败 |
| `ingress.github.received` | GitHub webhook 已接收 |

### Trenni / Orchestrator

| 事件 | 说明 |
|---|---|
| `trenni.control_plane.started` | ControlPlane 进程启动并已获得 Trenni source 写入权限 |
| `trenni.control_plane.inited` | 内部 Pasloe sources 已注册/轮转，Coordinator/Runner key 已注入运行环境 |
| `trenni.control_plane.paused` | 暂停 tick loop |
| `trenni.control_plane.resumed` | 恢复 tick loop |
| `trenni.control_plane.terminated` | 正常终止，当前保留契约 |
| `trenni.bundle.rejected` | bundle fail-fast 校验失败 |
| `trenni.checkpoint.written` | checkpoint 快照写入事件流 |
| `trenni.checkpoint.failed` | checkpoint 写入失败诊断 |
| `orchestrator.task.created` | Task 创建。可选携带 `bundle_ref`（固定 bundle checkout ref）和 `task_env_ref`（Factorio 任务环境指纹） |
| `orchestrator.task.completed` | Task 成功终态 |
| `orchestrator.task.failed` | Task 失败终态，当前主要保留给人工/管理路径 |
| `orchestrator.task.pending` | exit role job 失败，Task 进入人工介入状态 |
| `orchestrator.task.stall_recovered` | watchdog 对空转 task 做恢复或诊断 |
| `orchestrator.pr.updated` | PR webhook 关联到已知 job |

### Supervisor

| 事件 | 说明 |
|---|---|
| `supervisor.job.queued` | Job 进入 ready 队列，payload 含 `queued_at` |
| `supervisor.job.dequeued` | Job 出队或重排，`reason` 为 `launching` / `conditions_lost` / `cancelled` / `requeue` |
| `supervisor.job.launched` | Job Pod 与 Coordinator 已启动 |
| `supervisor.job.failed` | Pod 启动失败或缺失终态事件 |
| `supervisor.job.crashed` | Coordinator 已发 job completed 后在 post-success 阶段异常退出 |
| `supervisor.container.started` | Pod 内动态 container 已启动 |
| `supervisor.container.stopped` | Pod 内动态 container 已停止并删除 |

### Coordinator

| 事件 | 说明 |
|---|---|
| `coordinator.stage.entered` | 进入阶段，`data.stage` 为 `prepare` / `capabilities` / `context` / `agent_loop` / `finalize` / `post_success` / `analyzer` |
| `coordinator.stage.completed` | 阶段完成 |
| `coordinator.stage.failed` | 阶段失败 |
| `coordinator.capability.completed` | capability setup/finalize 成功，具体 capability 放在 `data.name` |
| `coordinator.capability.failed` | capability setup/finalize 失败 |
| `coordinator.analyzer.result` | 单个 analyzer 输出结果，具体 analyzer 放在 `data.name` |
| `coordinator.analyzer.failed` | 单个 analyzer 失败 |
| `coordinator.job.completed` | Coordinator 综合流程成功 |
| `coordinator.job.failed` | Coordinator 综合流程失败，payload 含 `stage` |

### Agent

| 事件 | 说明 |
|---|---|
| `agent.job.started` | Runner job 开始 |
| `agent.job.completed` | Runner job 完成 |
| `agent.job.failed` | Runner job 失败 |
| `agent.job.requested` | Runner 请求在同一 Task 下追加 sibling jobs |
| `agent.llm.request` | LLM 请求 |
| `agent.llm.response` | LLM 响应 |
| `agent.tool.called` | 工具调用开始 |
| `agent.tool.result` | 工具调用结果，payload 含 `kind` |

Runner 当前只暴露 `spawn_job`。`agent.task.requested` / `spawn_task` 是已舍弃的临时决策，不再属于当前契约。

### Evolution Audit

| 事件 | 说明 |
|---|---|
| `evolution.baseline.accepted` | 人工接受某个 bundle SHA 为当前 baseline |
| `evolution.candidate.produced` | bundle head 产生了一个待 audit candidate；本阶段不接 GitHub webhook，仅保留契约和投影处理 |
| `evolution.audit.compared` | 一次 baseline vs candidate audit 已完成，报告和 JSON 产物已写出 |
| `evolution.candidate.rejected` | 人工拒绝某个 candidate；`audit.compared outcome=fail` 不自动等价于 rejected |

## 4. 关键 Payload

### `agent.job.requested`

```json
{
  "job_id": "parent-job-id",
  "jobs": [
    {
      "role": "worker",
      "sub_goal": "optional local goal",
      "after": ["worker"],
      "condition": "all_terminal"
    }
  ]
}
```

`condition` 取值：

| condition | 触发 |
|---|---|
| `immediate` | 无依赖时立即进入 ready 队列；有 `after` 时等待依赖终态 |
| `all_completed` | `after` 全部 completed |
| `all_terminal` | `after` 全部 completed / failed / rejected |
| `any_failed` | 任一依赖 failed |

`after` 可以引用同批次 role，也可以引用已知 job id。

### Task 终态

`orchestrator.task.created` 必须带 `default_exit_role`。Task 终态由同 Task 下最先进入终态的 exit role job 决定：

- exit job `completed` → `orchestrator.task.completed`
- exit job `failed` → `orchestrator.task.pending`

`orchestrator.task.completed` / `pending` 都带 `exit_job_id`。

### Task 环境指纹 `task_env_ref`

`orchestrator.task.created.data.task_env_ref` 是可选字段，记录 Factorio 任务的运行环境基准。来源优先级：

1. **trigger payload**：`trigger.manual.received.data.task_env` 显式传入，最高优先级。
2. **bundle.yaml**：`task_environment:` 段作为默认值。

task_env_ref 中的 `*_ref` 遵循 `artifact-reference-model.md`：

```json
{
  "task_env_ref": {
    "save_ref": { "uri": "s3://...", "digest": "sha256:...", "size": 8421376 },
    "mods_ref": { "uri": "s3://...", "digest": "sha256:...", "size": 0 },
    "factorio_version": "1.1.110",
    "scenario": "freeplay",
    "map_seed": "1234567890",
    "acceptance_ref": { "repo": "https://...", "sha": "abc123...", "path": "tests/acceptance.lua" },
    "budget": { "wall_seconds": 3600, "ticks": 216000 }
  }
}
```

注意：
- `trigger.manual.received.data.bundle_ref` / `orchestrator.task.created.data.bundle_ref` 是可选固定 checkout ref；未提供时 Coordinator 沿用远端 `main`。
- 旧 task（事件流中没有 `task_env_ref`）在比较时显式忽略，不把 `null` 当 "空 env" 误判为相同。
- `task_env_ref` 属于 task 级别；`spawn_job` 产生的子 job 沿用父 task 的值，不重新计算。
- 不做 env 合法性校验（mods 可加载性 / save 可打开性）——这是 capability 的运行时问题。
- bundle.yaml 默认值由 ControlPlane 在处理 trigger 前同步 shallow clone 拉取（5s 超时，失败降级为无默认）。clone 失败不阻塞事件处理，`task_env_ref` 仅含 trigger 传入字段。

### Tool Result

`agent.tool.result` 的 `kind`：

```text
ok | argument_error | runtime_error | timeout | unknown_tool
```

Pasloe `detail_tools.kind` 会提取该字段，`/tools/stats` 返回每个 tool 的 `by_kind` 分布。

## 5. Pasloe 路由

Pasloe 按第二段 `type` 路由到 detail 表，特例是 `coordinator.analyzer.*` 继续写入历史命名的 `detail_observations` 表与 `/observations` API。该表名/API 已被 monitor 使用，当前不重命名为 `detail_analyzers`。

| event type | detail 表 |
|---|---|
| `*.job.*` | `detail_jobs` |
| `*.task.*` | `detail_tasks` |
| `*.tool.*` | `detail_tools` |
| `*.llm.*` | `detail_llm` |
| `coordinator.stage.*` | `detail_stages` |
| `coordinator.capability.*` | `detail_capabilities` |
| `coordinator.analyzer.*` | `detail_observations` |

没有 domain 的三段事件仍保存在 `events` 主表中。

## 6. 删除的临时决策

- 不再维护 `spawn_task` 工具或 `agent.task.requested` 事件路径。
- 不再使用 `runtime.job.*`；Coordinator 终态全部是 `coordinator.job.*`。
- 不再使用 `observation.*` source；analyzer 结果属于 `coordinator.analyzer.*`。
- 不再使用 `capability.git.*` 动态事件名；capability 子语义进入 `data.name` / `data.details`。
- 不再使用 `supervisor.coordinator_post_completion_crash`；使用 `supervisor.job.crashed`。

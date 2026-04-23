# Flat Task 模型

**状态**: Active
**日期**: 2026-04-23
**范围**: `trenni.orchestrator`、Runner `spawn_job`、Task 终态规则

## 1. 当前决策

一次外部 trigger 创建一个 Task。Task 内部是一组 Job，Job 可以通过 `after` 和 `condition` 组成一张轻量 DAG。

Runner 只暴露一个 spawn 原语：

```text
spawn_job(jobs=[...])
```

它只在当前 parent job 所属 Task 下追加 sibling jobs。`spawn_task` / `agent.task.requested` 曾经是临时方案，当前已舍弃；需要创建独立 Task 的动作由外部 trigger 或 Trenni 内部控制流负责，不交给普通 agent 工具。

## 2. `spawn_job` 契约

Runner emit：

```json
{
  "type": "agent.job.requested",
  "data": {
    "job_id": "parent-job-id",
    "jobs": [
      {
        "role": "worker",
        "sub_goal": "detail-A",
        "after": [],
        "condition": "immediate"
      },
      {
        "role": "evaluator",
        "sub_goal": "review workers",
        "after": ["worker"],
        "condition": "all_terminal"
      }
    ]
  }
}
```

Orchestrator 处理规则：

| 字段 | 语义 |
|---|---|
| `role` | 新 Job 的 role |
| `sub_goal` | 局部 goal；为空时继承 parent job goal |
| `after` | 同批 role 引用或已知 job id |
| `condition` | `immediate` / `all_completed` / `all_terminal` / `any_failed` |

`condition != immediate` 或带依赖的 job 先进入内存 waiting 集合；依赖满足后转为 `pending` 并 emit `supervisor.job.queued`。条件永远不可能满足时 job 变为 `rejected`。

## 3. Task 创建

外部 trigger 的实时路径：

1. `trigger.manual.received` 或 `trigger.external.received` 进入 Pasloe。
2. Orchestrator 创建 `TaskState`。
3. Orchestrator emit `orchestrator.task.created`，payload 带 `default_exit_role`。
4. Orchestrator 在同一次处理里创建 root JobState。
5. root job 第一次进入 launch 路径时 emit `supervisor.job.queued`。

因此 Task 不应该长期存在“没有任何 job”的状态。崩溃恢复时，`emit_pending_task_creations()` 会补发缺失的 `orchestrator.task.created`。

## 4. Task 终态

Task 不再按“所有 job terminal 且无 failed”的合取规则完成。当前规则是：

```text
找到 task.default_exit_role 对应的 job；
该 role 最先进入终态的 job 决定 Task 状态。
```

结果：

| exit job 状态 | Task 结果 |
|---|---|
| `completed` | `orchestrator.task.completed` |
| `failed` | `orchestrator.task.pending` |

`pending` 是人工介入状态，不是 terminal failed。进入 pending 后，调度会停止继续拉起新 job，等待外部管理动作。

`orchestrator.task.completed` 和 `orchestrator.task.pending` 都带 `exit_job_id`。

## 5. Bundle roles

`bundle.yaml` 支持：

```yaml
roles:
  names: [planner, worker, evaluator]
  default_entry: planner
  default_exit: evaluator
```

当前运行时事实：

- `default_exit_role` 的持久真相在 trigger / `orchestrator.task.created` 事件中。
- `contracts.BundleYaml` 能解析 `roles.default_entry/default_exit`，但兼容旧 bundle，`roles` 可为空。
- `trenni.task_manager.validate_bundle()` 提供 fail-fast 校验工具；它不是 trigger 路径里的强制远程 bundle 加载器。

也就是说，文档不再承诺“Trenni 在 trigger 时 clone bundle 并强制校验 roles”。如果调用方已经知道 bundle roles，应把 exit role 写进 trigger data。

## 6. Watchdog

周期巡检由 checkpoint hook 承载，见 `trenni-checkpoint.md`。

当 Task 为 active、没有 pending/active job，且超过 `watchdog_timeout_seconds` 没有 job 活动时，Orchestrator emit：

```text
orchestrator.task.stall_recovered
```

如果 task 有 `default_exit_role`，watchdog 注入一个 exit role job；否则只发诊断事件。

## 7. 已删除的临时决策

- 删除 `spawn_task` 工具。
- 删除 `agent.task.requested` 事件契约和 Orchestrator 消费路径。
- 不再把 sub-task/parent-child task 作为当前编排基础。
- 不再要求普通 role 判断“是否应该新开 Task”。

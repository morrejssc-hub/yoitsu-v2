# Trenni 分层架构

**状态**: Active
**日期**: 2026-04-23

## 1. 当前结构

Trenni 是三层单进程结构：

```text
ControlPlane -> Orchestrator -> Supervisor -> ContainerRuntime
```

| 层 | 代码 | 责任 |
|---|---|---|
| ControlPlane | `trenni.control_plane.ControlPlane` | Pasloe I/O、rebuild、checkpoint、tick loop、Container API facade |
| Orchestrator | `trenni.orchestrator.Orchestrator` | Task / Job 语义状态、spawn DAG、终态合成、watchdog |
| Supervisor | `trenni.supervisor.Supervisor` | Pod 创建、Coordinator 启动、Pod token、container primitives |
| Runtime | `trenni.runtime.ContainerRuntime` | Podman CLI 等底层容器操作 |

旧文档中的 `TaskManager` 对应 `Orchestrator`，`JobManager` 对应 `Supervisor`。当前不再使用旧类名。

## 2. 边界

### ControlPlane

- 拥有 `PasloeClient`。
- 从 Pasloe poll/replay 事件并喂给 Orchestrator。
- drain Orchestrator emission queue 并写回 Pasloe。
- 负责 checkpoint 写入、checkpoint 恢复、backfill 查询。
- 为 Container API 提供 facade，不让 HTTP 层直接接触 Supervisor。

### Orchestrator

- 拥有 `TrenniState` projection。
- 消费 trigger / agent / coordinator / supervisor 事实事件。
- 处理 `agent.job.requested`，维护 waiting job specs。
- 按 `default_exit_role` 合成 Task completed/pending。
- 调用 Supervisor 拉起 ready jobs。
- 不直接调用 Pasloe。

### Supervisor

- 拥有 runtime adapter、pod token map、pod -> Coordinator container map。
- 创建 Job Pod，启动 Coordinator，观察 Coordinator 退出。
- 提供 `start_container_in_pod` / `stop_container` / `get_container_status`。
- 不理解 Task 终态，也不查询 Pasloe。

## 3. 事件和命令流

命令向下：

```text
ControlPlane.tick
  -> Orchestrator.process_events(...)
  -> Orchestrator.launch_ready_jobs()
  -> Supervisor.launch_job(...)
  -> ContainerRuntime.*
```

事实向上或写入事件流：

```text
Runner / Coordinator / Supervisor
  -> Pasloe events
  -> ControlPlane poll
  -> Orchestrator projection
```

Supervisor 内部成功启动 Pod 时通过 Orchestrator 提供的 emit callback 记录 `supervisor.job.launched`。Pod 退出后的 terminal synthesis 由 Orchestrator 的 backfill 路径完成。

## 4. Replay

Replay 由 ControlPlane 驱动：

1. 尝试加载最近的 `trenni.checkpoint.written`。
2. 从 checkpoint cursor 之后增量 poll；无 checkpoint 时视为全新空状态，不回放旧历史。
3. 调 `Orchestrator.replay(events)`，期间 suppress emission。
4. replay 完成后补发缺失的 `orchestrator.task.created`。

Supervisor 不 replay 运行时状态。Trenni 重启后，内存 token map 丢失，旧 Pod 不能继续被新进程认证控制；这符合当前“Trenni crash 意味着 Job Pod 也应被外部清理/失效”的运行假设。

## 5. Task / Job 语义

- 一个外部 trigger 创建一个 Task 和一个 root JobState。
- Runner 只能通过 `spawn_job` 在同 Task 下追加 sibling jobs。
- Job DAG 由 `after` + `condition` 表达。
- Job terminal 由三层事件合成：Supervisor failure > Coordinator failure > Agent failure > Coordinator+Agent completed。
- Task terminal 由 `default_exit_role` 的 job 决定；exit job failed 时 Task 进入 `pending`，不是直接 failed。

## 6. 当前不做

- 不拆成多进程层间 RPC。
- 不让 Agent 直接创建新 Task。
- 不让 ControlPlane 绕过 Orchestrator 推导 Task / Job 语义。
- 不把 Pod 抽象弱化为泛化 workload。

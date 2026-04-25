# Trenni Checkpoint 与 Watchdog

**状态**: Active
**日期**: 2026-04-23
**范围**: `trenni.control_plane.ControlPlane`、`trenni.orchestrator.Orchestrator`

## 1. 目标

Checkpoint 解决两个问题：

- 重启时从最近快照恢复，再增量 replay，避免长期运行后全量事件重放成本线性增长。
- 为低频维护逻辑提供统一挂载点，包括 stalled task watchdog 和 checkpoint 写入。

## 2. Rebuild 流程

`ControlPlane.rebuild_state()`：

1. 调 `PasloeClient.find_latest_event("trenni.checkpoint.written")`。
2. 如果 checkpoint 可用，`Orchestrator.deserialize_state(state_json)`，并从 checkpoint cursor 之后拉事件。
3. 如果 checkpoint 缺失，视为全新实例，从空状态开始，不回放旧 Pasloe 历史。
4. 如果 checkpoint 查找或反序列化失败，启动失败；不回退从头 replay。
5. 分页调用 `Orchestrator.replay(events)`。
6. replay 完成后调用 `emit_pending_task_creations()` 补齐 crash window。

Checkpoint 是恢复边界，不是新的事实源。事件流仍是唯一真相；但在无 checkpoint 的启动路径中，Trenni 明确放弃追溯旧历史，避免长期事件流导致冷启动成本失控。

## 3. 写入语义

周期由 `TRENNI_CHECKPOINT_INTERVAL_SECONDS` 控制，默认 60 秒。写入前要求 Orchestrator emission queue 为空。每次进程启动时，`trenni.control_plane.started` 成功写入后会先完成 checkpoint 恢复/新建，再写一条启动 checkpoint；只有这条 checkpoint 写入成功后才 emit `trenni.control_plane.inited` 并进入 tick loop。

事件：

```text
trenni.checkpoint.written
```

payload：

| 字段 | 说明 |
|---|---|
| `cursor` | checkpoint 覆盖到的事件 cursor |
| `events_seen` | Orchestrator 已处理事件数 |
| `state_json` | `Orchestrator.serialize_state()` 的 JSON |
| `size_bytes` | JSON 字节数 |
| `duration_ms` | 序列化和写入准备耗时 |

写入失败时会尽力 emit：

```text
trenni.checkpoint.failed
```

如果 Pasloe 本身不可用，该诊断事件也可能写不进去；失败不会阻塞 tick loop。

## 4. Watchdog

Watchdog 在 ControlPlane 周期 hook 中运行，配置：

| 配置 | 默认 |
|---|---|
| `TRENNI_WATCHDOG_CHECK_INTERVAL_SECONDS` | 30 |
| `TRENNI_WATCHDOG_TIMEOUT_SECONDS` | 300 |

`Orchestrator.scan_stalled_tasks(now, timeout)` 只返回满足以下条件的 task：

- `task.status == "active"`
- 该 task 下没有 `pending` 或 `active` job
- `last_job_activity_ts != 0`
- 距最后 job 活动超过 timeout
- 本进程内尚未对该 task 触发过 stall recovery

恢复动作：

```text
orchestrator.task.stall_recovered
```

payload：

| 字段 | 说明 |
|---|---|
| `task_id` | Task |
| `reason` | 当前为 `no_active_jobs` |
| `elapsed` | 空转秒数 |
| `action` | `exit_injected` 或 `diagnostic_only` |

如果 task 有 `default_exit_role`，Orchestrator 注入一个 exit role job；否则只发诊断事件。注入 job 的 id 使用稳定 seed，避免重复恢复造成无限 job。

## 5. 非目标

- 不引入强一致两阶段提交。
- 不新增 checkpoint 领域表或索引。
- 不做增量 snapshot。
- 不承诺 watchdog timeout 由 bundle 配置；当前是 Trenni settings。

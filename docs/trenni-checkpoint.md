# Trenni Checkpoint 机制

> 术语说明：本文中保留的旧称呼 `TaskManager` / `JobManager`，在当前代码里分别对应 `Orchestrator` / `Supervisor`。若与实现命名不一致，以代码为准。

**状态**: Draft v2（已实施）
**日期**: 2026-04-19
**关联**: `docs/flat-task-model.md` §4（watchdog 在此实现）；redesign.md 附录 B.1（snapshot）

## 1. 背景

Trenni 当前 rebuild 完全靠 Pasloe 全量事件重放（`ControlPlane.rebuild_state()` 以 500 事件批次分页拉取）。这带来两个关联问题：

1. **重建开销随事件积累线性增长**。长期运行后启动延迟明显，违反"秒级回弹"预期。
2. **周期性巡检无处搭载**。Flat Task 模型的 watchdog 兜底（planner 失职没 spawn `default_exit` role）需要定期扫描 active task 的"空转时长"；一次性 tick 频率够用但没有明确周期点挂载，易散落成多处 ad-hoc `if now - last_x > threshold`。

Checkpoint 机制同时解决两件事：

- 降低 rebuild 成本：从最近 checkpoint 恢复 + 增量重放
- 提供一个稳定的"周期性维护"挂载点：snapshot、watchdog、过期清理统一在 checkpoint 钩子里做

## 2. 核心模型

Checkpoint 本质很简单：**把 Trenni 当前几个内存状态做个快照，同时挂一些定期钩子**。

### 2.1 重放流程（关键）

理想的 rebuild 就是三步：

1. **定位起点**：找到最后一次有效 checkpoint；若没有则起点为 `start`（从零开始）
2. **拉增量事件**：从起点 cursor 之后，按序拉取感兴趣的事件
3. **逐事件消费**：交给 TaskManager.replay() 按顺序 `_apply`，重建内存状态

```
ControlPlane.rebuild_state():
    # 倒序扫事件流，找到最近一条 trenni.checkpoint.written
    ckpt_event = pasloe.find_latest_event(type="trenni.checkpoint.written")
    if ckpt_event and ckpt_event.payload 可用:
        state = deserialize(ckpt_event.payload.state_json)
        cursor = ckpt_event.payload.cursor
    else:
        state = empty
        cursor = 0
    events = pasloe.fetch_events(after=cursor)
    task_manager.replay(events)
    # 进入正常 tick loop
```

**非目标（当前版本不做）**：闭环捷径，例如识别到某 task 已全部 job terminal、直接记录 task 终态、跳过中间事件重放。以后可以加，但现在的简单 "起点 + 顺序消费" 模型足够。

### 2.2 Checkpoint 是周期性"一致点"，不是强一致快照

- 周期：默认每 60 秒，可配
- 内容：Trenni state 的 JSON snapshot + `{cursor, checkpoint_ts, events_seen}`
- 存储：**作为一条事件写入 Pasloe 事件流**（`trenni.checkpoint.written`，payload 即 snapshot）。不新增领域表、不加索引——rebuild 时只要按事件序倒序扫到最近一条即可，没有查询模式复杂到需要索引
- 失败不阻塞：checkpoint 写失败只 warning，不影响 tick；下个周期重试

**非目标**：不追求两阶段提交 / 强一致。Checkpoint 落盘晚于实际状态变化 → rebuild 时以 checkpoint 为起点 + 从 cursor 之后增量重放即可追上。

**一致性保证**：

- Checkpoint 内容是 TaskManager 自述的纯净 state（不含任何 emission queue 残留，写 checkpoint 前 `assert len(pending_emissions) == 0`）
- 事件是 Pasloe 的唯一真相；checkpoint 只做起点提速
- 任何 checkpoint / 事件不一致 → 放弃 checkpoint，回退从 `start` 全量重放（安全优先）

### 2.3 周期性钩子集中挂载

Tick loop 内按以下次序运行（都是秒级低成本）：

1. 正常事件处理与 spawn 调度（现有）
2. Backfill 扫描（现有）
3. `orchestrator.emit_pending_task_terminals()`（现有）
4. **周期钩子**（本 ADR 新增）：
    - a. Stalled task 扫描（watchdog，见 §2.4）
    - b. 过期等待 job 清理（可选；如果某个 job 的 `after` 中有永不终结的 job_id，标记为 `rejected`）
    - c. 如果到达 checkpoint 周期点，写 snapshot

实现上 (a)(b)(c) 都检查"上次运行时间 + 间隔 > 现在？"即可，不需要单独 timer thread。

### 2.4 Watchdog：兜底 exit role spawn

**触发条件**（全部满足）：

1. Task 状态为 `active`
2. Task 下无任何 `pending / launching / running` 状态的 job
3. Task 下无任何 `role == bundle.default_exit` 的 job（无论什么状态）
4. `now - last_job_activity_ts(task) > watchdog_timeout`（bundle 可配，默认 300s）

`last_job_activity_ts` 是派生字段，取该 task 下所有 job 状态变化事件的 max(ts)。实时由 `state._apply` 更新；rebuild 时从事件流重新推导，不需要独立持久化。

**动作**：

- Emit `orchestrator.task.watchdog_spawn` 诊断事件（data: `{task_id, reason, elapsed}`）
- 按"`spawn_job` 单 job 形式"入一个 `role = bundle.default_exit, condition = immediate` 的 job 到 JobManager 队列
- 该 exit role job 的正常执行会推进 task 到 terminal（§flat-task-model §2.3）

**保护机制**：

- 同一 task 同一周期内最多触发一次 auto-spawn（`self._watchdog_fired: set[task_id]` 在每次 emit 时加入，task terminal 后清理）
- Bundle 加载期已保证 `default_exit` role 存在，watchdog 不会遇到"找不到 role"的边界

### 2.5 事件契约新增

| 事件 | 用途 |
|------|------|
| `trenni.checkpoint.written` | **即 checkpoint 本身**（data: `{cursor, events_seen, duration_ms, state_json, size_bytes}`）。rebuild 时倒序查第一条即可 |
| `trenni.checkpoint.failed` | Checkpoint 写失败（data: `{reason, retry_at}`） |
| `orchestrator.task.watchdog_spawn` | Watchdog 兜底 spawn exit role 的诊断信号 |
| `orchestrator.task.stalled` | 保留，但 flat-task-model §2.4 后几乎不会触发（bundle 校验兜住） |

### 2.6 Pasloe 存储

**不新增领域表、不新增 API、不加索引。** Checkpoint 直接作为事件 `trenni.checkpoint.written` 写入现有事件流，payload 字段：

| 字段 | 说明 |
|---|---|
| cursor | 对应 Trenni state cursor |
| events_seen | 该 checkpoint 已消化的事件总数 |
| state_json | 序列化后的 TaskManager state |
| size_bytes | state_json 体积(监控用) |
| duration_ms | 序列化+落盘耗时(监控用) |

**查询模式**:rebuild 时只有一种查询——"最近一条 `trenni.checkpoint.written`"。事件流本身按 ts/cursor 有序,倒序扫描天然满足,不需要额外索引。

**保留策略**:沿用现有事件流的保留/归档策略,无需为 checkpoint 单独做清理。旧 checkpoint 事件对重放无副作用(TaskManager.replay 不消费自己的 checkpoint 事件类型)。

## 3. 迁移影响

### Trenni

- `control_plane.py`：
  - `rebuild_state` 分支（有 checkpoint / 无 checkpoint）
  - `_tick` 末尾加周期钩子集中调用
- `task_manager.py`：
  - 增 `serialize_state() -> dict` / `deserialize_state(data)` 两个方法
  - 增 `scan_stalled_tasks(now) -> list[task_id]`（返回满足 watchdog 条件的 task）
  - 增 `auto_spawn_exit_role(task_id)` 给 ControlPlane 调用
- `state.py`：TaskState 里加 `last_job_activity_ts: float`，由 `_apply` 维护

### Pasloe

- 无 schema 改动。`trenni.checkpoint.written` 走现有事件流接口即可
- 若现有 `query_events` 不支持「按 type 倒序取第一条」，补一个轻量过滤参数（或 ControlPlane 端自行分页扫）

### 契约包

- `yoitsu_contracts.client.PasloeClient`：无需新增 CRUD。必要时补一个 `find_latest_event(type)` 便捷方法，本质仍是事件查询

## 4. 未包含 / 延后

- **闭环捷径**：task 一旦全部 job terminal，直接记录终态、rebuild 时跳过中间事件。简单模型先不引入
- **增量 snapshot**（只记 diff）：Phase 3+ 再考虑，当前体积不构成问题
- **分布式多 Trenni**：单实例模型不变，checkpoint 不参与多实例协调

## 5. 实施顺序（建议）

1. Flat Task 模型落地（`flat-task-model.md`）——watchdog 之外的部分
2. `TaskState.last_job_activity_ts` 派生字段 + `scan_stalled_tasks` 接口（watchdog 逻辑纯粹不落盘）
3. Tick loop 末尾的周期钩子（先只挂 watchdog，不落 checkpoint）
4. `serialize_state` / `deserialize_state` + 周期钩子里写 `trenni.checkpoint.written` 事件
5. ControlPlane.rebuild_state 增加 "最近 checkpoint 事件" 分支（§2.1 的完整三步）
6. 体积监控（通过 checkpoint 事件 payload 里的 `size_bytes` 字段观察）

Step 1–3 是 watchdog 的最小工作集；Step 4–6 是 rebuild 优化，可独立分期。

# Flat Task 模型

> 术语说明：本文中保留的旧称呼 `TaskManager` / `JobManager`，在当前代码里分别对应 `Orchestrator` / `Supervisor`。若与实现命名不一致，以代码为准。

**状态**: Draft v1
**日期**: 2026-04-19
**关联**: redesign.md §2.2 / §3.4.2 / §7.3；`docs/trenni-layered-architecture.md`
**后续**: `docs/trenni-checkpoint.md`（watchdog 兜底归入 checkpoint 周期巡检）

## 1. 背景

当前 v2 在 redesign §2 中同时保留了两种 spawn 语义：

- `agent.job.requested`：同一 Task 下追加 sibling job
- `agent.task.requested`：新建独立子 Task

实现中两者都存在，但产生了若干问题：

1. **Task 终态由"所有 job 合取"机械判定**（`state.py::_check_task_completion`），没有语义兜底；"agent 声称完成实际没做" 的幻觉会直接被判 completed。
2. **Spawn 竞态**：一个 job 已 completed、sibling spawn 事件尚未投影时，task 可能被提前判 terminal，后到的 sibling 挂在已终态的 task 下。
3. **两类 spawn 工具放给 agent，判断"是否新开 task"本质是元决策**，不是普通 role 应该承担的。
4. **空 task** 合法状态（`not task.jobs` 直接 return）导致"CREATED 但没 job"的僵尸状态可以持久存在。

v2 当前尚无 sub-task 真实用例，旧 yoitsu 的 join + parent/child task 机制被过度前置。

## 2. 决策

### 2.1 1 trigger = 1 task，无 sub-task

- 一次外部输入（manual trigger / external trigger）创建恰好一个 Task。
- Task 内是一张 Job DAG，通过 `after=[job_id, ...]` 声明依赖。
- **不存在 sub-task**；不存在 parent_task_id / children_task_ids。
- 所有 Task 内的 Job 共享同一套语义：`task.goal` + `task.bundle`。

### 2.2 唯一 spawn 原语：`spawn_job`（批量 + 条件）

取消 `spawn_task` 工具、删除 `agent.task.requested` 事件契约。

`spawn_job` 单次调用提交一个 jobs 列表，每个元素为一个完整 job 描述符：

```json
{
  "jobs": [
    {
      "role": "worker",
      "sub_goal": "detail-A",
      "after": [],
      "condition": "immediate"
    },
    {
      "role": "worker",
      "sub_goal": "detail-B",
      "after": [],
      "condition": "immediate"
    },
    {
      "role": "planner",
      "sub_goal": "收集两个 worker 的结果并决定下一步",
      "after": ["<A_job_id>", "<B_job_id>"],
      "condition": "all_terminal"
    }
  ]
}
```

**本质**：`spawn_job` 是"往 JobManager 队列批量塞描述符 + 附带调度条件"。Orchestrator 维护等待集合，在 `after` 中的 job 到达终态时重扫并释放满足条件的 job 入队。

**Condition 词汇（最小集）**：

| Condition | 触发时机 |
|-----------|----------|
| `immediate` | 立即入队（`after` 必须为空） |
| `all_completed` | `after` 全部 `completed`（有 failed 则该 job 永久不触发，task 进入 stalled 路径） |
| `all_terminal` | `after` 全部到终态（含 failed） |
| `any_failed` | `after` 任一 `failed` 立即触发（抢救分支） |

Planner 的典型节奏由此完全在 bundle 侧表达，不再需要 orchestrator 级 "join mode"：

1. Trigger → planner(root) 启动
2. Planner spawn `[workers..., planner(self, after=workers, all_terminal)]` 后退出
3. Workers 完成 → self planner 入队执行
4. Self planner 根据结果再 spawn：继续 workers + 再一轮 self，或 spawn `default_exit` role 收尾
5. `default_exit` role 完成 → task 终态固化

**竞态消解**：因为每轮的"下一步 planner"在当前 planner 退出前**已经带 `after` 入等待集合**，Orchestrator 看得见它在等待中，不会误判 task terminal。

### 2.3 Task 终态由 bundle 声明的 `default_exit` role 决定

Bundle.yaml 新增必填字段：

```yaml
roles:
  default_entry: planner       # 外部 trigger 的 root job role
  default_exit:  evaluator     # 该 role 的 job 达终态即 task 终态
```

**终态规则**：

```
task_terminal(task_id) =
    let exit_jobs = [j for j in task.jobs if j.role == bundle.default_exit]
    if any j in exit_jobs has job_terminal_status in {completed, failed}:
        → task_terminal = that job's synthesized status
    else:
        → task remains active
```

- 不再使用"所有 job terminal 且无 failed 合取"规则
- 非 exit role 的 job 成败不直接影响 task 终态（它们只是中间产物；exit role 的 job 通过读历史事件得出语义判断）
- 一个 task 原则上只有一个 exit role job；Planner 如果在意外情况下 spawn 了多个，取**最先到终态的那个**作为 task 终态（后到的视为冗余）
- Exit job 自身 `failed` 或结果校验非法不直接置 task 为 `failed`，见 §2.6

### 2.4 Bundle 加载期 fail-fast 校验

Trenni 加载 bundle 时强校验：

- `bundle.roles.default_entry` 必须指向一个存在的 role 定义
- `bundle.roles.default_exit` 必须指向一个存在的 role 定义
- 任一缺失或无效 → bundle 拒绝加载，emit `trenni.bundle.rejected` 事件，该 bundle 上的 trigger 一律拒收（emit `trigger.rejected`）

这把"没 evaluator → task 永远卡 active"的 runtime bad case 前置到启动期，不需要 runtime 告警路径去兜底。

### 2.5 空 task 非法

删除"root job"作为独立概念：task 本身即为编排单位，首个 job（`default_entry` role）是 task 创建语义的一部分，而不是挂在 task 之下的特殊节点。

- Trigger 的原子语义：`orchestrator.task.created` 与 **`default_entry` role 首 job 描述符入队** 在同一次 emission 批次内完成
- 首 job 描述符入队失败 → 回滚：`task.created` 不发、task 不落库
- 不再允许"task 已创建但 jobs 列表为空"的中间态
- 后续文档 / 事件 payload 中不再出现 `root_job` / `root_job_id` 字段；要引用首 job 时直接按 `role == default_entry` 过滤 task.jobs

### 2.6 Exit job 失败与 task 结果非法的终结路径

`default_exit` role 的 job 到终态不一定等于 task 成功——它可能自身 `failed`，也可能 `completed` 但语义结果不合法（agent 幻觉、verdict 无法解析等）。这类情况的处理：

**决策保留（当前不实现）**：task 级重试机制。同一 task 允许对 exit 语义失败触发有限次重试（重新 spawn 一轮 `default_entry` 或 bundle 指定的 recovery role），计数与上限通过 bundle / settings 声明。

**当前实现（先落地上报路径）**：

- Exit job `failed`，或 exit job `completed` 但 task 级结果校验判定非法 → 不直接置 task 为 `failed` 终态，而是进入 **`pending`** 状态
- `pending` 是 active 的子状态，不是终态：task 停止调度新 job，但不固化为 failed；供外部人工介入（修 bundle、手动补 spawn、或决定放弃）
- 新增事件：`orchestrator.task.pending`，data: `{task_id, exit_job_id, reason}`；`reason` 区分 `exit_failed` / `exit_result_invalid`
- 状态转出：人工介入后通过外部 trigger 或管理命令显式置为 `failed` 终态 / 重新激活，目前不做自动退出
- 重试机制一旦实装，在"进入 pending"之前插入一轮自动重试；到达上限再上报。先实现上报可以保证现在就不会因为 exit 失败而静默卡死

### 2.7 事件契约变更

| 事件 | 变更 |
|------|------|
| `agent.task.requested` | **删除**（事件类型不再存在，事件消费不再路由此类型） |
| `agent.job.requested` | payload 从单 job 改为 `{jobs: [{role, sub_goal, after, condition}, ...]}` 列表 |
| `orchestrator.task.created` | payload 增加 `default_exit_role` 字段（冗余冗存，便于 detail_tasks 查询时不 join bundle 表） |
| `orchestrator.task.completed` / `orchestrator.task.failed` | 增加 `exit_job_id` 字段指向决定终态的那个 job |
| `orchestrator.task.pending` | **新增**，data: `{task_id, exit_job_id, reason}`；`reason ∈ {exit_failed, exit_result_invalid}` |
| `trenni.bundle.rejected` | **新增**，data: `{bundle, reason}` |
| `trigger.rejected` | **新增**，data: `{trigger_id, bundle, reason}`（bundle 不合法时） |

## 3. 迁移影响

### Trenni（本仓库）

- `orchestrator.py`：
  - `_handle_task_requested` 删除
  - `_handle_job_requested` 改为处理 jobs 列表
  - 新增等待集合：`self._pending_job_specs: dict[job_id, JobSpec]`（未满足 condition 的 job 描述符）
  - 每次 job 状态变化后 `_check_waiting_specs()` 重扫并释放
- `state.py`：
  - `_check_task_completion` 重写为 `_check_task_exit_role(state, task_id, exit_role)`
  - 删除 "无 job 直接 return" 分支
  - TaskState 增加 `pending: bool`（或在 status 枚举中加一项 active 子态 `pending`），exit job 失败 / 结果非法时由 reducer 置位并抑制后续调度
- `task_manager.py`：新增 bundle 加载期校验入口 `validate_bundle(bundle_yaml) -> list[str]`
- 删除与 `agent.task.requested` 相关的所有路径

### Pasloe

- `detail_tasks` 增加列：`default_exit_role TEXT`、`exit_job_id TEXT NULL`
- 领域路由删除 `agent.task.requested`

### Bundle（factorio-bundle）

- `bundle.yaml` 新增 `roles.default_entry` / `roles.default_exit` 两字段
- Planner prompt 改为"总是以 spawn 结尾（下一轮 self / worker / default_exit role）"的节奏
- `spawn` 工具 schema 改为 jobs 数组

### 契约包（yoitsu-contracts）

- `bundle.py`：bundle.yaml schema 加两字段
- 删除 `agent.task.requested` 相关辅助函数/常量

## 4. 未包含 / 延后

- **Watchdog 兜底**（planner 忘了 spawn exit role → auto-spawn 兜底）：见 `docs/trenni-checkpoint.md`，与周期巡检 / 状态快照合并实现
- **Sub-task / 多立项编排**：真实出现用例前不恢复；届时在 flat 模型之上加一层而不是回退决策
- **Eval 的业务语义**（怎么判幻觉、verdict 怎么表达）：bundle prompt 层的问题，不在本 ADR
- **Task 级自动重试**（§2.6 决策保留）：在 `pending` 上报之前加一轮/有限轮自动重试；当前先只做上报与停调度，保证不静默卡死

## 5. 决策理由回顾

- **扁平优于嵌套**：目前无 sub-task 用例，按"不预设复杂度"原则砍掉
- **终态靠 role 而非事件 flag**：`default_exit` 通过 bundle 配置表达语义，比 `decisive=True` 事件参数更不易被 agent 误用
- **批量 + 条件 spawn**：让 planner 的下一轮调起与本轮 spawn 在同一次调用内声明，天然解决竞态
- **Fail-fast 校验**：bundle 不合法在加载期发现比 runtime watchdog 告警更早

## 6. 实施顺序（建议）

1. Bundle schema + fail-fast 校验（不破坏现有行为）
2. `spawn_job` payload 改造为 jobs 列表 + condition（保留单 job 作为长度 1 的特例兼容过渡）
3. `_check_task_completion` 改为 `_check_task_exit_role`
4. 删除 `agent.task.requested` 路径
5. Factorio bundle 适配（planner prompt + bundle.yaml）
6. 旧事件迁移：detail_tasks 列增补、旧 task 数据的补齐脚本（可选）

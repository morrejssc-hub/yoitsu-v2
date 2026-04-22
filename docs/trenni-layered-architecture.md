# Trenni 分层架构草案

> 术语说明：本文使用的是旧设计命名。当前代码里 `TaskManager` / `JobManager` 已分别落为 `Orchestrator` / `Supervisor`；阅读本文时请按该映射理解。

**状态**: Draft v2
**日期**: 2026-04-18

## 1. 目标

把 Trenni 拆成三个**自下而上层层包装**的层，而不是三个并列的组件：

- `JobManager`：最底层，封装 runtime
- `TaskManager`：中间层，封装 job 调度
- `ControlPlane`：最外层，封装外部世界（Pasloe / API）

核心原则：

- 每一层只调用下一层暴露的接口
- 每一层只对上一层暴露自己的语义，下层细节完全封死
- 每一层拥有自己的状态真相，上层不能绕过下层去推导
- 没有外部输入跳过 TaskManager 直接进入 JobManager

这是一个分层栈，类似网络协议栈：上层用下层的能力，下层不知道上层存在。

## 2. 三层职责

### 2.1 JobManager（底层）

- 拥有 runtime adapter（Podman 或后续替代品）
- 维护 **job 状态**：pending / active / completed / failed
- 暴露的语义 API：「启动一个这样的 job」「查询 job 状态」「取消 job」
- 向上发出 job 生命周期事件
- runtime 退出码、container 名、镜像选择等细节**完全封死在这一层内部**

### 2.2 TaskManager（中间层）

- 维护 **task 状态**和 `task -> jobs[]` 关系
- 调用 JobManager API 启动 job
- 订阅 JobManager 的事件，根据 job 终态推导 task 终态
- 暴露的语义 API：「打开一个 task」「查询 task 状态」
- 向上发出 task 生命周期事件
- 不知道 Podman 存在，不直接接触 runtime

### 2.3 ControlPlane（顶层）

- 拥有 Pasloe client 和 HTTP API
- 接收外部触发，翻译为 TaskManager 调用
- 订阅 TaskManager 的事件并写入 Pasloe
- 提供查询接口（可直接转发到下层接口，也可以维护自己的 projection 缓存）
- 负责进程生命周期、健康检查、replay 入口

ControlPlane **不**推导 task/job 语义，**不**直接接触 runtime。

## 3. 层间接口形态

层间接口最小集合：

- 同步调用：上层调用下层的方法（命令）
- 异步事件：下层向上层广播事实（订阅/回调）

形态上可以是：

- 阶段一：同进程内的接口 + 回调
- 阶段二：进程间消息队列（接口语义不变，传输换底）

阶段一就足以让边界稳定，阶段二是性能/隔离需要时再做。

## 4. 状态归属

每一层都拥有自己的状态真相：

| 层 | 拥有的状态 |
|---|---|
| JobManager | job 表、runtime 元信息、`_emitted_job_terminals` 类的去重集 |
| TaskManager | task 表、task→job 映射、`_emitted_task_terminals` |
| ControlPlane | Pasloe 同步水位、外部触发去重表、API session |

上层**不复制**下层状态。需要下层信息时调下层接口，或订阅下层事件后维护自己的 projection（projection 是上层的派生状态，不是下层状态的副本）。

## 5. 事件流向

### 5.1 触发新任务

1. 外部请求到 ControlPlane
2. ControlPlane 调 `TaskManager.open_task(...)`
3. TaskManager 创建 task、决定需要哪些 job、调 `JobManager.start_job(...)`
4. JobManager 创建 job，启动 runtime
5. JobManager 发 `job.created` 事件 → TaskManager 收到，更新 task→job 映射
6. TaskManager 发 `task.created` 事件 → ControlPlane 收到，写入 Pasloe

### 5.2 job 完成推动 task 完成

1. runtime 退出 → JobManager 检测到
2. JobManager 推 job 状态到 completed/failed，发 `job.completed/failed`
3. TaskManager 收到事件，检查该 task 的所有 job 是否终态
4. 若全部终态，TaskManager 推 task 到 completed/failed，发 `task.completed/failed`
5. ControlPlane 收到 task 事件，写入 Pasloe

注意整个链路只有一个方向：底层事实 → 上层语义。ControlPlane 不在中间转发，而是作为最后的订阅者。

## 6. 重放（自上而下）

每一层的状态都是从事件重建的。重放严格按照**从上到下**的顺序触发：

1. **ControlPlane** 启动，进入 replay 模式（暂停外部 API 接收）
2. ControlPlane 从 Pasloe 拉取历史事件流
3. ControlPlane 按事件类型把历史事件分发：
   - task 相关事件 → 调 `TaskManager.replay(events)`
   - 调用前 TaskManager 进入 replay 模式（不实际触发下层调用）
4. **TaskManager** replay 自己关心的事件，重建 task 表和 task→job 映射
5. TaskManager 在 replay 过程中遇到的 job 事件 → 调 `JobManager.replay(events)`
6. **JobManager** replay job 事件，重建 job 表
7. JobManager replay 完成后，向上回报 → TaskManager replay 完成 → ControlPlane replay 完成
8. 各层退出 replay 模式，开始处理新的实时输入

为什么是自上而下：

- 事件源在 Pasloe，只有 ControlPlane 能读
- 上层先恢复，才能"看见"它需要喂给下层哪些事件
- 各层在 replay 期间禁止产生副作用（不调 runtime、不写 Pasloe），保证幂等

每层的 `_emitted_*_terminals` 类去重集也在 replay 阶段重建，避免重启后重发终态事件。

## 7. 进程模型

第一阶段：单进程内三层模块化，类似如下结构：

```
control_plane/
  __init__.py        # ControlPlane class
  pasloe_client.py
  api.py
task_manager/
  __init__.py        # TaskManager class
  state.py
job_manager/
  __init__.py        # JobManager class
  runtime/
    podman.py
```

构造时自顶向下注入：`ControlPlane(TaskManager(JobManager(runtime)))`。

第二阶段（如果需要）：把每层独立成进程，层间接口换成本地队列或 RPC。**接口语义不变**，因此上层代码不需要改动。

## 8. 当前到目标的迁移路径

1. 先把现在 `Supervisor` 里的 runtime 调用全部圈进一个 `JobManager` 类，确定它的接口
2. 把 task 状态和 task→job 映射从共享 `TrenniState` 抽到 `TaskManager`，让 TaskManager 只通过 JobManager 接口操作 job
3. 把 Pasloe client 和 API 圈到 `ControlPlane`，让 TaskManager 不再 import Pasloe 相关模块
4. 重构 replay：把现在 `rebuild_state` 的一锅煮拆成 ControlPlane → TaskManager → JobManager 三段
5. （可选）把三层拆进程

每一步完成后系统都应该可跑通 smoke test，不要积累太多未验证的修改。

## 9. 一句话总结

`ControlPlane` 包 `TaskManager` 包 `JobManager`，每层拥有自己的状态，命令向下走，事件向上走，重放从上到下逐层触发。

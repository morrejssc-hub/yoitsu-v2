# Yoitsu-v2 事件体系全局规划

> 术语说明：本文部分段落保留了重命名前的称呼 `TaskManager` / `JobManager`。当前代码里它们分别对应 `Orchestrator` / `Supervisor`；若与实现命名不一致，以代码为准。

**状态**: Draft v4
**日期**: 2026-04-18
**范围**: 所有组件的事件命名、payload 字段、contracts 变更、Pasloe domain 路由、代码与 source 对齐

---

## 1. 命名规则

所有事件必须使用三段式命名：

```
source.type.step
```

| 段 | 语义 | 规则 |
|---|---|---|
| `source` | 发出事件的组件或子系统 | 固定枚举，与代码标识对齐，见 §2 |
| `type` | 事件所描述的领域实体 | **保持稳定**，名词单数。不把变体（analyzer 名、capability 名）编码进 type |
| `step` | 在该实体上发生了什么（事实） | 过去式或状态词，允许下划线 |

**核心原则**：`type` 段应该**固定**。凡是"同一类事情的不同实例"（比如不同 analyzer、不同 capability），名字进 `data` 字段和 domain detail 表，不进 event type。这样：

- 过滤和统计一致（`WHERE type = 'coordinator.capability.failed'` 就能拿到所有 capability 失败）
- domain routing 不需要模式匹配
- 新增一个 analyzer/capability 不需要改 contracts

**禁止事项：**
- 少于或多于 3 段（`observation.analyzer_failed` 错）
- 把语义切分成下划线当第 3 段（`supervisor.coordinator_post_completion_crash` 错）
- 把变体塞进 type（`observation.complexity.result` 错，应是 `observation.analyzer.result` + `data.name = "complexity"`）
- `step` 描述推测或命令意图，只记已确认的事实

---

## 2. Source 枚举与代码对齐

| source | 对应代码模块/类 | 职责 |
|---|---|---|
| `trigger` | 外部（Pasloe `/events` API 调用方）| 外部触发输入 |
| `trenni` | `trenni.control_plane.ControlPlane` | Trenni 进程 / ControlPlane 生命周期 |
| `orchestrator` | `trenni.orchestrator.Orchestrator` | 任务业务逻辑层（重命名自 `TaskManager`）|
| `supervisor` | `trenni.supervisor.Supervisor` | Pod / Job 生命周期层（重命名自 `JobManager`）|
| `coordinator` | `coordinator.main` 及其所有阶段函数 | Coordinator 容器全部阶段 + observation/analyzer |
| `agent` | `runner.pipeline` | Runner 容器（LLM、tools、spawn 请求）|

### 2.1 代码重命名

Trenni 内部类 / 模块按 source 段对齐：

| 现状 | 改为 |
|---|---|
| `trenni/src/trenni/task_manager.py` → `class TaskManager` | `trenni/src/trenni/orchestrator.py` → `class Orchestrator` |
| `trenni/src/trenni/job_manager.py` → `class JobManager` | `trenni/src/trenni/supervisor.py` → `class Supervisor` |
| `runner/` 包名 | 保留。包名是实现细节，文档中明确 "Runner 是 Agent source 的实现" |

事件常量命名对外不变（`supervisor.*` / `orchestrator.*`），这次破坏性改动仅限 Trenni 内部类名 / 模块名 / 引用路径。

---

## 3. 各层事件清单

### 3.1 `trigger` — 触发层

| 事件名 | 说明 |
|---|---|
| `trigger.manual.received` | 手动 API 触发（保留） |
| `trigger.external.received` | 外部 webhook 触发（保留） |

无变化。

---

### 3.2 `trenni` — ControlPlane 生命周期（新增 source）

Trenni 进程 / ControlPlane 层的生命周期。当前代码里还**没有实现**，本文档预先定义事件名以便 ControlPlane 改造时对齐。

| 事件名 | 说明 |
|---|---|
| `trenni.control_plane.started` | ControlPlane 启动并完成 state rebuild |
| `trenni.control_plane.paused` | ControlPlane 暂停 tick loop（未来扩展） |
| `trenni.control_plane.resumed` | ControlPlane 从暂停恢复 tick loop |
| `trenni.control_plane.terminated` | ControlPlane 正常终止（SIGTERM 或主动退出） |

**Payload**：
```python
class TrenniControlPlaneData(BaseModel):
    reason: str = ""          # e.g. "startup", "sigterm", "manual_pause"
    tasks_known: int = 0      # state 中已知任务数
    jobs_known: int = 0       # state 中已知 job 数
```

---

### 3.3 `supervisor` — Pod / Job 生命周期层

由 `Supervisor`（原 JobManager）emit。**重点改动**：区分 ready 队列入/出与 Pod 启动三个阶段。

| 现状 | 规范名称 | 变化 | 说明 |
|---|---|---|---|
| （缺） | `supervisor.job.queued` | **新增** | Job 被决定创建，进入 ready 队列 |
| （缺） | `supervisor.job.dequeued` | **新增** | Job 从 ready 队列退出（见下方 reason 枚举）|
| `supervisor.job.launched` | `supervisor.job.launched` | 无 | Pod 已创建并完成镜像拉取 |
| `supervisor.job.failed` | `supervisor.job.failed` | 无 | Pod 启动失败或异常退出 |
| `supervisor.coordinator_post_completion_crash` | `supervisor.job.crashed` | **重命名** | Agent 完成后 Coordinator 进程崩溃 |

**`dequeued` 的 reason 枚举**（覆盖两种退出场景）：
- `launching` — 正常出队，下一步启动 Pod（用于度量调度延迟）
- `conditions_lost` — 调度时发现启动前置条件不再满足（比如 task 已被取消、依赖 job 已失败），该 job 被放弃
- `cancelled` — 外部取消
- `requeue` — 本次出队不启动，重新入队等待（如资源不足）

**Payload：**
```python
class SupervisorJobQueuedData(BaseModel):
    job_id: str
    task_id: str
    role: str

class SupervisorJobDequeuedData(BaseModel):
    job_id: str
    reason: Literal["launching", "conditions_lost", "cancelled", "requeue"]
    wait_ms: int              # 在 ready 队列停留的时长
    detail: str = ""          # conditions_lost / cancelled 时说明原因

class SupervisorJobCrashedData(BaseModel):
    job_id: str
    pod_id: str
    exit_code: int
    phase: str = "post_success"
```

**为什么要分三段**：
- `queued` vs `dequeued(launching)`：度量调度延迟（ready 队列压力）
- `dequeued(launching)` vs `launched`：度量 Pod 拉起耗时（镜像拉取、卷挂载）
- `dequeued(conditions_lost / cancelled)`：显式记录"调度时条件失效"，这类 job 从队列直接蒸发而不启动，只用事件流才能看见
- 三者合起来可以分辨"任务堆积"/"Pod 拉起慢"/"大量被中途放弃"

---

### 3.4 `orchestrator` — 任务生命周期层

由 Trenni 的 `TaskManager`（建议重命名为 `Orchestrator`）emit。

| 事件名 | 说明 |
|---|---|
| `orchestrator.task.created` | 任务决定创建 |
| `orchestrator.task.completed` | 任务终态完成 |
| `orchestrator.task.failed` | 任务终态失败 |

保留（trenni-event-work-items.md 中状态机完成后可能再加中间态事件，不在本次范围）。

---

### 3.5 `coordinator` — 所有阶段、capabilities、analyzer 汇总

Coordinator 容器的所有阶段都在这里。**重要变化**：

- 阶段事件从 `agent.stage.transition` 迁移过来（`agent.stage.*` 删除）
- Capability 事件从 `capability.*` 迁移过来（`capability.*` source 删除）
- Observation 整体失败从 `observation.stage.timeout` 迁移过来
- 业务终态 `runtime.job.*` 重命名为 `coordinator.job.*`

#### 阶段事件（`coordinator.stage.*`）

type 固定为 `stage`，具体阶段名进 data。

| 事件名 | data.stage 取值 | 说明 |
|---|---|---|
| `coordinator.stage.entered` | `prepare` \| `capabilities` \| `context` \| `agent_loop` \| `finalize` \| `post_success` | 进入某阶段 |
| `coordinator.stage.completed` | 同上 | 阶段正常完成 |
| `coordinator.stage.failed` | 同上 | 阶段失败（之后通常跟随 `coordinator.job.failed`） |

**Payload**：
```python
class CoordinatorStageData(BaseModel):
    job_id: str
    stage: str                # 阶段名
    duration_ms: int = 0      # completed/failed 填
    error: str = ""           # failed 填
```

**context 阶段归属说明**：Runner pipeline 目前在 `runner/src/runner/pipeline.py` 里 emit `agent.stage.transition("context")`，且 context providers 是在 Runner 内加载 role spec 后执行的 Python fn。按本次规则，context / preparation / finalization 这类阶段事件都归到 `coordinator.stage.*`。有两种落法：

**方案 A（推荐，低成本）**：Runner 内保留 context 执行逻辑，但 emit 事件时直接用 `coordinator.stage.*`。source 段表示逻辑归属（"这是 coordinator 主导的 job 流程的一个子阶段"），不反映物理发射进程。零迁移成本，只改字符串。

**方案 B（物理迁移，中等成本）**：把 context providers 执行从 Runner 迁到 Coordinator。需要：(1) Coordinator 也能 `load_role(bundle_path, role)`，即 bundle 的 Python module loading 要从 Runner 复制到 Coordinator；(2) context 产出的 extra_context 通过 socket / 环境变量 / 文件传给 Agent 容器。好处是物理发射进程和 source 一致；坏处是 bundle 代码要在两个容器内都能加载。

本文档采纳**方案 A**。如果后续需要把 context 真正迁到 Coordinator（例如为了让 context providers 能访问 observation 历史），再做方案 B，事件名不用改。

#### Capability 事件（`coordinator.capability.*`）

type 固定为 `capability`，具体能力名进 data.name。所有 `capability.git.*` 事件删除。

| 事件名 | 说明 |
|---|---|
| `coordinator.capability.completed` | capability setup/finalize 成功 |
| `coordinator.capability.failed` | capability setup/finalize 失败 |

**Payload**：
```python
class CoordinatorCapabilityData(BaseModel):
    job_id: str
    name: str                 # "git", "s3", "observation", ...
    phase: str                # "setup" | "finalize"
    # capability-specific extras go here; schema per capability is open
    details: dict = {}        # e.g. {"commit_sha": "...", "ref": "..."} for git
    error: str = ""           # failed 填
```

`push_skipped` 这种子场景不独立成事件，用 `details.skipped = true` + `details.reason` 表达。

#### Analyzer 事件（`coordinator.analyzer.*`）

Observation 和 analyzer 是同一概念 —— observation 是 coordinator post-success 阶段跑的一批 analyzer fn，整个 source 都合并到 `coordinator`。**删除独立的 `observation` source**。

type 固定为 `analyzer`，分析器名进 data.name，和 capability 同构。

| 事件名 | 说明 |
|---|---|
| `coordinator.analyzer.result` | 单个 analyzer 成功输出结果（name 在 data）|
| `coordinator.analyzer.failed` | 单个 analyzer 失败（name 在 data）|

整个 observation 阶段的起止和整体失败（全局超时、无 analyzer 注册等）用 `coordinator.stage.entered/completed/failed` 表达（`data.stage = "analyzer"`），不再单独立事件类型。

**Payload**：
```python
class CoordinatorAnalyzerData(BaseModel):
    job_id: str
    name: str                 # analyzer 名字
    duration_ms: int = 0
    output: dict = {}         # result 用，analyzer 的输出
    error: str = ""           # failed 用
```

**Trenni 侧 observation 计数**：
- 原：`startswith("observation.")`
- 新：`type == "coordinator.analyzer.result"`

更精确，不会误伤 failed / stage 事件。

#### Job 终态事件（`coordinator.job.*`）

| 现状 | 规范名称 |
|---|---|
| `runtime.job.completed` | `coordinator.job.completed` |
| `runtime.job.failed` | `coordinator.job.failed`（data.stage 标明失败阶段） |

```python
class CoordinatorJobFailedData(BaseModel):
    job_id: str
    task_id: str = ""
    stage: str                # 失败所在阶段
    error: str = ""
    traceback: str = ""
    code: str = ""
```

---

### 3.6 `observation` source 删除

Observation 就是 coordinator 的 analyzer 阶段，不作为独立 source。所有旧 `observation.*` 事件归并：

| 现状 | 规范名称 |
|---|---|
| `observation.<name>` | `coordinator.analyzer.result`（data.name = `<name>`）|
| `observation.analyzer_failed` | `coordinator.analyzer.failed` |
| `observation.stage_timeout` | `coordinator.stage.failed`（data.stage = `"analyzer"`，data.error = `"timeout"`）|

详细定义见 §3.5 Analyzer 事件。

---

### 3.7 `agent` — LLM / 工具调用 / spawn 请求

Runner 容器负责 LLM loop、工具调用、以及向 Orchestrator 请求开新工作（spawn）。阶段事件不再属于 agent。

**spawn 拆成两种语义**（对应两种事件 type）：

| 事件 | 语义 | Agent 负担 |
|---|---|---|
| `agent.job.requested` | 在自己的 parent task 下加 sibling job | 只需 `role` 和可选 `sub_goal`；bundle / target 从 parent job 继承 |
| `agent.task.requested` | 开一个全新 task（独立子问题）| 完整 task spec：`goal` / `role` / `bundle_url` / `workspace_repo` |

这样拆开的原因（见 redesign.md:297 原意 "create child Job(s) under same/new Task" 的两种情形）：
- **planner → N×worker → planner eval** 链条里，workers 和 eval 都是在 **同一 task 下**加 job，不该开新 task（否则 task 终态聚合需要跨 task 关系跟踪）
- 真正独立的子问题才开新 task（Agent 明确知道自己在分派独立工作）
- 两种 type 映射到 agent 侧的两个工具：`spawn_job()` / `spawn_task()`，调用点就强制选择，不用运行时 mode 字段

| 现状 | 规范名称 | 变化 |
|---|---|---|
| `agent.job.started` | `agent.job.started` | 无 |
| `agent.job.completed` | `agent.job.completed` | 无 |
| `agent.job.failed` | `agent.job.failed` | 无 |
| `agent.job.spawn_request` | **拆分**为 `agent.job.requested` + `agent.task.requested` | 见上方双语义说明 |
| `agent.llm.request` | `agent.llm.request` | 无 |
| `agent.llm.response` | `agent.llm.response` | 无 |
| `agent.tool.called` | `agent.tool.called` | 无 |
| `agent.tool.result` | `agent.tool.result` | 加 `kind` 字段（runner PR-2） |
| `agent.stage.transition` | **删除** | 统一到 `coordinator.stage.*` |

**为什么保留为独立事件、不降级为 tool 事件**：
- spawn 是语义上的"开新工作"请求，和 `trigger.manual.received` 地位对等，都流入 Orchestrator 创建 task / job
- 和 `tool.called` 混在一起会污染 tool 统计，且 Orchestrator 无法干净订阅
- 与分层架构**不冲突**：spawn 经 ControlPlane 拉取 → Orchestrator 消费 → （task.requested 时）emit `orchestrator.task.created` → Supervisor 启动 job，**不绕过 task 层**

**`agent.tool.result` payload**：
```python
class AgentToolResultData(BaseModel):
    job_id: str
    tool_name: str
    tool_call_id: str
    success: bool
    output: str
    duration_ms: int | None = None
    kind: Literal["ok", "argument_error", "runtime_error", "timeout", "unknown_tool"] = "ok"
```

**`agent.job.requested` payload**：
```python
class JobRequest(BaseModel):
    role: str
    sub_goal: str = ""         # 可选，给这个 job 的局部 goal
    after: list[str] = []      # 可选依赖：列出本批 requested items 中本 job 要等待的 role / idx，
                               # Orchestrator 用来控制串行/并行启动顺序
    # bundle / target 一律继承 parent job，Agent 不指定

class AgentJobRequestedData(BaseModel):
    job_id: str                # 发起方（parent job，task 归属由 Orchestrator 查表得到）
    jobs: list[JobRequest]
```

**`agent.task.requested` payload**：
```python
class TaskRequest(BaseModel):
    goal: str
    role: str                  # 新 task root job 的 role
    bundle_url: str = ""       # 省略则继承 parent
    workspace_repo: str = ""      # 省略则继承 parent

class AgentTaskRequestedData(BaseModel):
    job_id: str                # 发起方（用于审计 / 继承默认值）
    tasks: list[TaskRequest]
```

**Orchestrator 消费路径差异**：

| 事件 | Orchestrator 处理 |
|---|---|
| `agent.job.requested` | 查 `parent_job.task_id` → 对每项 `add_job_to_state` 到同一 task 下 → emit `orchestrator.job.queued`（未来事件）。**不** emit `orchestrator.task.created` |
| `agent.task.requested` | 对每项新建 `task_id` → emit `orchestrator.task.created` → 建 root job → emit `orchestrator.job.queued` |

**依赖（`after` 字段）**：当前只需要最简形式 —— 同批 requested items 间声明依赖。跨批次或跨 task 的依赖暂不支持，等出现真实需求再升级为 DAG 语义。Supervisor 在 `queued → dequeued(launching)` 的判定里检查前置 job 终态。

**planner-worker-eval 落地示例**：

```text
T1 创建, J1 (planner) 启动
J1 一次 spawn_job:
  - jobs: [
      {role: "worker"},
      {role: "worker"},
      {role: "worker"},
      {role: "planner", sub_goal: "eval", after: ["worker"]},
    ]
→ agent.job.requested（4 个 JobRequest 在 T1 下）
→ Orchestrator 在 T1 下建 J2..J5；Supervisor 先跑 J2..J4（worker），J5 等它们终态后启动
→ J1 完成，J5 完成 → T1 全部 job 终态 → orchestrator.task.completed
```

---

## 4. 事件总览表

| source | type | steps | 说明 |
|---|---|---|---|
| trigger | manual | received | 手动触发 |
| trigger | external | received | 外部触发 |
| trenni | control_plane | started / paused / resumed / terminated | ControlPlane 生命周期（新增）|
| orchestrator | task | created / completed / failed | Task 生命周期 |
| supervisor | job | queued / dequeued / launched / failed / crashed | Job/Pod 生命周期 |
| coordinator | stage | entered / completed / failed | 所有 coordinator 阶段（含 runner 内部阶段、analyzer 整体）|
| coordinator | capability | completed / failed | 所有 capability，name 进 data |
| coordinator | analyzer | result / failed | 单个 analyzer，name 进 data |
| coordinator | job | completed / failed | 整个 job 终态 |
| agent | job | started / completed / failed | Runner 进程级 |
| agent | llm | request / response | LLM 交互 |
| agent | tool | called / result | 工具调用 |
| agent | job | requested | Agent 请求在同 task 下加 sibling job（sub_goal / after 字段）|
| agent | task | requested | Agent 请求开新 task（完整 task spec）|

---

## 5. 变更范围汇总

### 5.1 contracts/events.py

**删除：**
```
SUPERVISOR_COORDINATOR_POST_COMPLETION_CRASH
RUNTIME_JOB_COMPLETED
RUNTIME_JOB_FAILED
AGENT_JOB_SPAWN_REQUEST
AGENT_STAGE_TRANSITION
OBSERVATION_STAGE_TIMEOUT           # 2 段版本
OBSERVATION_ANALYZER_FAILED         # 2 段版本
observation.<name> 动态拼装         # 不再允许
```
（不引入 `capability.*` 或 `observation.*` source 常量；前者并入 `coordinator.capability.*`，后者并入 `coordinator.analyzer.*` + `coordinator.stage.*`）

**保留：** TRIGGER_MANUAL_RECEIVED / TRIGGER_EXTERNAL_RECEIVED、SUPERVISOR_JOB_LAUNCHED / FAILED、ORCHESTRATOR_TASK_*、AGENT_JOB_STARTED/COMPLETED/FAILED、AGENT_LLM_*、AGENT_TOOL_*。

**新增：**
```
TRENNI_CONTROL_PLANE_STARTED       = "trenni.control_plane.started"
TRENNI_CONTROL_PLANE_PAUSED        = "trenni.control_plane.paused"
TRENNI_CONTROL_PLANE_RESUMED       = "trenni.control_plane.resumed"
TRENNI_CONTROL_PLANE_TERMINATED    = "trenni.control_plane.terminated"

SUPERVISOR_JOB_QUEUED              = "supervisor.job.queued"
SUPERVISOR_JOB_DEQUEUED            = "supervisor.job.dequeued"
SUPERVISOR_JOB_CRASHED             = "supervisor.job.crashed"

COORDINATOR_STAGE_ENTERED          = "coordinator.stage.entered"
COORDINATOR_STAGE_COMPLETED        = "coordinator.stage.completed"
COORDINATOR_STAGE_FAILED           = "coordinator.stage.failed"
COORDINATOR_CAPABILITY_COMPLETED   = "coordinator.capability.completed"
COORDINATOR_CAPABILITY_FAILED      = "coordinator.capability.failed"
COORDINATOR_ANALYZER_RESULT        = "coordinator.analyzer.result"
COORDINATOR_ANALYZER_FAILED        = "coordinator.analyzer.failed"
COORDINATOR_JOB_COMPLETED          = "coordinator.job.completed"
COORDINATOR_JOB_FAILED             = "coordinator.job.failed"

AGENT_JOB_REQUESTED                = "agent.job.requested"
AGENT_TASK_REQUESTED               = "agent.task.requested"
```

**新增 payload 模型**：见各层说明中的 dataclass。

**不引入 deprecated alias**：这次是破坏性改动，由于当前 branch 尚未合并主线，直接切到新命名，不留兼容层。

### 5.2 contracts/capability.py

替换为 `CapabilityContext` / `CapabilityResult` 合约（来自 coordinator-main-decouple.md 2.2）：

```python
@dataclass
class CapabilityContext:
    job_id: str
    trenni_url: str
    pod_token: str
    bundle_path: Path
    workspace_path: Path
    role: str

@dataclass
class EventSpec:
    type: str              # must be "coordinator.capability.completed" / "coordinator.capability.failed"
    data: dict             # must conform to CoordinatorCapabilityData

@dataclass
class CapabilityResult:
    ok: bool
    events: list[EventSpec] = field(default_factory=list)
    error: str | None = None

class CapabilityProtocol(Protocol):
    def setup(self, ctx: CapabilityContext) -> CapabilityResult: ...
    def finalize(self, ctx: CapabilityContext) -> CapabilityResult: ...
```

### 5.3 coordinator

- 所有 `runtime.job.*` → `coordinator.job.*`（加 `stage` 字段）
- 所有 `observation.<analyzer_name>` → `coordinator.analyzer.result`，`data.name = analyzer_name`
- `observation.analyzer_failed` → `coordinator.analyzer.failed`
- `observation.stage_timeout` → `coordinator.stage.failed`（`data.stage = "analyzer"`, `data.error = "timeout"`）
- 新增阶段事件 emit：进入/完成/失败每个阶段时发 `coordinator.stage.*`（stages: prepare / capabilities / context / agent_loop / finalize / post_success / analyzer）
- Capability 事件由 coordinator 代 emit（接收 `CapabilityResult.events` 列表，事件名规范为 `coordinator.capability.*`）

### 5.4 runner

- `_emit_stage` 的 `agent.stage.transition` → `coordinator.stage.entered` / `coordinator.stage.completed`（source 段表示逻辑归属，见 §3.5 方案 A）
- 原单一 `spawn` tool 拆成两个工具：`spawn_job(role, sub_goal?, after?)` / `spawn_task(goal, role, bundle_url?, workspace_repo?)`
- `spawn_job` emit `agent.job.requested`，`spawn_task` emit `agent.task.requested`
- `agent.tool.result` 加 `kind` 字段

### 5.5 trenni（Orchestrator / Supervisor / ControlPlane）

**代码层重命名：**
- `trenni/src/trenni/task_manager.py` → `trenni/src/trenni/orchestrator.py`，类名 `TaskManager` → `Orchestrator`
- `trenni/src/trenni/job_manager.py` → `trenni/src/trenni/supervisor.py`，类名 `JobManager` → `Supervisor`
- 导入路径、测试文件、main.py 依赖注入链同步更新

**事件层对齐：**
- `state.py` 所有字符串 match case 按 §3、§4 更新
- Orchestrator 对 `agent.job.spawn_request` 的单一 handler 拆成 `_handle_job_requested` / `_handle_task_requested` 两个分支（前者不创建 task，仅加 sibling job；后者走现有的"新 task + root job"路径）
- Orchestrator 对 `runtime.job.*` 的字符串判断 → `coordinator.job.*`
- Supervisor 的 ready 队列调度增加"前置依赖检查"：`dequeued(launching)` 前验证 `after` 字段中引用的 job 已终态，未满足则 `dequeued(requeue)`
- Supervisor 在 ready 队列入/出/启动三个点 emit `supervisor.job.queued` / `dequeued` / `launched`，`dequeued` 要带 reason
- `control_plane.py` 在启动完成/暂停/恢复/终止时 emit `trenni.control_plane.*`
- `control_plane.py` 观测事件识别改为 `type == "coordinator.analyzer.result"`

### 5.6 pasloe domains

| 文件 | 变动 |
|---|---|
| `pasloe/src/pasloe/domains/jobs.py` | event_types 加 `supervisor.job.queued/dequeued/crashed`、`coordinator.job.completed/failed`。移除 `runtime.*` 前缀路由 |
| `pasloe/src/pasloe/domains/tasks.py` | 无变化 |
| `pasloe/src/pasloe/domains/tools.py` | `detail_tools` 加 `kind` 列（已规划）|
| `pasloe/src/pasloe/domains/observations.py` | 重命名为 `analyzers.py`，event_types 改为 `coordinator.analyzer.result` / `coordinator.analyzer.failed`。表名 `detail_analyzers`，字段含 `analyzer_name`（从 `data.name`）|
| 新增 `pasloe/src/pasloe/domains/stages.py` | `detail_stages`，字段 `job_id`、`stage`、`step`（entered/completed/failed）、`duration_ms`、`error`。消费 `coordinator.stage.*` |
| 新增 `pasloe/src/pasloe/domains/capabilities.py` | `detail_capabilities`，字段 `job_id`、`name`、`phase`、`success`、`error`、`details` (JSONB)。消费 `coordinator.capability.*` |
| 新增 `pasloe/src/pasloe/domains/trenni_lifecycle.py`（可选）| `detail_trenni_events`。消费 `trenni.control_plane.*` |

---

## 6. 执行顺序建议

| 顺序 | 任务 | 依赖 |
|---|---|---|
| 1 | contracts/events.py：删旧、加新 | 无 |
| 2 | contracts/capability.py：新契约 | 无 |
| 3 | pasloe domains：tools.kind、新 stages / capabilities domain、observations.analyzer_name | 1 |
| 4 | coordinator：事件重命名 + 阶段事件 + capability 代 emit + observation 统一 | 1, 2, 3 |
| 5 | runner：stage / spawn / kind 改造 | 1, 3 |
| 6 | trenni：代码对齐重命名 + 事件字符串更新 + JobManager 三段事件 + ControlPlane lifecycle | 1, 4, 5 |
| 7 | 清理测试里残留的旧事件名 | 上述全部 |

---

## 7. 不在本次范围内

- Trenni 状态机中间态事件（`orchestrator.task.accepted` / `orchestrator.job.queued` 等）—— 等 trenni-event-work-items.md 的状态机图完成后再落
- ControlPlane 诊断类事件（poll / drain / backfill）—— 同上
- Observation 门控变量（冷却、阈值）事件化 —— 同上
- Runner 终止协议改造（finish_reason）—— runner-loop-improvements.md PR-1 独立进行
- 跨批次 / 跨 task 的 job 依赖 DAG —— `after` 字段目前仅支持同批 `agent.job.requested` 内部依赖

## 7.1 redesign.md 需要同步修订的位置

- `redesign.md:42` 的"一个 Job 可以请求启动其他 Job"描述 —— 补充"也可以请求新 Task"，对应两类 spawn
- `redesign.md:145` 的 `tools=["bash", "call_script", "spawn"]` —— 拆成 `spawn_job` / `spawn_task`
- `redesign.md:297` 的 `agent.job.spawn_request → create child Job(s) under same/new Task` —— 拆成两行：
  ```
  agent.job.requested   → add sibling Job(s) under parent Task
  agent.task.requested  → create new sibling Task(s) with root Job
  ```
- `redesign.md:748` 的 `agent.job.spawn_request` 事件清单行 —— 替换为两条
- `redesign.md:961` 的 Phase 0 工具清单 —— `spawn` → `spawn_job` / `spawn_task`

---

## 8. 完成标准

- `contracts/events.py` 所有常量和字符串值符合 §4 总览表
- 代码库没有 `runtime.job.`、`agent.stage.`、`agent.job.spawn_request`、`capability.git.`、`observation.`、`supervisor.coordinator_post_completion_crash` 字符串出现（可用 grep 验证）
- Agent 侧有 `spawn_job` / `spawn_task` 两个独立工具，无单一 `spawn`
- 代码库没有 `TaskManager` / `JobManager` 类名或模块引用（全部改名为 `Orchestrator` / `Supervisor`）
- Pasloe 所有新 domain 路由对齐，detail 表能正确 extract
- Trenni 代码层类名 / 模块名与 source 段对齐（`Orchestrator` / `Supervisor`）
- 同一类事情（analyzer、capability、stage）通过固定 type + data.name 区分，不再动态拼 event type
- Trenni state replay 测试通过

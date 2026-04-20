# Yoitsu v2 系统设计

**状态**: Draft (rev 3)  
**日期**: 2026-04-19  
**前置讨论**: 基于 v1 三次实验与重构的经验总结  
**rev 2 变更**: 删除 Trace 独立概念（沿用 v1 领域表模型）；Phase 0 直接从 Podman 起步；Bundle 必须远程 git repo 通过 clone 获取；Job wall-clock 超时（放宽至 8h）；清理 §2/§7 事件命名一致性；analyzer 幂等键简化  
**rev 3 变更**（同步至代码与 docs/）：事件 taxonomy 落地（source.type.step，`runtime.job.*`→`coordinator.job.*`，`observation.*`→`coordinator.analyzer.*` + `coordinator.stage.*`，`capability.*`→`coordinator.capability.*`，`agent.stage.transition` 删除，`agent.job.spawn_request` 拆成 `agent.job.requested`/`agent.task.requested`，`supervisor.coordinator_post_completion_crash`→`supervisor.job.crashed`，新增 `supervisor.job.queued/dequeued` 与 `trenni.control_plane.*`）；Trenni 重构为三层（ControlPlane / Orchestrator / Supervisor），容器原语 API 归 Supervisor；Capability 新契约 `setup(ctx)/finalize(ctx) -> CapabilityResult`；Runner 终止改为 `finish_reason` + `ToolResult.kind`；Phase 2 full closure 已验收

---

## 1. 创始原则

以下五条原则来自 v1 的实验结论，是新系统设计的不可违背约束。

### P1. 自主性的凭依是随时可以重建的历史

Agent 的自主性不依赖一颗持续运转的大脑，而依赖一条完整的、可随时重放的事件流。任何不在事件流中的中间状态，都不应对后续决策产生影响。

**推论**：系统中必须有且仅有一个因果权威——Event Store。

### P2. 演化的保证不能内置

Runtime 自身不应试图自我演化。演化的触发、决策和执行由外部控制器（Scheduler）驱动，Runtime 作为被调度的执行单元存在。

**推论**：Scheduler 和 Runner 是独立进程/容器，通过 Event Store 解耦。

### P3. 演化的前提是看到

没有观察就没有演化。系统必须事无巨细地记录执行过程——包括 LLM 的每次调用、每次工具执行、每次决策。这些记录是后续 observation 分析和演化决策的输入。

**推论**：所有 LLM 交互和工具调用都作为 Event 入库（按 domain 分 detail 表，详见 §3.1），不另设 Trace 概念。

### P4. 演化的结果需要沉淀到代码

Observation 和改进不能只是事件流中的标注——它们必须体现为可执行代码的变更。代码变更 = git commit，可 diff、可 revert、可 blame。

**推论**：Bundle 是 git 仓库。演化 = git commit。

### P5. 单 agent 无法自举

一个 agent 无法同时执行任务和改进自己的执行方式。多 agent 协作（planner、worker、evaluator、optimizer、implementer）是实现自举的必要结构。

**推论**：系统支持 spawn()，一个 Job 可以在同一 Task 下请求启动其他 Job（`agent.job.requested`，sibling 扩展），也可以请求开一个独立的新 Task（`agent.task.requested`，完整 task spec）。

---

## 2. 核心概念

系统由 6 个核心概念构成。这 6 个概念是架构讨论的词汇表；其他任何术语都是实现细节，不应出现在架构层面的讨论中。

### 2.1 Event

带时间戳的不可变记录。系统的唯一因果权威。所有状态变更——从 Trigger、Job 生命周期到 LLM/Tool 交互、领域事件——都表达为 Event。

```
{id, source_id, type, ts, data}
```

**属性**：
- Append-only，不可修改、不可删除
- 按 `ts` + `id`(UUID7) 单调有序
- 每个 Event 归属一个 source（产出它的组件）
- `type` 命名约定：`<layer>.<domain>.<state>`（如 `agent.llm.request`、`supervisor.job.launched`、`factorio.rcon.sent`）
- 按 `type` 的第二段（domain）映射到领域 detail 表（§3.1），提供领域级索引与统计；`data` 保留完整 JSON 作为唯一真相

> **No separate Trace table.** 系统只有一类记录——Event。v1 中 "Trace" 的详细数据由 detail 表（如 `detail_llm`、`detail_tools`）承载，不再作为独立概念出现在架构词汇表中。

### 2.2 Task

实现某个目标的语义单元。一个 Task 包含 1 或多个 Job。

```
{task_id, goal, bundle, state, jobs[]}
```

**状态机**：

```
pending → active → completed
                 → failed
```

- `pending`：已创建，尚未有 Job 启动
- `active`：至少一个 Job 在运行
- `completed` / `failed`：由最后一个 Job 的语义结果决定（如 eval Job 的判断）

**典型场景**：
- 单 Job Task：一个 trigger 直接产生一个 Job
- 多 Job Task：worker → eval → (可能) retry/optimizer/implementer
- Planner Task：planner Job spawn 多个子 Task

### 2.3 Job

一次性执行单元。有明确的开始和结束，运行在独立的 Pod 中，产出 Event 序列。

```
{job_id, task_id, role, bundle, bundle_sha, goal, state}
```

**核心性质**：
- **无状态**：所有输入来自 Event Store + Bundle + Goal
- **一次性**：执行完毕即销毁
- **可复现**：相同的 (bundle_sha, events, goal) 应产出相同结果
- **隔离**：运行在独立的 Pod 内

**Pod 内部结构**：每个 Job 的 Pod 包含多个容器（详见 §6）：

| 容器 | 角色 |
|------|------|
| Coordinator | 通用镜像，加载 bundle capabilities，编排 Pod 内部生命周期 |
| Agent | LLM + 工具，执行任务核心逻辑 |
| Sidecar (动态) | 领域服务（如 Factorio server），由 capability setup 阶段通过 Trenni 容器原语 API 动态创建 |

### 2.4 Bundle

一个独立的 git 仓库，包含一组为某类任务服务的可演化代码。Bundle 是配置、调度、观测的基本单位。

```
bundle-repo/
├── bundle.yaml          # 元数据 + 环境声明
├── roles/               # 角色定义
├── prompts/             # LLM 系统提示
├── tools/               # 自定义工具
├── contexts/            # 上下文组装器
├── capabilities/        # 环境管理 (setup/finalize)
├── scripts/             # 领域脚本 (如 Lua)
├── observations/        # 后置分析器
└── artifacts.yaml       # 大文件 S3 引用清单
```

**单长期分支 + 临时工作分支模型**：Bundle 只有 `main` 一个长期分支；并发 Job 在 `job/<job_id>` 临时分支上工作，合并回 main 后删除。Pod 提供完整的隔离边界，不通过分支区分信任等级。代码质量管理通过 PR review 实现，不依赖分支策略。

**详见 §5。**

### 2.5 Role

Bundle 中的一个角色定义，决定一个 Job 的完整行为：使用什么 system prompt、提供什么工具、如何组装上下文片段，以及可选的 preparation/finalization 钩子。

```python
from yoitsu_contracts.bundle import JobSpec, role

@role(name="worker", description="Main task worker")
def worker() -> JobSpec:
    return JobSpec(
        system_prompt="prompts/worker.md",           # 路径或字面量
        tools=["bash", "call_script",                # 内置 + bundle 工具
               "spawn_job", "spawn_task"],           # 两种 spawn 语义对应两个工具
        context_sections=["task_history",            # bundle contexts/ 中的 provider
                          "script_catalog"],
        preparation_fn=None,                         # 可选
        finalization_fn=None,                        # 可选
    )
```

**Role 是 Job 行为的唯一配置来源。** Scheduler 不决定 Job 用什么 prompt 或什么工具——这些都由 Bundle 中的 Role 定义。

> Phase 1 起 Role 可能扩展 `capabilities=[...]`（或沿用 bundle.yaml 里的 bundle 级 capabilities 声明）来触发 Coordinator 的 sidecar 拉起；Phase 0 的 Role 不含此字段。

### 2.6 Scheduler

事件消费者 + 调度决策者 + 容器原语提供者。消费 Event Store 的事件流，做出调度决策（启动 Job、终结 Task），管理 Pod 生命周期，并暴露容器原语 API 供 Pod 内的 Coordinator 调用。

**职责边界**：

| Scheduler 做 | Scheduler 不做 |
|---|---|
| 消费事件流，维护 Task/Job 状态 | 执行 bundle 的 Python 代码 |
| 读取 bundle.yaml 获取 capability 白名单 + 资源 envelope | 理解 bundle 的 role/tool/prompt |
| 创建 Pod + 启动 Coordinator 容器 | 知道 Pod 内会起哪些 sidecar（由 capability 动态决定） |
| 暴露容器原语 API (start/stop/status) | 做 S3 操作 |
| 检测 Pod 终态，supervisor 层兜底 emit | 做 git clone/push |
| 按三层证据合成 Task 状态 | 解释 bundle 业务语义 |
| 处理 spawn 请求，创建新 Job | 跑 observation analyzer（由 Coordinator 在 Pod 内执行，§8） |

---

## 3. 系统组件

### 3.1 Pasloe (Event Store)

系统的因果权威。持久化所有 Event 的独立服务。沿用 v1 的**领域表模型**：单一 append-only 主表 + 按领域派生的 detail 表。

**核心接口**：

```
append(event) → event_id            # 主表插入 + 同事务写 detail
query(filters) → [events]           # 按时间/类型/source 查主表
query_domain(domain, filters)       # 按领域 detail 查询（含领域专属过滤+统计）
```

**物理表**：

| 表 | 内容 |
|---|---|
| `sources` | source 注册：每个产出 event 的组件（runner、coordinator、trenni、ingress-adapter）注册 id + metadata |
| `events` | 主表，append-only。字段 `{id(UUID7), source_id FK, type, ts, data JSONB}`，索引 `(ts)`、`(source_id)`、`(type)` |
| `detail_jobs` | `*.job.*` 的领域扩展列（layer, state, task_id, job_id, role, …；覆盖 `supervisor.job.queued/dequeued/launched/failed/crashed`、`agent.job.started/completed/failed/requested`、`coordinator.job.completed/failed`）|
| `detail_tasks` | `*.task.*` 的扩展列（`orchestrator.task.*`、`agent.task.requested`）|
| `detail_stages` | `coordinator.stage.*` 的扩展列（stage, step ∈ {entered, completed, failed}, duration_ms, error）|
| `detail_capabilities` | `coordinator.capability.*` 的扩展列（name, phase ∈ {setup, finalize}, success, error, details JSONB）|
| `detail_analyzers` | `coordinator.analyzer.*` 的扩展列（analyzer_name, step ∈ {result, failed}, duration_ms, output JSONB, error）|
| `detail_llm` | `agent.llm.*` 的扩展列（model, state, iteration, input/output_tokens, duration_ms, cost_estimate…）|
| `detail_tools` | `agent.tool.*` 的扩展列（tool_name, tool_call_id, state, success, duration_ms, **kind** ∈ {ok, argument_error, runtime_error, timeout, unknown_tool}）|
| `detail_trenni_events` | `trenni.control_plane.*` 的扩展列（step, reason, tasks_known, jobs_known），可选 |
| `detail_<bundle>` | bundle 定义的领域 detail 表（如 `detail_factorio_rcon`），由 bundle 注册 ingestor |
| `ingress_events` | 外部事件入站 outbox（幂等 + retry + lease），与 v1 一致 |
| `outbox_events` | 投射/webhook 投递 outbox（pipeline + lease + retry），与 v1 一致 |

**领域 detail 表的约定**：
- `event_id` = `events.id` 的外键主键（每个 event 至多一条 detail 行）
- 按 `event.type` 的第二段（domain/type 段）路由到对应 detail 表
- `state` 字段 = `event.type` 的最后一段（如 `agent.llm.request` → state=`request`；`supervisor.job.launched` → state=`launched`；`coordinator.stage.entered` → state=`entered`）
- "同一类事情的不同实例"（如不同 analyzer、不同 capability）不进 event type，进 `data.name` + detail 表列，过滤统计用 `WHERE type = '...' AND data->>'name' = '...'`
- 派生/聚合列（如 LLM 的 `cost_estimate`）在入库时计算，query 时直接读
- `data` 字段仍是唯一真相；detail 表只是加速索引和统计

**服务形态**：
- 后端：PostgreSQL（dev/test 也支持 SQLite）
- 独立服务进程，HTTP API（FastAPI）
- 沿用 v1 的 Ingress + Outbox 两段式入站/出站，保证幂等 + 可重试

**HTTP 映射**：

```
POST /events                        # append；带 idempotency_key 支持入站去重
GET  /events?since=&type=&source=&cursor=&limit=
GET  /<domain>?job_id=&state=&...   # 领域过滤（detail 表 + events join）
GET  /<domain>/stats?...            # 领域聚合
POST /sources                       # 注册 source
```

`GET /events` 的 cursor + `since` 对应 §3.4 Scheduler 的 poll 语义；cursor 是消费者侧状态，Pasloe 不持久化。

**不含**（与 v1 相比略作精简）：
- 不强制订阅/webhook 推送——Trenni 主动 poll（v1 的 Outbox/Webhook 表保留，作为可选投递通道，非 Scheduler 主路径）
- 不再有"Trace 表"——领域详情用 detail 表表达

**外部事件接入**（如 GitHub webhook）：作为独立的 **Ingress Adapter** 服务实现，POST 到 `/ingress` 写入 `ingress_events`，Pasloe 的入站 worker 负责 promote 到 `events` + detail。每个外部来源一个 Adapter。

### 3.2 Coordinator (Pod 内编排器)

通用镜像。每个 Job Pod 启动的第一个容器。负责加载 Bundle 的 capabilities，编排 Pod 内部的完整生命周期。

**Coordinator 是 Pod 内唯一有全局视野的容器**——它知道需要哪些 sidecar、如何准备 workspace、何时启动 Agent、如何收尾。

**职责**：

| 阶段 | Coordinator 做什么 |
|------|-------------------|
| **Prepare** | git clone bundle/target repo → 共享 volume |
| | 读 artifacts.yaml → 通过 S3 下载大文件 → 共享 volume |
| | 加载 capabilities/ 中的 setup fn 并执行——capability 自行决定是否通过 Trenni 容器原语 API 拉起 sidecar 容器，并阻塞至 ready |
| | 通过 Trenni 容器原语 API 启动 Agent 容器 |
| **Wait** | 等待 Agent 完成（unix socket） |
| **Finalize (coordinator/finalize 层)** | 加载 capabilities/ 中的 finalize fn |
| | 读取 Agent 的 git commit，检测 artifacts.yaml 变更 |
| | 新增/变更的大文件 → hash 校验 → 上传 S3 |
| | git push (bundle repo + target repo) |
| | Emit `coordinator.job.completed` / `coordinator.job.failed` 到 Pasloe（Job 终态在此固化；failed 带 `data.stage` 标明失败阶段） |
| **Finalize (post-success 软阶段)** | 仅在 emit `coordinator.job.completed` 后执行 |
| | 加载 observations/ 中的 analyzer，逐个跑 → emit `coordinator.analyzer.result`（`data.name` 区分 analyzer） |
| | analyzer 失败仅记 `coordinator.analyzer.failed`，不影响 Job 终态 |
| | 整体超时（默认 30s）→ emit `coordinator.stage.failed`（`data.stage = "analyzer"`，`data.error = "timeout"`） |
| | 退出 → 触发 Pod 终结 |

**阶段事件**：coordinator 在 prepare / capabilities / context / agent_loop / finalize / post_success / analyzer 每个阶段的进入、完成、失败都 emit `coordinator.stage.entered/completed/failed`（`data.stage` 标明阶段）。`context` 阶段虽然物理上在 Runner 进程内执行（方案 A：source 段表示逻辑归属而非物理发射进程），事件仍用 `coordinator.stage.*`。

**Capability 事件代发**：capability 的 setup/finalize 不再直接 emit 事件——它们返回 `CapabilityResult(ok, events, error)`（新契约，见下），coordinator 负责逐条 emit `coordinator.capability.completed/failed`（`data.name` 为 capability 名，`data.phase ∈ {setup, finalize}`）。

**关键设计**：Coordinator 镜像本身是通用的（包含 git、S3 client、Python runtime），具体行为由 Bundle 的 `capabilities/` 目录中的代码决定。

**Capability 新契约**（详见 `contracts/capability.py`）：

```python
@dataclass
class CapabilityContext:
    job_id: str; trenni_url: str; pod_token: str
    bundle_path: Path; workspace_path: Path
    role: str; bundle_repo: str; workspace_repo: str
    bundle_sha: str; agent_result: Any = None  # finalize 才有

@dataclass
class CapabilityResult:
    ok: bool
    events: list[EventSpec] = field(default_factory=list)
    error: str | None = None

def setup(ctx) -> CapabilityResult: ...
def finalize(ctx) -> CapabilityResult: ...
```

- capability 不持有 emitter，**只返回事件规格**；coordinator 代 emit。失败时 `ok=False`，coordinator emit `coordinator.capability.failed` 并抛 `CapabilityError`。
- capability 副作用发生后应立即把对应事件 append 到本地 `events` 列表再返回，避免后续 capability 崩溃时丢事件。
- Bundle 内独立 git repo 下的 `capabilities/*.py` 随 bundle_sha 版本化；coordinator 不提供 built-in capability registry。

### 3.3 Agent (Job 执行器)

运行在 Pod 内的任务执行容器。由 Coordinator 通过 Trenni API 启动。专注于 LLM 调用和工具分派。

**输入**：

| Phase | Bundle 代码 | Target 仓库 | Artifact 大文件 | Goal / 配置 |
|-------|------------|------------|----------------|-------------|
| Phase 0 (Runner 容器) | `/workspace/bundle`（Runner 自行 `git clone <BUNDLE_URL>` 写入，只读） | `/workspace/target`（Runner `git clone` 写入） | 无 | 环境变量：`BUNDLE_URL`、`TARGET_URL`、`ROLE`、`GOAL`、`PASLOE_URL`、`OPENAI_API_KEY` |
| Phase 1+ (Pod) | `/volumes/bundle`（只读，Coordinator clone） | `/volumes/target`（Coordinator clone，Agent 读写） | `/volumes/artifacts`（Coordinator S3 下载） | 同上 + `S3_ENDPOINT`、`TRENNI_API_URL` |

无论 Phase，**bundle 始终通过 `git clone <远程 URL>` 获取**（详见 §5），不接受宿主挂载或本地路径直接挂入容器。

**输出**：
- Event 序列（写入 Pasloe `events` + 对应 `detail_*` 表）
- Git commits（在 target workspace 中 commit；Phase 0 由 Runner 直接 push，Phase 1+ 由 Coordinator 负责 push）
- artifacts.yaml 更新 + 新文件放入 artifacts 目录（Phase 1+ 由 Coordinator 上传 S3）

**Agent 的 4 阶段流水线**详见 §4。

**LLM 调用层**：
- 只支持 OpenAI 兼容接口（OpenAI SDK 直调）
- 接口设计预留扩展性，但不预实现多 provider

**终止协议**：Agent loop 靠 `finish_reason` 判定退出——`response.tool_calls == []` 且 `response.finish_reason == "stop"` → 结束，不再依赖 "两轮无 tool" 的 idle 启发式。若 `finish_reason == "tool_calls"` 但解析出空 `tool_calls`（SDK 解析异常），回注一条 user 消息要求 retry 并继续 loop。

**Tool 结果分类**：`agent.tool.result` 的 `data` 带 `kind ∈ {ok, argument_error, runtime_error, timeout, unknown_tool}`。前置 schema 校验不通过时 `kind="argument_error"` 且 func 不被调用；`_bash` 超时 `kind="timeout"`；未知工具 `kind="unknown_tool"`。发给 LLM 的 `content` 前缀携带 `[argument_error]` / `[runtime_error]` / `[timeout]`，帮模型区分"传参错"和"工具挂"。

**阶段事件归属**（方案 A）：Runner 进程内执行的 preparation / context / agent_loop / finalization 四阶段 emit 的事件 **source 段用 `coordinator`**（`coordinator.stage.entered/completed/failed`），因为这是 coordinator 主导的 job 流程的子阶段；source 段表达逻辑归属，不反映物理发射进程。零迁移成本，不影响 Agent 容器的独立性。

### 3.4 Trenni (Scheduler)

事件驱动的调度引擎，**三层自下而上包装**——每层只暴露自己的语义，下层细节对上层封死，命令向下、事实向上。

```
┌──────────────────── Trenni 进程 ─────────────────────┐
│                                                      │
│  ControlPlane  ──  外部 I/O (Pasloe client, API)    │
│      │                                               │
│      ↓ 命令                     ↑ 事件订阅           │
│                                                      │
│  Orchestrator  ──  Task/Job 语义调度                │
│      │         (原 TaskManager)                      │
│      ↓ 命令                     ↑ 事件订阅           │
│                                                      │
│  Supervisor    ──  Pod 生命周期 + 容器原语 API      │
│                (原 JobManager)                       │
│                                                      │
└──────────────────────────────────────────────────────┘
```

#### 3.4.1 Supervisor（底层，原 JobManager）

拥有 runtime adapter（Podman）与 Pod 级别的一切：

- 维护 Job 状态（pending / queued / active / completed / failed）
- 暴露给 Orchestrator 的 API：`start_job` / `destroy_job` / `query_job`
- 暴露给 Pod 内 Coordinator 的**容器原语 API**（HTTP，pod_token 鉴权）——见 §6.4
- emit `supervisor.job.queued`、`supervisor.job.dequeued(reason ∈ {launching, conditions_lost, cancelled, requeue}, wait_ms)`、`supervisor.job.launched`、`supervisor.job.failed`、`supervisor.job.crashed`
- 终态兜底：Pod 退出后短窗口（默认 30s）扫 Pasloe——若 job 没有 `coordinator.job.*` / `agent.job.failed` 终态 → emit `supervisor.job.failed`（带环境证据）；若已有 `coordinator.job.completed`（异常发生在 post-success 软阶段）→ 仅 emit `supervisor.job.crashed`（诊断），不改终态
- runtime 退出码、容器名、镜像选择细节完全封死，不向上暴露

#### 3.4.2 Orchestrator（中层，原 TaskManager）

拥有 Task 状态机与 Task→Job 关系。只调 Supervisor 接口，不直接接触 runtime：

- 维护 task 表、task→jobs[] 映射、`_emitted_task_events` 去重集
- 消费事件：
  - `trigger.manual.received` / `trigger.external.received` → 建 Task + root Job → 调 `Supervisor.start_job(...)` → emit `orchestrator.task.created`
  - `agent.job.requested`（sibling 扩展）→ 查 `parent_job.task_id` → 在同一 Task 下加 job → **不** emit `orchestrator.task.created`
  - `agent.task.requested`（独立子问题）→ 新建 Task → emit `orchestrator.task.created` → 建 root job
  - `coordinator.job.completed/failed`、`agent.job.failed`、`supervisor.job.failed/crashed` → 三层证据合成 Job/Task 终态（§7.3）
  - `coordinator.analyzer.result` → 累积计数；达阈值 spawn Review Task（§8.2）
- emit `orchestrator.task.created/completed/failed`
- 依赖（`JobRequest.after`）：同批 `agent.job.requested` 内部声明依赖；Supervisor 在 ready 队列 `queued → dequeued(launching)` 的判定里校验前置 job 终态，未满足则 `dequeued(requeue)`。跨批次 / 跨 task 的 DAG 暂不支持
- 业务逻辑纯函数化：所有决策通过 `_pending_emissions` 队列向上 ControlPlane 汇报，Orchestrator 自身无 HTTP 依赖，可在无 Pasloe 情况下单测

#### 3.4.3 ControlPlane（顶层，新增）

唯一拥有 Pasloe client 与 HTTP API：

```
_tick():
    events = pasloe.poll_events(since=cursor)
    orchestrator.process_events(events) → _drain()
    orchestrator.launch_ready_jobs()    → _drain()
    _backfill_expired_pods()             → _drain()    # 30s 窗口兜底
    orchestrator.emit_pending_task_terminals() → _drain()
    cursor = latest_event_id
```

- state rebuild：启动时 `rebuild_state()` 按 500 条批次拉全量事件流，喂 `orchestrator.replay(events)`（replay 期间下层禁止副作用：不调 Supervisor、不产事件）
- backfill：对 Pod 已退出但终态未定的 job，调 `pasloe.query_job_events(job_id)` → `orchestrator.handle_backfill_result(job_id, event_types, exit_code)` 做兜底判定
- emission drain：每一阶段操作完调 `_drain()` 把下层累积的 `_pending_emissions` 刷到 Pasloe
- lifecycle emit：启动完成 `trenni.control_plane.started`；暂停/恢复/终止 emit `paused/resumed/terminated`
- ControlPlane **不**推导 task/job 语义，**不**直接接触 runtime

#### 3.4.4 重放顺序

重放严格**自上而下**：ControlPlane 读 Pasloe → 进入 replay 模式 → 分发事件给 Orchestrator.replay() → Orchestrator 在遇到 job 事件时调 Supervisor.replay() → 各层重建 `_emitted_*` 去重集（避免重启后重发终态）→ 各层依次退出 replay 模式开始处理新事件。

**不再要求 Supervisor 从主表全量 replay 推 runtime 状态**——Supervisor 的 Pod 运行期状态由 Podman 直接查询恢复；replay 只用于重建 emission 去重集。

#### 3.4.5 Job 启动流程（Trenni 侧）

1. Orchestrator 决定创建 Job → emit `supervisor.job.queued`（Supervisor 入队）
2. Supervisor `dequeued(launching)` → 创建 Pod + 共享 named volumes → emit `supervisor.job.launched`
3. 启动 Coordinator 容器（env：`BUNDLE_REPO / TARGET_URL / JOB_ID / TASK_ID / ROLE / GOAL / PASLOE_URL / S3_ENDPOINT / POD_ID / POD_TOKEN / POD_BUNDLE_VOL / POD_TARGET_VOL / POD_COMMS_VOL / POD_TRENNI_URL`）
4. 等 Coordinator 退出（= Pod 终结）
5. 终态兜底（见 §3.4.1）
6. 回收 Pod
7. Orchestrator 根据三层证据合成 Task 终态（§7.3）

**状态管理**：Task/Job 状态从 Event Store 重建，Trenni 不持独立持久化状态。Phase 1 全量 replay；Phase 2+ 引入 snapshot（见附录 B.1）。

---

## 4. Job 四阶段流水线

Agent 容器内部执行以下 4 个阶段。此时 Coordinator 已完成 workspace 准备、sidecar 启动等工作。

```
┌──────────────┐    ┌──────────────┐    ┌──────────────┐    ┌────────────────┐
│  Preparation │ →  │   Context    │ →  │  Agent Loop  │ →  │ Finalization   │
│  环境就绪确认 │    │  LLM 上下文  │    │  LLM + 工具  │    │  产物提交      │
└──────────────┘    └──────────────┘    └──────────────┘    └────────────────┘
```

### 4.1 Preparation

**目的**：确认运行环境就绪，执行 Job-side 初始化。

Coordinator 已完成重型准备（git clone、S3 download、sidecar 启动）。Agent 的 Preparation 阶段负责：

- 检查 bundle workspace 可读
- 检查 target workspace 可写（如有）
- 确认外部服务可连接（如 RCON bridge 通过 localhost）
- 执行 Role 定义的 `preparation_fn`（Job-side 初始化逻辑）

**错误处理**：Preparation 失败 → Job 立即失败，不进入 Agent Loop。

### 4.2 Context

**目的**：组装 LLM 所需的完整上下文。

基于 Role 配置产出：
- System prompt：来自 Bundle 的 `prompts/`（Role 里用路径引用，或直接给字面量）
- 上下文片段：按 `JobSpec.context_sections` 列出的名字，依次调用 Bundle `contexts/` 里 `@context_provider` 修饰的函数，拼接其返回值
- 工具列表：按 `JobSpec.tools` 从 built-in 和 Bundle `tools/` 解析

**性质**：
- 纯只读数据组装，无副作用
- Context provider 是**最值得演化的部分之一**——好的 context = 更少 token、更准确决策、更低 cost

### 4.3 Agent Loop

**目的**：LLM 循环 + 工具调度。核心执行阶段。

```
t_start = now()
while not done:
    if now() - t_start > job_wall_clock_budget:
        raise JobTimeoutExceeded
    response = llm.chat(messages, tools)
    event.emit(agent.llm.request / agent.llm.response)
    if response.tool_calls:
        for call in tool_calls:
            result = dispatch(call)                    # 前置 schema 校验 → argument_error 不进 func
            messages.append(result)                    # content 前缀带 [argument_error]/[runtime_error]/[timeout]
            event.emit(agent.tool.called / agent.tool.result)  # data.kind 分类
    elif response.finish_reason == "stop":
        done = True; summary = last_assistant_text
    elif response.finish_reason == "tool_calls":       # SDK 解析异常：声明调工具但 tool_calls 空
        messages.append(user("Please retry using the proper tool calling API."))
```

**退出条件**：
- `response.tool_calls == []` 且 `response.finish_reason == "stop"` → 正常终止
- 达到最大迭代次数 (`max_iterations`，默认 30) → `status="partial"`
- 达到 Job wall-clock 超时 (`job_timeout_seconds`，默认 **8 小时**；Bundle 可在 bundle.yaml 或 Role 粒度覆盖) → emit `agent.job.failed`

> finish_reason 是协议层面的确定信号，不再依赖"两轮无 tool"的 idle 启发式或模型自觉调用 `complete()`。

> Job wall-clock 超时放得很宽（默认 8h）——目的是兜底失控 agent，不是限制正常任务。短任务可以跑完，长任务（如大规模 Factorio 脚本调试）也有足够空间。超时 → emit `agent.job.failed`，Coordinator 接力走 finalize 失败路径。

### 4.4 Finalization

**目的**：提交执行产物，准备收尾数据。

执行 Role 定义的 `finalization_fn`：
- 在 target workspace 中 git commit（Phase 0 由 Runner 同时 push；Phase 1+ 由 Coordinator 接手 push）
- 新产出的大文件放入 artifacts 目录，更新 artifacts.yaml，一并 commit（Phase 1+）
- **Hallucination gate（可选）**：Role 可声明 `require_commit=True`，要求 finalize 阶段必须产出至少一个 commit；违反则 Job 失败。对 planner/evaluator 等本来不产 commit 的 Role，默认关闭。
- Phase 1+：通过 unix socket 通知 Coordinator："Agent 完成"，附带退出状态和 metadata

**Agent 不负责**（Phase 1+）：S3 上传、emit `coordinator.job.completed`、跑 observation analyzer——这些由 Coordinator finalize 完成（含 coordinator/finalize 层 + post-success 软阶段，详见 §3.2、§8.1）。

**Phase 0 简化**：没有 Coordinator，Runner 直接完成：git push bundle/target、emit `agent.job.completed`；没有 S3、没有 observation。

---

## 5. Bundle 模型

### 5.1 Bundle 仓库结构

**Bundle 是一个远程 git 仓库——Runner/Coordinator 始终通过 `git clone <URL>` 拉取，不接受宿主路径挂载或本地目录直接喂入容器。**即使开发期调试本地改动，也必须 `git push` 到一个可 clone 的远端（可以是 localhost 上的裸仓或局域网 gitea）后，再由 Runner clone。

```
factorio-bundle/                         (git repo)
├── bundle.yaml              # 元数据 + 环境声明
├── artifacts.yaml           # 大文件 S3 引用清单 (Phase 1+)
├── roles/                   # 角色定义 (Python)           [Phase 0 必需]
│   ├── worker.py
│   ├── planner.py
│   ├── evaluator.py
│   └── implementer.py
├── prompts/                 # LLM 系统提示 (Markdown)     [Phase 0 必需]
│   ├── worker.md
│   └── evaluator.md
├── tools/                   # 自定义工具 (Python)         [Phase 0 可选]
│   └── call_script.py
├── contexts/                # 上下文组装器 (Python)       [Phase 0 可选]
│   ├── task_history.py
│   └── script_catalog.py
├── capabilities/            # 环境管理 (Python)           [Phase 1+]
│   ├── rcon_bridge.py       # setup: 启动/验证 RCON; finalize: 清理
│   └── git_workspace.py     # setup: workspace 准备; finalize: commit 检查
├── scripts/                 # 领域脚本                    [bundle 自定义]
│   └── scan_resources.lua
└── observations/            # 后置分析器 (Python)         [Phase 2+]
    ├── tool_repetition.py
    └── budget_variance.py
```

**Phase 0 最小 Bundle**：`roles/` + `prompts/` 即可。其他目录在相应 Phase 引入。

### 5.2 bundle.yaml

```yaml
name: factorio
description: "Factorio 游戏自动化任务 Bundle"

default_role: worker

# 环境声明
environment:
  # capabilities: Coordinator 加载并执行；capability 内部决定是否动态拉起 sidecar 容器
  capabilities:
    - rcon_bridge
    - git_workspace

  # 资源 envelope：Pod 运行期的资源上限和允许启动的镜像白名单
  # Trenni 在容器原语 API 调用时按此做授权
  envelope:
    allowed_images:
      - "factorio/factorio:*"
    cpu_limit: "2"
    memory_limit: "4Gi"

# 调度
scheduling:
  max_concurrent_jobs: 1

# Observation
observation:
  analyzers:
    - tool_repetition
    - budget_variance
  accumulate: 20
  cooldown_minutes: 30
```

### 5.3 artifacts.yaml

```yaml
# 大文件 S3 引用清单
# Agent 更新此文件 + commit；Coordinator 根据变更上传 S3 + push

artifacts:
  factorio-save:
    s3_uri: "s3://yoitsu-artifacts/factorio/saves/sha256-abc123.zip"
    content_hash: "sha256:abc123..."
    updated_by: "job-xyz-worker"
    updated_at: "2026-04-16T12:00:00Z"
    size_bytes: 52428800

  training-data:
    s3_uri: "s3://yoitsu-artifacts/factorio/data/sha256-def456.json"
    content_hash: "sha256:def456..."
    updated_by: "job-abc-worker"
    updated_at: "2026-04-15T08:00:00Z"
    size_bytes: 1048576
```

**数据流**：
- **读取**：Coordinator setup 阶段读此文件 → 从 S3 下载 → 放入 /volumes/artifacts
- **写入**：Agent finalize 阶段将新文件放入 /volumes/artifacts，更新此文件，git commit
- **上传**：Coordinator finalize 阶段 diff 此文件变更 → 读新文件 → 校验 hash → 上传 S3 → git push

### 5.4 单长期分支 + 临时工作分支模型

Bundle 只有 `main` 一个长期分支；并发 Job 在 `job/<job_id>` 临时分支上工作，合并回 main 后删除。Pod 提供完整的容器级隔离边界，不通过多分支区分信任等级。

> Bundle 是**远程 git repo**（§5.1）；所有 clone/push 都走 HTTPS 或 SSH，不走宿主挂载。Phase 0 的 Runner 直接 push 到 remote，Phase 1+ 由 Coordinator push。

```
factorio-bundle (git repo)
│
├── main branch ← 唯一的长期分支
│   · 人类 commit: 初始设计、重大调整
│   · Agent commit: implementer Job 推送的演化变更
│   · 质量管控: 通过 PR review 或 observation 对比
│
└── 演化操作:
    · git log           → 所有演化步骤
    · git diff HEAD~5   → 审查近期变更
    · git revert <sha>  → 回滚不良演化
    · git blame          → 追踪变更来源
```

**并发 Job 的临时分支**：多个 Job 并发工作同一 bundle 时，各 Job 在 `job/<job_id>` 临时分支上 commit，由 implementer 或人类 review 后合并到 main（PR 模式）。main 始终是唯一的长期分支，临时分支合并后删除。

### 5.5 Branch + PR lifecycle

在 branch+PR 模式下，每个 Job 的 git 生命周期固定为：

1. **setup**：Coordinator / git capability 检出或创建 `job/<job_id>` 工作分支，Agent 只在该分支上提交变更。
2. **finalize push**：Job 结束后把 `refs/heads/job/<job_id>` push 到远端；不同 Job 各自拥有独立 head branch，不再直接写 `main`。
3. **PR creation**：git capability 为该 head branch 打开指向 `main` 的 PR；PR URL 会进入 `published_refs`，供上层调度与审计引用。
4. **auto-merge / review**：短期内可由 GitHub auto-merge 或人工 review 合并；长期目标是把 review / policy 决策下沉到专门角色而不是硬编码在 capability 中。
5. **cleanup**：PR 合并后删除 `job/<job_id>` 分支，保持仓库只有 `main` 作为长期分支。

**命名约定**：工作分支统一命名为 `job/<job_id>`。`job_id` 是全局唯一的调度实体 ID，因此天然适合作为临时分支名与 PR head ref。

**Webhook 事件回流（Phase 3）**：PR open / synchronize / merge 等 GitHub webhook 不直接驱动 Coordinator，而是先进入独立的 Ingress Adapter，再写入 Pasloe `ingress_events`，最终投递成 `trigger.external.received` 或其他领域事件，由 Trenni 消费并决定是否继续调度后续 Job。

**Resolver 角色（Phase 4）**：当 PR 因 merge conflict、required checks 或 review 决策而无法自动落地时，调度器可以生成 resolver Job。resolver 负责在自己的 `job/<job_id>` 分支上处理冲突、补充修复或重提 PR，把"失败的自动合并"转换成显式的可审查工作项。

### 5.6 可演化点

Bundle 中以下目录是显式的可演化点——Agent 可通过 implementer Job 修改这些文件，通过 git commit 沉淀：

| 目录 | 内容 | 演化场景 |
|------|------|----------|
| `prompts/` | 系统提示 | 优化 agent 行为指令 |
| `tools/` | 自定义工具 | 添加新能力、改进工具实现 |
| `contexts/` | 上下文组装 | 减少 token 消耗、提高信息密度 |
| `scripts/` | 领域脚本 | 自动生成 Factorio Lua 脚本等 |
| `observations/` | 分析器 | 改进 observation 模式识别 |
| `roles/` | 角色定义 | 调整工具组合、修改阶段函数 |
| `capabilities/` | 环境管理 | 改进 setup/finalize 流程 |

---

## 6. 隔离模型：Pod-per-Job

### 6.1 Pod 结构

每个 Job 运行在独立的 Pod 中。Pod 创建时**只启动 Coordinator 容器**；Agent 容器和 Sidecar 容器都在 Coordinator 执行 capability setup 阶段之后，通过 Trenni 容器原语 API 动态拉起。Pod 内容器通过 named volumes 共享数据，通过 localhost 网络互通。

```
┌──────────────────────── Job Pod ────────────────────────────┐
│                                                             │
│  ┌──────────────────┐  ┌──────────────┐  ┌──────────────┐  │
│  │ Coordinator      │  │ Agent        │  │ Sidecar      │  │
│  │ (通用镜像, 先起) │  │ (通用镜像)   │  │ (领域镜像)   │  │
│  │                  │  │ (动态拉起)   │  │ (动态拉起)   │  │
│  │ · 加载 capability│  │ · LLM 调用   │  │ · Factorio   │  │
│  │ · 调用 Trenni API│  │ · Tool 分派  │  │   Server     │  │
│  │ · git clone/push │  │ · git commit │  │ · 或其他服务 │  │
│  │ · S3 download/   │  │ · Emit events│  │              │  │
│  │   upload         │  │              │  │              │  │
│  └──────┬───────────┘  └──────┬───────┘  └──────┬───────┘  │
│         │                     │                  │          │
│         └───── shared named volumes + localhost ─┘          │
│                                                             │
│  Volumes:                                                   │
│   · bundle-vol  ← Coordinator git clone (Agent 只读)        │
│   · target-vol  ← Coordinator git clone (Agent 读写)        │
│   · artifacts-vol ← Coordinator S3 download (Agent 读写)    │
│   · comms-vol   ← Coordinator ↔ Agent unix socket           │
│                                                             │
│  Network:                                                   │
│   · Pod 内 localhost 互通                                    │
│   · 出站: Pasloe API + LLM API + S3 (Coordinator) + Trenni │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 6.2 Job 完整生命周期

```
Trenni (宿主)                         Pod 内部
─────────────────                     ──────────────────────────────────
1. 创建 Pod
   · 创建 named volumes
     (bundle-vol, target-vol,
      artifacts-vol, comms-vol)

2. 启动 Coordinator 容器
   · image: yoitsu/coordinator
   · env: BUNDLE_REPO, JOB_ID,
     PASLOE_URL, S3_ENDPOINT,
     TRENNI_API_URL, ROLE, GOAL
   · volumes: 全部 RW

3. (等待 Pod 终结)                    ┌─ Coordinator ──────────────────┐
   │                                  │ 4. git clone bundle → bundle-vol│
   │                                  │ 5. git clone target → target-vol│
   │                                  │ 6. 读 artifacts.yaml           │
   │                                  │    → S3 download → artifacts-vol│
   │                                  │ 7. 加载 capabilities/ setup fn │
   │                                  │    → 执行 setup()——capability │
   │                                  │      自行决定是否拉 sidecar    │
   │ ← start_container(sidecar)? ─── │    若需要:                     │
   │ → container_id ──────────────→   │    · 调用 Trenni API 启动       │
   │                                  │    · 按 envelope 白名单校验    │
   │                                  │    · poll localhost:port ready │
   │                                  │ 8. 所有 capability setup 完成  │
   │ ← start_container(agent) ────── │ 9. 调用 Trenni API             │
   │ → container_id ──────────────→   │    → 启动 Agent 容器           │
   │                                  │ 10. 监听 unix socket           │
   │                                  │     等待 Agent 完成信号        │
   │                                  └────────────────────────────────┘
   │
   │                                  ┌─ Agent ────────────────────────┐
   │                                  │ 12. 从 bundle-vol 加载 role    │
   │                                  │ 13. Preparation: 检查环境      │
   │                                  │ 14. Context: 组装 LLM 上下文   │
   │                                  │ 15. Agent Loop: LLM + tools    │
   │                                  │     · emit events → Pasloe     │
   │                                  │ 16. Finalization:              │
   │                                  │     · git commit (target-vol)  │
   │                                  │     · 新大文件 → artifacts-vol │
   │                                  │     · 更新 artifacts.yaml      │
   │                                  │     · git commit (bundle-vol)  │
   │                                  │ 17. unix socket → 通知完成     │
   │                                  │ 18. Agent 退出                 │
   │                                  └────────────────────────────────┘
   │
   │                                  ┌─ Coordinator (继续) ───────────┐
   │                                  │ 19. 加载 capabilities/ finalize│
   │                                  │     → 执行 finalize()         │
   │                                  │ 20. 检测 artifacts.yaml 变更  │
   │                                  │     → hash 校验 → S3 upload   │
   │                                  │ 21. git push (bundle + target) │
   │                                  │ 22. Emit coordinator.job.       │
   │                                  │     completed/failed           │
   │                                  │     → Pasloe (Job 终态固化)   │
   │                                  │ ──── post-success 软阶段 ──── │
   │                                  │ 23. 加载 observations/         │
   │                                  │     → 查 events → 跑 analyzer │
   │                                  │     → emit observation.*      │
   │                                  │     (失败仅记 analyzer_failed) │
   │                                  │ 24. Coordinator 退出           │
   │                                  └────────────────────────────────┘
   │
25. Trenni 检测到 Pod 终结
26. 回收 Pod + volumes
27. 三层证据合成 Task 状态 (§7.3)
```

### 6.3 隔离承诺

**Pod 内各容器可以**：
- 通过 named volumes 共享文件
- 通过 localhost 互访网络端口
- Coordinator 可调用 Trenni 容器原语 API 启动/停止 Pod 内的其他容器

**Pod 不能**：
- 访问宿主文件系统（无 host bind mount）
- 修改其他 Pod 的状态
- 直接与其他 Job 通信
- 访问 Scheduler 内部状态
- 大文件始终通过 S3 传递，不使用宿主挂载

### 6.4 Supervisor 容器原语 API

Trenni 的 **Supervisor 层**（§3.4.1）暴露的容器管理接口。**这是动态 Pod 组成的核心机制**——Supervisor 不预先知道 Pod 内有哪些 sidecar，Pod 创建时仅启动 Coordinator；其余容器（sidecar、Agent）全部由 Coordinator 在 capability setup 阶段通过此 API 动态拉起。API 本身是纯机械操作，不含 bundle 语义。

```
POST   /containers
  Headers:  Authorization: Bearer <pod_token>
  Request:  {name, image, env, volumes, ports, command}
  Response: {container_id}

DELETE /containers/{container_id}
  Headers:  Authorization: Bearer <pod_token>
  Response: {ok}

GET    /containers/{container_id}
  Headers:  Authorization: Bearer <pod_token>
  Response: {state: "running"|"exited", exit_code?}

GET    /pod
  Headers:  Authorization: Bearer <pod_token>
  Response: {pod_id, state, containers: [...]}
```

**安全约束**：
- 调用者通过 `pod_token` 鉴权——Supervisor 在 Pod 创建时签发随机 token（`secrets.token_urlsafe(32)`），通过 `POD_TOKEN` env 注入 Coordinator；Supervisor 反查 token → pod_id 后只允许操作该 Pod 的资源
- pod_id 不再出现在 URL 或请求体中（pod_id 在 events 流里满天飞，不是 secret，不能用作鉴权）
- token 仅存活在 Supervisor 内存中——Pod 销毁时即时撤销，Trenni 重启时所有 token 失效（届时所有 Pod 也都没了，符合预期）
- 可启动的 image 范围由 bundle.yaml 的 `environment.envelope.allowed_images` 白名单决定；Trenni 在 start 时按此校验
- 资源上限（cpu/memory）同样由 envelope 约束

---

## 7. Event 模型

所有事件统一写入 Pasloe `events` 表，按领域扩展 `detail_*` 表（§3.1）。系统没有独立的 "Trace" 类别——高频的 LLM/Tool/领域交互与低频的 Job/Task 生命周期共用同一存储路径，区别只在于映射到哪张 detail 表。

### 7.1 事件命名约定

`<source>.<type>.<step>` 三段式（源自 `docs/event-taxonomy.md`）：

| 段 | 含义 | 常见取值 |
|---|---|---|
| **source** | 哪个组件产出（固定枚举，与代码类/模块对齐）| `trigger`、`trenni`、`orchestrator`、`supervisor`、`coordinator`、`agent`、bundle 自定义（如 `factorio`）|
| **type** | 事件所描述的领域实体（决定 detail 表；**保持稳定**，不把变体塞进来）| `job`、`task`、`llm`、`tool`、`stage`、`capability`、`analyzer`、`control_plane`、`rcon`、`entity` …|
| **step** | 在该实体上发生了什么（已确认的事实）| `started`、`completed`、`failed`、`launched`、`queued`、`dequeued`、`crashed`、`entered`、`request`、`response`、`called`、`result`、`requested` …|

**核心原则**：同一类事情的不同实例（不同 analyzer、不同 capability）**名字进 `data.name`，不进 event type**，避免动态拼 type。

入站时 Pasloe 按 type 段路由到对应 detail 表；`state` 字段直接存 event.type 最后一段。

**source 与代码的映射**：

| source | 对应代码 |
|---|---|
| `trigger` | 外部（Pasloe `/events` API 调用方）|
| `trenni` | `trenni.control_plane.ControlPlane` |
| `orchestrator` | `trenni.orchestrator.Orchestrator` |
| `supervisor` | `trenni.supervisor.Supervisor` |
| `coordinator` | `coordinator.main` 及其所有阶段函数（含 Runner 内部阶段、analyzer 整体——按方案 A 逻辑归属）|
| `agent` | `runner.pipeline`（LLM / tools / spawn 请求）|

### 7.2 标准事件清单

```
# —— Trigger ——
trigger.manual.received              # 用户手动提交
trigger.external.received            # 外部事件 (GitHub webhook 等)

# —— Trenni ControlPlane 生命周期 ——
trenni.control_plane.started         # ControlPlane 启动并完成 state rebuild
trenni.control_plane.paused          # 暂停 tick loop
trenni.control_plane.resumed         # 恢复 tick loop
trenni.control_plane.terminated      # 正常终止

# —— Supervisor (Job / Pod 生命周期，detail_jobs) ——
supervisor.job.queued                # Job 进入 ready 队列
supervisor.job.dequeued              # Job 出队（data.reason ∈ {launching, conditions_lost, cancelled, requeue}, data.wait_ms）
supervisor.job.launched              # Pod 创建 + 镜像拉取完成
supervisor.job.failed                # 容器 / Pod 不可恢复失败
supervisor.job.crashed               # post-success 软阶段崩溃（诊断，不改终态）

# —— Orchestrator (Task 生命周期，detail_tasks) ——
orchestrator.task.created
orchestrator.task.completed
orchestrator.task.failed

# —— Coordinator (阶段 / capability / analyzer / job 终态) ——
coordinator.stage.entered            # 进入阶段 (data.stage ∈ {prepare, capabilities, context, agent_loop, finalize, post_success, analyzer})
coordinator.stage.completed          # 阶段正常完成 (data.duration_ms)
coordinator.stage.failed             # 阶段失败 (data.stage, data.error；analyzer 整体超时 = data.stage=analyzer,data.error=timeout)
coordinator.capability.completed     # capability setup/finalize 成功 (data.name, data.phase, data.details)
coordinator.capability.failed        # capability 失败 (data.name, data.phase, data.error)
coordinator.analyzer.result          # 单个 analyzer 产出 (data.name, data.output)
coordinator.analyzer.failed          # 单个 analyzer 异常 (data.name, data.error)
coordinator.job.completed            # Coordinator finalize 全部成功（Job 终态固化）
coordinator.job.failed               # Coordinator finalize 任一失败 (data.stage 标明失败阶段)

# —— Agent (detail_jobs / detail_llm / detail_tools) ——
agent.job.started                    # Runner 开始执行
agent.job.completed                  # Agent loop 正常退出
agent.job.failed                     # Agent loop 异常退出
agent.job.requested                  # Agent 请求在同 task 下加 sibling job（data.jobs[] 含 role/sub_goal/after）
agent.task.requested                 # Agent 请求开独立新 task（data.tasks[] 含完整 task spec）
agent.llm.request                    # 向 LLM 发送的消息
agent.llm.response                   # LLM 返回的消息（自动算 cost_estimate）
agent.tool.called                    # 工具被调用 (含参数)
agent.tool.result                    # 工具返回结果 (data.kind ∈ {ok, argument_error, runtime_error, timeout, unknown_tool})

# —— Bundle 自定义（bundle 注册 detail 表）——
factorio.rcon.sent                   # RCON 命令发送
factorio.rcon.received               # RCON 响应
factorio.entity.*                    # 实体操作记录
```

> 禁止事项：少于/多于 3 段；把语义下划线塞进第 3 段（如旧 `supervisor.coordinator_post_completion_crash` 已弃用）；把变体塞进 type 段（如旧 `observation.<analyzer_name>` 已弃用，改用 `coordinator.analyzer.result` + `data.name`）。

### 7.3 Job 终态合成（沿用 ADR-0020）

Job 的规范终态不是任意单一事件，而是三层证据的统一解释。任一层失败 → Job 不可被解释为成功。

| 层 | 信号事件 | 缺失含义 |
|---|---|---|
| Agent | `agent.job.completed` / `agent.job.failed` | Agent loop 未走完（崩溃 / OOM in Agent 容器） |
| Coordinator / Finalize | `coordinator.job.completed` / `coordinator.job.failed` | Coordinator 未到 finalize 或 finalize 抛异常前崩溃 |
| Supervisor | `supervisor.job.launched` 后必须有上面两层任一终态信号；否则 Supervisor 在 Pod 终结时补发 `supervisor.job.failed` | 容器 / Pod 层面的不可恢复失败（image pull、OOMKilled、节点宕机等） |

**合成规则**（Orchestrator 与投影侧共享）：

```
terminal_state(job_id) =
    if exists supervisor.job.failed                  → failed (cause = supervisor)
    elif exists coordinator.job.failed               → failed (cause = finalize, data.stage 标明阶段)
    elif exists agent.job.failed                     → failed (cause = agent)
    elif exists coordinator.job.completed
         AND exists agent.job.completed              → completed
    else                                             → indeterminate
```

`indeterminate` 不应被任何投影渲染为 "completed"。Trenni 的 supervisor 层兜底逻辑会在 Pod 终结后短暂窗口（如 30s）内将 `indeterminate` 转为 `supervisor.job.failed`。

**Phase 0 的单层判定**：Phase 0 没有 Coordinator 和 Supervisor，Runner 直接产出 `agent.job.*`。Job 终态在 Phase 0 就是 `agent.job.completed` / `agent.job.failed`，不走三层合成。三层合成从 Phase 1（引入 Coordinator + Trenni 的 Pod 生命周期管理）起生效。

**Post-success 阶段的事件不进入终态合成**：

`coordinator.analyzer.*`、`coordinator.stage.failed(stage="analyzer")`、`supervisor.job.crashed` 都属于 Coordinator 在 emit `coordinator.job.completed` 之后产生的事件（详见 §8.1）。它们不参与上述合成规则——Job 终态在 `coordinator.job.completed` emit 时已固化，post-success 阶段的任何失败仅作诊断信号，不能把已固化的 `completed` 反转为 `failed`。

具体地：若 Supervisor 看到 Pod 异常退出但 Pasloe 中已有 `coordinator.job.completed`，**不补发 `supervisor.job.failed`**，仅 emit `supervisor.job.crashed`（`data.phase="post_success"`, `data.exit_code=<pod exit>`）。

### 7.4 外部事件接入

```
GitHub Webhook ─→ Ingress Adapter ─→ Pasloe (/ingress)
                                       │
                                       ↓
                                   ingress_events → events + detail (promote)
                                       │
                                       ↓
                                   Trenni GET /events 消费
```

每个外部来源一个独立的 Adapter 服务，写入 `/ingress`（带 idempotency_key）。Pasloe 的入站 worker 负责把 ingress_events promote 到 events 主表。

### 7.5 事件中的引用

Event 的 `data` 字段中可包含指向外部资源的 URI：

```json
{
  "type": "coordinator.job.completed",
  "data": {
    "job_id": "xxx",
    "summary": "...",
    "bundle_sha": "abc123",
    "published_refs": [
      {
        "name": "scan_resources.lua",
        "uri": "git+https://github.com/org/factorio-bundle@abc123#scripts/scan_resources.lua"
      },
      {
        "name": "factorio-save",
        "uri": "s3://yoitsu-artifacts/factorio/saves/sha256-def456.zip"
      }
    ]
  }
}
```

- 代码文件 → `git+https://repo@sha#path`
- 大文件 → `s3://` URI
- 小数据 → 直接内联在 event data 中

**`bundle_sha` 是 Job 事件的标配字段**——`agent.job.started` / `coordinator.job.completed` 都应在 `data` 中带 `bundle_sha`，作为演化对比和 `published_refs` 构造的锚点。

---

## 8. Observation 与演化闭环

### 8.1 Observation 作为 Coordinator finalize 的 post-success 阶段

Observation analyzer 是**确定性纯函数**：输入本 Job 的 events（含领域 detail 派生的结构化列），输出 observation 事件。它的职责粒度与 Job 完全对齐——只看本 Job 的 events，不跨 Job 聚合。因此放在 Job 的 Pod 内、Coordinator finalize 末尾执行最自然：bundle 代码留在 bundle 的 Pod 里运行，零额外组件、零依赖污染、零跨进程协调。

**触发位置**：Coordinator finalize 拆为两个子阶段——

```
Coordinator finalize:
    1. 收 Agent 完成信号
    2. git push (bundle + target)              ┐
    3. S3 upload (artifacts.yaml diff)         │ coordinator/finalize 层
    4. 任一失败 → emit coordinator.job.failed  │ (失败计入 Job 终态；data.stage 标明)
       → 退出                                  │
    5. 全部成功 → emit                         ┘ ← Job 终态在此固化
       coordinator.job.completed
    ─────────────────────────────────────────────
    6. emit coordinator.stage.entered          ┐
       (stage="analyzer")                      │
    7. 加载 observations/ 目录下的 analyzer    │
    8. 查 Pasloe events (按本 job_id)          │
    9. 逐个调用 analyzer(events)               │ post-success 软阶段
   10. emit coordinator.analyzer.result         │ (失败不影响 Job 终态)
       (data.name=<analyzer>)                  │
   11. analyzer 异常 → emit                    │
       coordinator.analyzer.failed             │
   12. 整体超时 → emit                         │
       coordinator.stage.failed                │
       (stage="analyzer", error="timeout")     │
   13. emit coordinator.stage.completed         │
   14. Coordinator 退出                        ┘
```

**关键不变量**：第 5 步之后 Job 终态 = `completed` 已固化，第 6–14 步任何失败都不能改变这一结论。一个写错的 analyzer 最多让本 Job 少几条 `coordinator.analyzer.result` + 多一条 `coordinator.analyzer.failed`。

**约束**：

1. **不递归**：`coordinator.analyzer.*` 不在 Coordinator 触发链上，自动满足，无需事件类型白名单。
2. **幂等**：每个 `(job_id, analyzer_name)` 只允许产出一次 `coordinator.analyzer.result`（analyzer_name 在 `data.name`）。键的用途：
   - 同一 Job 万一被 replay（理论上不该发生）的去重
   - 离线 backfill 工具（§8.3）的去重
   - 约束前提：Job 绑定一个固定的 `bundle_sha`，所以同一 `(job_id, analyzer_name)` 下 analyzer 的源码也是固定的，无需把 analyzer 版本显式编进键里。想针对同一 Job 用新 analyzer 版本重跑，须显式通过 backfill 工具带上 `--force` / `--run-tag` 绕过去重。
   - 物理查询：`WHERE type = 'coordinator.analyzer.result' AND job_id = ? AND data->>'name' = ?`
3. **隔离失败**：单个 analyzer 抛异常不影响其他 analyzer，逐个 try/except → `coordinator.analyzer.failed`。
4. **资源限制**：Coordinator 给 analyzer 阶段单独设超时（默认 30s 总预算）；超时则中断剩余 analyzer 并 emit `coordinator.stage.failed(stage="analyzer", error="timeout")`。
5. **依赖**：analyzer 跑在 Coordinator 容器里，可调用 Coordinator 镜像 + bundle pyproject.toml 提供的 Python 依赖，与 bundle 其他代码共用一套环境。

**对 Trenni 的影响**：Trenni 完全不接触 analyzer——既不调用，也不为其状态合成兜底。如果 Coordinator 在第 5 步之后、第 14 步之前崩溃（比如 analyzer OOM 拖死容器），Supervisor 看到 Pod 异常退出但**已有 `coordinator.job.completed`**，不补发 `supervisor.job.failed`，仅 emit `supervisor.job.crashed`（`data.phase="post_success"`）。Job 仍然 = completed。

**Trenni 侧 observation 计数**：Orchestrator 识别 `type == "coordinator.analyzer.result"` 累积计数（不再用 `startswith("observation.")`），达阈值 spawn Review Task（§8.2）。

### 8.2 演化闭环

```
Task 执行 → 产出 Events → Coordinator post-success 阶段跑 analyzer → observation 事件
                                                      │
                                                      ↓ 累积
                                               Scheduler 检测到
                                               N 条 observation 累积
                                                      │
                                                      ↓ 自动 spawn
                                               Review Task
                                               (optimizer role)
                                                      │
                                                      ↓ 产出改进建议
                                               Implementer Task
                                               (implementer role)
                                                      │
                                                      ↓ git commit + push
                                               Bundle 代码更新
                                                      │
                                                      ↓ 下次 Job
                                               使用更新后的代码
```

**已验证的闭环实例**（v1 手动执行）：采矿机放置 → 评估发现矿藏发现机制可优化 → 实施优化 → 重新放置采矿机确认改善。

### 8.3 已知限制：历史 Job 跑新 analyzer

把 analyzer 绑到 Coordinator finalize 的代价是：**新写或修改的 analyzer 不会自动应用到历史 Job**——因为那些 Job 的 Pod 早已销毁。

这是 backfill 场景，不在正常流程里支持。处理方式：

- 提供独立 CLI 工具 `yoitsu-analyzer-backfill --bundle-url <git URL> --bundle-sha <sha> --analyzer <name> --since <ts>`
- 工具先 git clone bundle 到临时目录（保持与运行时一致的"远程获取"语义），import analyzer 函数，从 Pasloe 拉对应 job_id 的 events + 领域 detail（如 detail_llm、detail_tools）喂给 analyzer，emit observation 事件
- idempotency 键 `(job_id, analyzer_name)` 保证默认重入无副作用；要针对老 job 用新 analyzer 版本重跑，通过 `--force` / `--run-tag <tag>` 显式产出新一轮 observation（tag 作为 event.data 字段）
- 工具是 ad-hoc 操作，不在 Scheduler / Coordinator / 自动调度链中

不实现这个工具不会阻塞任何 MVP 阶段；当首次出现"想用新 analyzer 重看老数据"的需求时再写即可。

---

## 9. MVP 阶段划分

### Phase 0: 单 Job 执行（Podman 起步）

> 实现状态快照（2026-04-17）：本阶段大部分基础能力已具备，但部分条目已被 Phase 1+ 架构替代（如 Runner 直接 clone/push 远端）。

**目标**：一个 Job 能从头到尾跑完，产出统一的 Event 流（主表 + 领域 detail）。不含 Scheduler、不含 Pod 编排——**但所有服务已经容器化，通过 Podman quadlet 部署**；Runner 本身也是容器镜像，不作为宿主进程运行。后期迁 k8s 时这套编排语义可直接平移。

**功能清单**：
- [x] Pasloe v2（沿用 v1 领域表模型）
  - [x] `events` + `sources` + `ingress_events` + `outbox_events` 主表
  - [x] `detail_llm` / `detail_tools` / `detail_jobs` / `detail_tasks` detail 表
  - [x] 按 `event.type` 第二段路由到 detail 表的入库 pipeline
  - [x] PostgreSQL 后端（dev 可退化 SQLite）
  - [x] HTTP API (FastAPI)：`POST /events`、`GET /events`、`GET /<domain>` 领域过滤
  - [ ] Alembic 迁移
- [x] Runner 容器（Agent 前身，独立镜像）
  - [x] 4 阶段流水线（单一路径，无双轨）
  - [ ] 启动时 `git clone <BUNDLE_URL>` + `git clone <TARGET_URL>` 到容器内 workspace
  - [ ] Finalize 时 `git push` 回 target / bundle 远端
  - [x] LLM 调用层：OpenAI 兼容接口
  - [x] Tool 框架：`@tool` 装饰器 + schema 生成 + dispatch
  - [x] 内置工具：`bash`、`spawn_job`（emit `agent.job.requested`）、`spawn_task`（emit `agent.task.requested`）（Phase 0 无人消费）
  - [x] Git 操作：pygit2
  - [x] Event emit → Pasloe（含 `agent.llm.*` / `agent.tool.*` / `coordinator.stage.*`（方案 A）/ `agent.job.*`）
  - [x] Job wall-clock 超时（默认 8h，CLI/env 可覆盖）
- [x] Bundle 加载
  - [ ] 只接受远程 git URL（HTTPS/SSH），容器内 clone；不接受本地路径挂入
  - [x] 读取 `roles/` `prompts/`，可选 `tools/` `contexts/`
  - [x] Role 解析 → `JobSpec`（`system_prompt`、`tools`、`context_sections`、`preparation_fn`、`finalization_fn`）
- [x] Contracts v2
  - [x] Event 类型定义（Pydantic models）：`agent.job.started|completed|failed`，带 `bundle_sha` 字段
- [ ] 部署
  - [x] Podman quadlet：pasloe + postgres pod，开机自启
  - [ ] Runner 镜像通过 `podman run`（Phase 0 无 Scheduler；后期由 Trenni 拉起）

**冒烟测试**：
```
手动：podman run --rm --network=host \
        -e BUNDLE_URL=https://... \
        -e TARGET_URL=https://... \
        -e ROLE=worker \
        -e GOAL="..." \
        -e PASLOE_URL=http://127.0.0.1:8080 \
        -e OPENAI_API_KEY=... \
        localhost/yoitsu-v2-runner:dev
验证:
  ✓ Runner 启动时完成 git clone，workspace 可读/可写
  ✓ LLM 被调用，GET /llm?job_id=... 能看到 agent.llm.request / response
  ✓ bash 工具执行成功，GET /tools?job_id=... 能看到 agent.tool.called / result
  ✓ 产出 git commit + push 到 target remote
  ✓ GET /events?job_id=... 有 agent.job.started → agent.job.completed
  ✓ detail_jobs 对应行正确，detail_llm 带 cost_estimate
```

**不含**：Scheduler、Pod 编排、Coordinator、spawn 消费、Task 层、observation、S3

---

### Phase 1: 多 Job 编排 + Pod

> 实现状态快照（2026-04-19）：主链路已跑通（Trenni 三层 + Coordinator + Agent + volumes + CLI + 事件 taxonomy 全量对齐）。

**目标**：Scheduler 管理 Job 生命周期，Pod 模型完整运行（Coordinator + Agent + 共享 volumes）。简单的 spawn 链路可运行。

**功能清单**：
- [x] Trenni 三层架构（`trenni/src/trenni/{control_plane,orchestrator,supervisor}.py`）
  - [x] ControlPlane：Pasloe I/O、tick loop、state rebuild、backfill、emission drain
  - [x] Orchestrator：Task/Job 语义调度、`agent.job.requested` / `agent.task.requested` 双路径、`_emitted_task_events` 去重
  - [x] Supervisor：Pod 生命周期、ready 队列、`supervisor.job.queued/dequeued/launched/failed/crashed` emit、终态兜底
  - [x] 事件消费循环 (poll Pasloe)
  - [x] Crash recovery：自上而下 replay (ControlPlane → Orchestrator → Supervisor)
- [x] 事件 taxonomy 对齐（`contracts/events.py`）——`coordinator.*` / `supervisor.*` / `orchestrator.*` / `trenni.*` / `agent.*`
- [x] 容器原语 API（Supervisor 持有，pod_token 鉴权，详见 §6.4）
  - [x] POST   /pods/{pod_id}/containers          # start
  - [x] DELETE /pods/{pod_id}/containers/{cid}    # stop
  - [x] GET    /pods/{pod_id}/containers/{cid}    # status
- [x] Pod 编排
  - [x] Podman pod 创建 / 等待 / 销毁
  - [x] Named volumes 生命周期
- [x] Coordinator 容器
  - [x] 通用镜像 (git + Python runtime)
  - [x] git clone bundle → volumes；target clone 下沉到 `git` capability
  - [x] 加载 capabilities/ setup/finalize fn（`CapabilityContext` / `CapabilityResult` 新契约）
  - [x] 通过 Supervisor API 启动 Agent 容器
  - [x] Coordinator ↔ Agent unix socket 通信
  - [x] git push + emit `coordinator.job.completed/failed` + `coordinator.stage.*` + `coordinator.capability.*`
- [x] Agent 容器（Runner）
  - [x] 从 volumes 加载 bundle 代码
  - [x] 4 阶段执行（阶段事件 emit 为 `coordinator.stage.*`，方案 A 逻辑归属）
  - [x] 终止协议：`finish_reason == "stop"` 驱动（无 idle 启发式）
  - [x] `spawn_job` / `spawn_task` 双工具，分别 emit `agent.job.requested` / `agent.task.requested`
  - [x] Tool 前置 schema 校验 + `ToolResult.kind` 分类（argument_error / runtime_error / timeout / unknown_tool / ok）
  - [x] git commit (不 push)
- [x] Bundle 解析
  - [x] 读取 bundle.yaml
- [x] CLI
  - [x] submit trigger（提交任务）
  - [x] status（查看 Task/Job 状态）

**冒烟测试**：
```
提交 trigger → Trenni 创建 Pod
  → Coordinator 启动, git clone, setup
  → Agent 启动, 执行任务
  → Coordinator finalize, git push
  → Trenni 检测完成, 更新 Task

spawn 测试:
  提交 planner 任务 → planner spawn worker → 两个 Job 都完成

Crash recovery:
  Trenni 强制重启 → 从 Event Store 恢复 → 状态一致
```

**不含**：sidecar、S3、observation、演化闭环（均在 Phase 2）

---

### Phase 2: Sidecar + S3 + 演化闭环

> 实现状态快照（2026-04-19）：**Phase 2 full closure 已验收**——worker Job 使用 evolved bundle（SHA `92100d1`）并读取 implementer 产出的新 Lua 脚本（`query_tick.lua`），闭环完整跑通。S3、observation、sidecar capability 框架、observation 累积触发、optimizer→implementer→真实 commit→再次提交使用新代码，全部链路闭合。

**目标**：带 sidecar 的完整 Pod（Factorio server 在 Pod 内），S3 大文件管理，Observation 自动分析并触发演化。自动跑通采矿机优化链路。

**功能清单**：
- [x] Sidecar 支持
  - [x] Coordinator 通过 Supervisor 容器原语 API 启动 sidecar（由 capability.setup() 调用）
  - [x] 等待 sidecar ready（capability.setup() 同步阻塞，内部可 poll）
  - [x] Finalize 阶段停止 sidecar（capability.finalize() 调用 DELETE）
  - [x] smoke-bundle/capabilities/ping_sidecar.py 覆盖完整生命周期
  - [x] factorio-bundle/capabilities/factorio_server.py — Factorio headless sidecar，RCON 就绪后返回
- [x] S3 集成
  - [x] Coordinator setup: 读 artifacts.yaml → S3 download → volumes
  - [x] Coordinator finalize: 检测 artifacts.yaml 变更 → S3 upload → git push
- [x] Observation post-success 阶段（Coordinator 内）
  - [x] Coordinator emit `coordinator.job.completed` 之后进入软阶段
  - [x] 加载 bundle observations/，按 `(job_id, analyzer_name)` 幂等键去重
  - [x] 查 Pasloe events + 领域 detail（按本 job_id），跑 analyzer
  - [x] Emit `coordinator.analyzer.result`；analyzer 失败 → `coordinator.analyzer.failed`
  - [x] 阶段超时 → `coordinator.stage.failed(stage="analyzer", error="timeout")`
- [x] Supervisor 兜底：Pod 异常退出但已有 `coordinator.job.completed` → 仅 emit `supervisor.job.crashed`，不改终态
- [x] 累积触发
  - [x] N 条 `coordinator.analyzer.result` 累积后自动创建 Review Task (optimizer)
  - [x] Optimizer → Implementer 链路（optimizer 调用 `spawn_job` 传递 PROPOSAL）
- [x] Bundle 演化（已验收）
  - [x] Implementer Job 修改 Bundle 代码，git commit
  - [x] Coordinator push → 下次 Job 自动使用新代码（SHA `92100d1` 验证）

**冒烟测试（分层验收）**：
```
提交 Factorio 任务
  → worker Pod (含 Factorio sidecar) 执行
  → Coordinator post-success 跑 analyzer → 发现 tool_repetition
  → 累积 N 条 → optimizer Job 产出改进建议
  → implementer Job 修改 Bundle 代码
  → 再次提交同类任务 → 使用新代码
  → git log 可见演化历史
  → git diff HEAD~N..HEAD 可见改善
```

当前验收状态：
- `Phase 2 core smoke`：worker + sidecar + observation + 累积触发 + optimizer→implementer 机制链路 ✅
- `Phase 2 full closure smoke`：implementer 真实产出 `query_tick.lua`（bundle SHA `92100d1`），worker 在新 SHA 下读取新脚本 ✅

**factorio-bundle 结构**（已实现，待端到端运行）：
```
factorio-bundle/
  bundle.yaml                         # factorio_server capability + envelope
  capabilities/factorio_server.py     # 启动 factoriotools/factorio:stable，等待 RCON
  tools/factorio_rcon.py              # RCON 工具（内置 Source RCON 协议客户端）
  roles/{worker,optimizer,implementer}.py
  prompts/{worker,optimizer,implementer}.md
  observations/{tool_repetition,goal_outcome}.py
```

运行冒烟测试（需要完整 stack：Trenni + Pasloe + Coordinator）：
```bash
uv run runner --bundle ./factorio-bundle \
  --goal "查询当前游戏时间并打印 5 个离玩家最近的资源点坐标" \
  --role worker
```

---

### Phase 3: 外部集成 + 运维

**目标**：接入外部事件源，支持多 Bundle，具备基本运维和审查能力。

**功能清单**：
- [ ] 多 Bundle 注册和并行调度
- [ ] Ingress Adapter
  - [ ] GitHub webhook → trigger.external.received
  - [ ] 其他 CI/CD 事件源
- [ ] Bundle 演化审查
  - [ ] git log / diff 可视化
  - [ ] 人类 review 不良变更 → git revert
- [ ] Dashboard / TUI
  - [ ] Task/Job 状态可视化
  - [ ] Event 查看（按领域过滤：`/llm`、`/tools`、`/jobs` …）
  - [ ] Observation 趋势
- [ ] 大文件管理
  - [ ] S3 GC 策略（清理未引用的旧版本）
- [ ] 历史对比
  - [ ] 跨 bundle_sha 的 observation 趋势

---

## 10. 与 v1 的关键区别

| 方面 | v1 | v2 |
|------|-----|-----|
| 核心概念数 | 34 个术语 | 6 个 |
| Scheduler | 2460 行 God Object，执行 bundle 代码 | 三层（ControlPlane / Orchestrator / Supervisor）——I/O、任务调度、Pod 生命周期分离，容器原语 API 归 Supervisor；不执行 bundle 代码 |
| Pod 内编排 | 无 (单 container) | Coordinator 引导，Agent/Sidecar 由 capability 动态拉起 |
| Runner 路径 | 双轨 (capability + preparation_fn) | 单一 4 阶段路径 |
| Event Store | 领域表模型（events + detail_*） | **沿用 v1 领域表模型**；去掉 v1 的 Webhook 主路径，Scheduler 改为主动 poll |
| 事件概念 | events + 领域 detail（无 Trace 概念） | 保持一致——**没有独立 Trace 概念**，LLM/Tool 交互与生命周期事件同表，按 domain 分 detail |
| 大文件 | 无方案 / 宿主挂载 | S3 + artifacts.yaml 引用 + Coordinator 管理 |
| Bundle 获取 | monorepo evo/ + 宿主挂载目录 | 独立远程 git 仓库，容器内 `git clone` 拉取，**不挂载宿主**；单长期分支 + 临时工作分支 |
| LLM 适配 | 自建 UnifiedLLMGateway | OpenAI 兼容，单接口 |
| Git 库 | GitPython | pygit2 |
| Observation | Scheduler 内执行 analyzer fn，混在调度循环 | Coordinator finalize post-success 软阶段，Pod 内执行；事件名 `coordinator.analyzer.result/failed`，失败不影响 Job 终态 |
| 宿主挂载 | bind mount 宿主目录 | 全部使用 named volumes + S3 + git clone，无任何宿主挂载 |
| 控制面隔离 | 子进程 (ADR-0021) | Pod 级别隔离；Phase 0 即已容器化，后期 k8s 平滑迁移 |
| 部署基座 | systemd + 宿主进程 | **Phase 0 起 Podman quadlet**；Phase 3+ 评估 k8s |

---

## 附录 A: 目录结构草案

```
yoitsu-v2/
├── pasloe/                  # Event Store 服务
│   ├── pasloe/
│   │   ├── app.py           # FastAPI 入口
│   │   ├── store.py         # 事件持久化 (PostgreSQL)
│   │   ├── domains/         # 领域 detail 表 (llm/tools/jobs/tasks)
│   │   └── models.py        # Event 主表 + Source/Ingress/Outbox 模型
│   └── pyproject.toml
│
├── runner/                  # Agent 容器代码
│   ├── runner/
│   │   ├── pipeline.py      # 4 阶段流水线
│   │   ├── llm.py           # LLM 调用层 (OpenAI SDK)
│   │   ├── tools.py         # 工具框架 + 内置工具
│   │   ├── context.py       # 上下文组装
│   │   └── git_ops.py       # pygit2 操作
│   ├── Dockerfile
│   └── pyproject.toml
│
├── coordinator/             # Coordinator 容器代码
│   ├── coordinator/
│   │   ├── main.py          # 入口：prepare → wait → finalize
│   │   ├── git_ops.py       # git clone / push
│   │   ├── s3_ops.py        # S3 download / upload
│   │   ├── capability.py    # 加载 + 执行 bundle capabilities
│   │   ├── trenni_client.py # Trenni 容器原语 API client
│   │   └── socket_server.py # Agent 通信 unix socket
│   ├── Dockerfile
│   └── pyproject.toml
│
├── trenni/                  # Scheduler (三层架构)
│   ├── src/trenni/
│   │   ├── control_plane.py # 顶层：Pasloe I/O、tick loop、replay 入口
│   │   ├── orchestrator.py  # 中层：Task/Job 语义调度（原 TaskManager）
│   │   ├── supervisor.py    # 底层：Pod 生命周期 + runtime adapter（原 JobManager）
│   │   ├── state.py         # Task/Job projection (从事件重建)
│   │   ├── container_api.py # 容器原语 API server（pod_token 鉴权，归 Supervisor）
│   │   ├── bundle.py        # bundle.yaml 解析
│   │   ├── capability.py    # capability ctx/result 工具
│   │   ├── client.py        # Pasloe HTTP client（仅 ControlPlane 使用）
│   │   ├── settings.py
│   │   └── main.py          # 构造链：ControlPlane(Orchestrator(Supervisor(...)))
│   └── pyproject.toml
│
├── contracts/               # 共享数据契约
│   ├── contracts/
│   │   ├── events.py        # Event 类型定义 (按 <layer>.<domain>.<state>)
│   │   └── config.py        # 共享配置模型
│   └── pyproject.toml
│
└── config/
    └── trenni.yaml
```

---

## 附录 B: Deferred 项清单

本附录汇总在设计讨论中明确"先不做"的事项。每条注明：暂缓动机、什么时候必须重新考虑、当前如何不被它绊倒。

### B.1 Snapshot 策略

- **现状**：Phase 1 全量 replay 重建 Trenni 状态。
- **暂缓动机**：MVP 事件量小，replay < 1s 完全可接受；snapshot 引入 schema 演进与一致性问题。
- **重新考虑触发**：Trenni 重启时 replay 时间 > 5s，或事件总量 > 100k。
- **如何不被绊倒**：Trenni 状态重建逻辑写成 `apply(state, event) → state` 的纯函数形式，未来叠加 snapshot 只是在某点保存一个 state 快照、replay 时从该点起。
- **触发后形态**：定时（如每小时）+ 关键事件变动（如 Task 终结）触发 snapshot。

### B.2 Bundle 并发深度冲突解决

- **现状**：并发 Job 在 `job/<job_id>` 临时分支上工作，合并回 main 由 implementer 或人类 review。
- **暂缓动机**：MVP 的 `max_concurrent_jobs: 1` 把问题藏起来；并发演化的需求尚未出现。
- **重新考虑触发**：bundle 默认开启并发，且 `artifacts.yaml` 出现高频冲突。
- **如何不被绊倒**：临时分支命名规则已定 (`job/<job_id>`)，合并时全用 git 标准 PR 流程，不引入自定义合并策略。
- **触发后形态**：要么实现 artifacts.yaml 的 semantic merge（按 artifact 名分片），要么引入 bundle 锁（PostgreSQL advisory lock 或 Pasloe 上的 lease 事件）。

### B.3 不引入双 ref / 分支信任分层

- **现状**：Bundle 仅 `main` 一条长期分支，所有 Agent commit 与人类 commit 平等记录在 git log。
- **暂缓动机**：Pod 容器级隔离已经把 Agent 与宿主隔开；v1 用双分支区分信任的复杂度未带来对应价值（ADR-0021 教训）。
- **重新考虑触发**：出现"某些 capability 必须只跑在被 review 过的 commit 上"的硬性合规需求。
- **如何不被绊倒**：演化操作走 PR review；恶劣演化用 `git revert`。代码权威靠 git log + bundle_sha 引用，不靠分支名。
- **触发后形态**：可能引入 `trusted` ref 指向被 review 通过的 commit，由 Coordinator 在某些 capability setup 时校验 `bundle_sha` 是否在 `trusted` 祖先链上。不在 MVP 范围。

### B.4 allowed_images 自授权风险治理

- **现状**：bundle.yaml 的 `environment.envelope.allowed_images` 由 bundle 自己声明，Trenni 据此放行。这意味着写 bundle 的人可以把 envelope 放得很宽。
- **暂缓动机**：MVP 阶段所有 bundle 都来自受信开发者；Pod 隔离已限制了 image 能造成的破坏面。
- **重新考虑触发**：开始接受第三方 bundle，或要部署到共享多租户环境。
- **如何不被绊倒**：envelope 字段名和位置已固定；未来加治理层只需在 Trenni 启动时读一份外部 policy 文件叠加约束（policy ∩ envelope）。
- **触发后形态**：可能形态——
  1. 全局 `allowed_images` policy（系统侧维护，bundle 只能从中选）
  2. bundle 注册时人类 review envelope（类似 PR review）
  3. image 签名校验（cosign 等）
  4. 按 bundle 来源分级（受信源 vs 外来源用不同 policy）

### B.5 Secret 管理

- **现状**：LLM API key、S3 凭据、git push token 通过环境变量从 Trenni 注入 Pod。
- **暂缓动机**：单部署、单运维者，无密钥轮换需求。
- **重新考虑触发**：多部署环境、密钥泄露事件、合规审计要求。
- **如何不被绊倒**：所有密钥读取都集中在一处（`config.py` 或类似）；不在事件流、git commit、log 中泄露任何密钥。
- **触发后形态**：接入 Vault / SOPS / cloud KMS；密钥按 Job 短期签发。

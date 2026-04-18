# Yoitsu v2 系统设计

**状态**: Draft (rev 2)  
**日期**: 2026-04-16  
**前置讨论**: 基于 v1 三次实验与重构的经验总结  
**rev 2 变更**: 删除 Trace 独立概念（沿用 v1 领域表模型）；Phase 0 直接从 Podman 起步；Bundle 必须远程 git repo 通过 clone 获取；Job wall-clock 超时（放宽至 8h）；清理 §2/§7 事件命名一致性；analyzer 幂等键简化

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

**推论**：系统支持 spawn()，一个 Job 可以请求启动其他 Job。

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
        tools=["bash", "call_script", "spawn"],      # 内置 + bundle 工具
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
| `detail_jobs` | `*.job.*` 的领域扩展列（layer, state, task_id, job_id, role, …）|
| `detail_tasks` | `*.task.*` 的扩展列 |
| `detail_llm` | `agent.llm.*` 的扩展列（model, state, iteration, input/output_tokens, duration_ms, cost_estimate…）|
| `detail_tools` | `agent.tool.*` 的扩展列（tool_name, tool_call_id, state, success, duration_ms…）|
| `detail_<bundle>` | bundle 定义的领域 detail 表（如 `detail_factorio_rcon`），由 bundle 注册 ingestor |
| `ingress_events` | 外部事件入站 outbox（幂等 + retry + lease），与 v1 一致 |
| `outbox_events` | 投射/webhook 投递 outbox（pipeline + lease + retry），与 v1 一致 |

**领域 detail 表的约定**：
- `event_id` = `events.id` 的外键主键（每个 event 至多一条 detail 行）
- 按 `event.type` 的第二段（domain）路由到对应 detail 表
- `state` 字段 = `event.type` 的最后一段（如 `agent.llm.request` → state=`request`；`supervisor.job.launched` → state=`launched`）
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
| **Finalize (runtime/finalize 层)** | 加载 capabilities/ 中的 finalize fn |
| | 读取 Agent 的 git commit，检测 artifacts.yaml 变更 |
| | 新增/变更的大文件 → hash 校验 → 上传 S3 |
| | git push (bundle repo + target repo) |
| | Emit runtime.job.completed / runtime.job.failed 到 Pasloe（Job 终态在此固化） |
| **Finalize (post-success 软阶段)** | 仅在 emit runtime.job.completed 后执行 |
| | 加载 observations/ 中的 analyzer，逐个跑 → emit observation.* |
| | analyzer 失败仅记 observation.analyzer_failed，不影响 Job 终态 |
| | 整体超时（默认 30s）→ emit observation.stage_timeout |
| | 退出 → 触发 Pod 终结 |

**关键设计**：Coordinator 镜像本身是通用的（包含 git、S3 client、Python runtime），具体行为由 Bundle 的 `capabilities/` 目录中的代码决定。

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

### 3.4 Trenni (Scheduler)

事件驱动的调度引擎 + 容器原语 API 提供者。

**调度引擎**：

```
while running:
    events = pasloe.GET("/events", since=cursor)
    for event in events:
        match event.type:
            trigger.*                        → create Task + create root Job
            agent.job.spawn_request          → create child Job(s) under same/new Task
            runtime.job.completed
                | runtime.job.failed         → 三层证据合成 Job/Task 状态 (§7.3)
            agent.job.completed
                | agent.job.failed           → Agent 层终态信号 (§7.3)
            supervisor.job.*                 → 维护 Pod 生命周期视图
            observation.*                    → 累积计数；达阈值则 spawn Review Task (§8.2)
    launch_ready_jobs()
    backfill_supervisor_terminals()          # 30s 窗口兜底，详见 §3.4 启动流程 step 5
    cursor = latest_event_id
```

**注意**：Scheduler **不**调用 analyzer——observation 由 Coordinator 在 Pod 内的 post-success 软阶段产出 (§8.1)，Scheduler 只是它的下游消费者。

**容器原语 API**（供 Coordinator 调用）：

```
POST /containers           {name, image, env, volumes, ports, command}  → container_id
DELETE /containers/{cid}
GET  /containers/{cid}                                                  → running | exited(code) | ...
```

调用方通过 `Authorization: Bearer <pod_token>` header 标识所属 Pod，pod_token 由 Trenni 在 Pod 创建时随机签发并以 `POD_TOKEN` env 注入 Coordinator；Trenni 反查 token → pod_id 后再放行。pod_id 不出现在 URL 或请求体中。

此 API 是纯机械的——不含任何 bundle 语义。它是对 Podman API 的受控代理，按 bundle.yaml 的 envelope 白名单限制 Coordinator 可拉起的镜像范围。详细约束见 §6.4。

**Job 启动流程**（Trenni 侧）：

1. 创建 Pod + 共享 named volumes
2. emit `supervisor.job.launched`
3. 启动 Coordinator 容器（传入 bundle repo URL、job ID、Pasloe URL、S3 endpoint 等环境变量）
4. 等待 Coordinator 退出（= Pod 终结）
5. **终态兜底**：Pod 终结后短暂窗口内（默认 30s）扫描 Pasloe——若该 job 既无 `runtime.job.completed/failed` 也无 `agent.job.failed`，emit `supervisor.job.failed`（含 Pod 退出码、容器状态等环境证据）；若已有 `runtime.job.completed`（即异常退出发生在 post-success 软阶段），仅记 `supervisor.coordinator_post_completion_crash`，不改 Job 终态（详见 §7.3）
6. 回收 Pod
7. 根据三层证据合成 Task 状态（见 §7.3）

**Trenni 不关心 Pod 内部业务语义**——但保留对 Pod 执行环境健康度的最终断言权（supervisor 层）。

**状态管理**：
- Task 和 Job 的状态从 Event Store 重建（crash recovery = replay）
- Scheduler 不持有需要独立持久化的状态
- Phase 1 全量 replay；Phase 2+ 引入 snapshot（定时 + 关键事件变动触发）以控制 replay 成本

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
            result = dispatch(call)
            messages.append(result)
            event.emit(agent.tool.called / agent.tool.result)
        idle_count = 0
    else:
        idle_count += 1
        if idle_count >= 2:
            done = True
```

**退出条件**：
- LLM 连续两轮不调用工具（idle detection）
- 达到最大迭代次数 (`max_iterations`，默认 30)
- 达到 Job wall-clock 超时 (`job_timeout_seconds`，默认 **8 小时**；Bundle 可在 bundle.yaml 或 Role 粒度覆盖)

> idle detection 的"两轮"阈值是 v1 的经验值，非原则。实际阈值和判定方式（如是否区分响应内容）应被 observation 纳入监控，允许通过 implementer Job 调整。

> Job wall-clock 超时放得很宽（默认 8h）——目的是兜底失控 agent，不是限制正常任务。短任务可以跑完，长任务（如大规模 Factorio 脚本调试）也有足够空间。超时 → emit `agent.job.failed`，Coordinator 接力走 finalize 失败路径。

### 4.4 Finalization

**目的**：提交执行产物，准备收尾数据。

执行 Role 定义的 `finalization_fn`：
- 在 target workspace 中 git commit（Phase 0 由 Runner 同时 push；Phase 1+ 由 Coordinator 接手 push）
- 新产出的大文件放入 artifacts 目录，更新 artifacts.yaml，一并 commit（Phase 1+）
- **Hallucination gate（可选）**：Role 可声明 `require_commit=True`，要求 finalize 阶段必须产出至少一个 commit；违反则 Job 失败。对 planner/evaluator 等本来不产 commit 的 Role，默认关闭。
- Phase 1+：通过 unix socket 通知 Coordinator："Agent 完成"，附带退出状态和 metadata

**Agent 不负责**（Phase 1+）：S3 上传、emit `runtime.job.completed`、跑 observation analyzer——这些由 Coordinator finalize 完成（含 runtime/finalize 层 + post-success 软阶段，详见 §3.2、§8.1）。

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

### 5.5 可演化点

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
   │                                  │ 22. Emit runtime.job.           │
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

### 6.4 Trenni 容器原语 API

Trenni 暴露的容器管理接口。**这是动态 Pod 组成的核心机制**——Trenni 不预先知道 Pod 内有哪些 sidecar，Pod 创建时仅启动 Coordinator；其余容器（sidecar、Agent）全部由 Coordinator 在 capability setup 阶段通过此 API 动态拉起。API 本身是纯机械操作，不含 bundle 语义。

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
- 调用者通过 `pod_token` 鉴权——Trenni 在 Pod 创建时签发随机 token（`secrets.token_urlsafe(32)`），通过 `POD_TOKEN` env 注入 Coordinator；Trenni 反查 token → pod_id 后只允许操作该 Pod 的资源
- pod_id 不再出现在 URL 或请求体中（pod_id 在 events 流里满天飞，不是 secret，不能用作鉴权）
- token 仅存活在 Trenni 内存中——Pod 销毁时即时撤销，Trenni 重启时所有 token 失效（届时所有 Pod 也都没了，符合预期）
- 可启动的 image 范围由 bundle.yaml 的 `environment.envelope.allowed_images` 白名单决定；Trenni 在 start 时按此校验
- 资源上限（cpu/memory）同样由 envelope 约束

---

## 7. Event 模型

所有事件统一写入 Pasloe `events` 表，按领域扩展 `detail_*` 表（§3.1）。系统没有独立的 "Trace" 类别——高频的 LLM/Tool/领域交互与低频的 Job/Task 生命周期共用同一存储路径，区别只在于映射到哪张 detail 表。

### 7.1 事件命名约定

`<layer>.<domain>.<state>` 三段式：

| 段 | 含义 | 常见取值 |
|---|---|---|
| **layer** | 哪个组件产出 | `trigger`、`agent`、`runtime`、`supervisor`、`orchestrator`、`observation`、bundle 自定义（如 `factorio`）|
| **domain** | 事件属于哪个领域（决定 detail 表）| `job`、`task`、`llm`、`tool`、`stage`、`rcon`、`entity` …|
| **state** | 领域内的状态位 | `started`、`completed`、`failed`、`launched`、`request`、`response`、`called`、`result`、`spawn_request` …|

入站时 Pasloe 按 domain 路由到对应 detail 表；`state` 字段直接存 event.type 最后一段。

### 7.2 标准事件清单

```
# —— Trigger 层 ——
trigger.manual.received              # 用户手动提交
trigger.external.received            # 外部事件 (GitHub webhook 等)

# —— Job 领域（跨 layer，共享 detail_jobs 表，用 layer + state 区分）——
supervisor.job.launched              # Trenni 创建 Pod
supervisor.job.failed                # 容器 / Pod 不可恢复失败
supervisor.coordinator_post_completion_crash  # post-success 软阶段崩溃（诊断，不改终态）
agent.job.started                    # Agent 容器开始执行
agent.job.completed                  # Agent loop 正常退出
agent.job.failed                     # Agent loop 异常退出
agent.job.spawn_request              # Agent 请求创建新 Job
runtime.job.completed                # Coordinator finalize 全部成功（Job 终态固化）
runtime.job.failed                   # Coordinator finalize 任一失败

# —— Task 领域（detail_tasks 表）——
orchestrator.task.created
orchestrator.task.completed
orchestrator.task.failed

# —— LLM 领域（detail_llm 表）——
agent.llm.request                    # 向 LLM 发送的消息
agent.llm.response                   # LLM 返回的消息（自动算 cost_estimate）

# —— Tool 领域（detail_tools 表）——
agent.tool.called                    # 工具被调用 (含参数)
agent.tool.result                    # 工具返回结果

# —— Stage 领域（可选，detail 表随实现决定）——
agent.stage.transition               # 阶段转换

# —— Observation 领域（由 Coordinator post-success 软阶段产出）——
observation.<analyzer_name>          # 具体 analyzer 的发现
observation.analyzer_failed          # 单个 analyzer 异常
observation.stage_timeout            # 整个 analyzer 阶段超时

# —— Bundle 自定义领域（bundle 注册 detail 表）——
factorio.rcon.sent                   # RCON 命令发送
factorio.rcon.received               # RCON 响应
factorio.entity.*                    # 实体操作记录
```

### 7.3 Job 终态合成（沿用 ADR-0020）

Job 的规范终态不是任意单一事件，而是三层证据的统一解释。任一层失败 → Job 不可被解释为成功。

| 层 | 信号事件 | 缺失含义 |
|---|---|---|
| Agent | `agent.job.completed` / `agent.job.failed` | Agent loop 未走完（崩溃 / OOM in Agent 容器） |
| Runtime / Finalize | `runtime.job.completed` / `runtime.job.failed` (Coordinator emit) | Coordinator 未到 finalize 或 finalize 抛异常前崩溃 |
| Supervisor | `supervisor.job.launched` 后必须有上面两层任一终态信号；否则 Trenni 在 Pod 终结时补发 `supervisor.job.failed` | 容器 / Pod 层面的不可恢复失败（image pull、OOMKilled、节点宕机等） |

**合成规则**（Trenni 与投影侧共享）：

```
terminal_state(job_id) =
    if exists supervisor.job.failed              → failed (cause = supervisor)
    elif exists runtime.job.failed               → failed (cause = finalize)
    elif exists agent.job.failed                 → failed (cause = agent)
    elif exists runtime.job.completed
         AND exists agent.job.completed          → completed
    else                                         → indeterminate
```

`indeterminate` 不应被任何投影渲染为 "completed"。Trenni 的 supervisor 层兜底逻辑会在 Pod 终结后短暂窗口（如 30s）内将 `indeterminate` 转为 `supervisor.job.failed`。

**Phase 0 的单层判定**：Phase 0 没有 Coordinator 和 Supervisor，Runner 直接产出 `agent.job.*`。Job 终态在 Phase 0 就是 `agent.job.completed` / `agent.job.failed`，不走三层合成。三层合成从 Phase 1（引入 Coordinator + Trenni 的 Pod 生命周期管理）起生效。

**Post-success 阶段的事件不进入终态合成**：

`observation.*`、`observation.analyzer_failed`、`observation.stage_timeout`、`supervisor.coordinator_post_completion_crash` 都属于 Coordinator 在 emit `runtime.job.completed` 之后产生的事件（详见 §8.1）。它们不参与上述合成规则——Job 终态在 `runtime.job.completed` emit 时已固化，post-success 阶段的任何失败仅作诊断信号，不能把已固化的 `completed` 反转为 `failed`。

具体地：若 Trenni 看到 Pod 异常退出但 Pasloe 中已有 `runtime.job.completed`，**不补发 `supervisor.job.failed`**，仅记 `supervisor.coordinator_post_completion_crash`。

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
  "type": "runtime.job.completed",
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

**`bundle_sha` 是 Job 事件的标配字段**——`agent.job.started` / `runtime.job.completed` 都应在 `data` 中带 `bundle_sha`，作为演化对比和 `published_refs` 构造的锚点。

---

## 8. Observation 与演化闭环

### 8.1 Observation 作为 Coordinator finalize 的 post-success 阶段

Observation analyzer 是**确定性纯函数**：输入本 Job 的 events（含领域 detail 派生的结构化列），输出 observation 事件。它的职责粒度与 Job 完全对齐——只看本 Job 的 events，不跨 Job 聚合。因此放在 Job 的 Pod 内、Coordinator finalize 末尾执行最自然：bundle 代码留在 bundle 的 Pod 里运行，零额外组件、零依赖污染、零跨进程协调。

**触发位置**：Coordinator finalize 拆为两个子阶段——

```
Coordinator finalize:
    1. 收 Agent 完成信号
    2. git push (bundle + target)              ┐
    3. S3 upload (artifacts.yaml diff)         │ runtime/finalize 层
    4. 任一失败 → emit runtime.job.failed → 退出│ (失败计入 Job 终态)
    5. 全部成功 → emit runtime.job.completed   ┘ ← Job 终态在此固化
    ─────────────────────────────────────────────
    6. 加载 observations/ 目录下的 analyzer    ┐
    7. 查 Pasloe events (按本 job_id)          │
    8. 逐个调用 analyzer(events)               │ post-success 软阶段
    9. emit observation.*                     │ (失败不影响 Job 终态)
   10. analyzer 异常 → emit                   │
       observation.analyzer_failed            │
   11. Coordinator 退出                       ┘
```

**关键不变量**：第 5 步之后 Job 终态 = `completed` 已固化，第 6–10 步任何失败都不能改变这一结论。一个写错的 analyzer 最多让本 Job 少几条 observation 事件 + 多一条 `observation.analyzer_failed`。

**约束**：

1. **不递归**：observation.* 不在 Coordinator 触发链上，自动满足，无需事件类型白名单。
2. **幂等**：每个 `(job_id, analyzer_name)` 只允许产出一次 observation。键的用途：
   - 同一 Job 万一被 replay（理论上不该发生）的去重
   - 离线 backfill 工具（§8.3）的去重
   - 约束前提：Job 绑定一个固定的 `bundle_sha`，所以同一 `(job_id, analyzer_name)` 下 analyzer 的源码也是固定的，无需把 analyzer 版本显式编进键里。想针对同一 Job 用新 analyzer 版本重跑，须显式通过 backfill 工具带上 `--force` / `--run-tag` 绕过去重。
3. **隔离失败**：单个 analyzer 抛异常不影响其他 analyzer，逐个 try/except。
4. **资源限制**：Coordinator 给 analyzer 阶段单独设超时（默认 30s 总预算）；超时则中断剩余 analyzer 并 emit `observation.stage_timeout`。
5. **依赖**：analyzer 跑在 Coordinator 容器里，可调用 Coordinator 镜像 + bundle pyproject.toml 提供的 Python 依赖，与 bundle 其他代码共用一套环境。

**对 Trenni 的影响**：Trenni 完全不接触 analyzer——既不调用，也不为其状态合成兜底。如果 Coordinator 在第 5 步之后、第 11 步之前崩溃（比如 analyzer OOM 拖死容器），Trenni 看到 Pod 异常退出但**已有 `runtime.job.completed`**，不补发 `supervisor.job.failed`，仅记一条诊断事件 `supervisor.coordinator_post_completion_crash`。Job 仍然 = completed。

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
  - [x] 内置工具：`bash`、`spawn`（emit `agent.job.spawn_request`，但 Phase 0 无人消费）
  - [x] Git 操作：pygit2
  - [x] Event emit → Pasloe（含 `agent.llm.*` / `agent.tool.*` / `agent.stage.transition` / `agent.job.*`）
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

> 实现状态快照（2026-04-17）：主链路已基本跑通（Trenni + Coordinator + Agent + volumes + CLI）。

**目标**：Scheduler 管理 Job 生命周期，Pod 模型完整运行（Coordinator + Agent + 共享 volumes）。简单的 spawn 链路可运行。

**功能清单**：
- [x] Trenni v2 调度引擎
  - [x] 事件消费循环 (poll Pasloe)
  - [x] 创建 Task (pending) + 创建 root Job (从 trigger 事件)
  - [x] spawn 请求处理：创建子 Job / 子 Task
  - [x] Job 终态检测 → 更新 Task 状态
  - [x] Crash recovery：从 Event Store replay 重建状态
- [x] Trenni 容器原语 API（统一前缀 /pods/{pod_id}/containers，详见 §6.4）
  - [x] POST   /pods/{pod_id}/containers          # start
  - [x] DELETE /pods/{pod_id}/containers/{cid}    # stop
  - [x] GET    /pods/{pod_id}/containers/{cid}    # status
- [x] Pod 编排
  - [x] Podman pod 创建 / 等待 / 销毁
  - [x] Named volumes 生命周期
- [x] Coordinator 容器
  - [x] 通用镜像 (git + Python runtime)
  - [x] git clone bundle/target → volumes
  - [x] 加载 capabilities/ setup/finalize fn
  - [x] 通过 Trenni API 启动 Agent 容器
  - [x] Coordinator ↔ Agent unix socket 通信
  - [x] git push + emit job 事件
- [x] Agent 容器
  - [x] 从 volumes 加载 bundle 代码
  - [x] 4 阶段执行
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

> 实现状态快照（2026-04-17）：S3、observation、sidecar capability 框架、observation 累积触发、optimizer→implementer 机制链路均已落地；闭环已验证到 implementer Job 启动。剩余验收项是 implementer 真实产出 commit 并完成一次“再次提交使用新代码”的完整演化验证。Phase 2 core 完成，full closure 待补最后一跳。

**目标**：带 sidecar 的完整 Pod（Factorio server 在 Pod 内），S3 大文件管理，Observation 自动分析并触发演化。自动跑通采矿机优化链路。

**功能清单**：
- [x] Sidecar 支持
  - [x] Coordinator 通过 Trenni API 启动 sidecar 容器（由 capability.setup() 调用）
  - [x] 等待 sidecar ready（capability.setup() 同步阻塞，内部可 poll）
  - [x] Finalize 阶段停止 sidecar（capability.finalize() 调用 Trenni DELETE）
  - [x] smoke-bundle/capabilities/ping_sidecar.py 覆盖完整生命周期
  - [x] factorio-bundle/capabilities/factorio_server.py — Factorio headless sidecar，RCON 就绪后返回
- [x] S3 集成
  - [x] Coordinator setup: 读 artifacts.yaml → S3 download → volumes
  - [x] Coordinator finalize: 检测 artifacts.yaml 变更 → S3 upload → git push
- [x] Observation post-success 阶段（Coordinator 内）
  - [x] Coordinator emit runtime.job.completed 之后进入软阶段
  - [x] 加载 bundle observations/，按 `(job_id, analyzer_name)` 幂等键去重
  - [x] 查 Pasloe events + 领域 detail（按本 job_id），跑 analyzer
  - [x] Emit observation.*；analyzer 失败 → emit observation.analyzer_failed
  - [x] 阶段超时（有超时保护）→ emit observation.stage_timeout
- [x] Trenni 兜底新分支：发现 Pod 异常退出但已有 runtime.job.completed → 仅记 supervisor.coordinator_post_completion_crash，不改终态
- [x] 累积触发
  - [x] N 条 observation 累积后自动创建 Review Task (optimizer)
  - [x] Optimizer → Implementer 链路（optimizer 调用 spawn() 传递 PROPOSAL）
- [x] Bundle 演化
  - [x] Implementer Job 修改 Bundle 代码，git commit
  - [x] Coordinator push → 下次 Job 自动使用新代码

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
- `Phase 2 core smoke`：已覆盖 worker + sidecar + observation + 累积触发 + optimizer→implementer 机制链路
- `Phase 2 full closure smoke`：尚缺 implementer 真实提交 bundle 代码，并再次提交同类任务验证新 `bundle_sha` 生效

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
| Scheduler | 2460 行 God Object，执行 bundle 代码 | 事件消费 + 调度 + 容器原语 API，不执行 bundle 代码 |
| Pod 内编排 | 无 (单 container) | Coordinator 引导，Agent/Sidecar 由 capability 动态拉起 |
| Runner 路径 | 双轨 (capability + preparation_fn) | 单一 4 阶段路径 |
| Event Store | 领域表模型（events + detail_*） | **沿用 v1 领域表模型**；去掉 v1 的 Webhook 主路径，Scheduler 改为主动 poll |
| 事件概念 | events + 领域 detail（无 Trace 概念） | 保持一致——**没有独立 Trace 概念**，LLM/Tool 交互与生命周期事件同表，按 domain 分 detail |
| 大文件 | 无方案 / 宿主挂载 | S3 + artifacts.yaml 引用 + Coordinator 管理 |
| Bundle 获取 | monorepo evo/ + 宿主挂载目录 | 独立远程 git 仓库，容器内 `git clone` 拉取，**不挂载宿主**；单长期分支 + 临时工作分支 |
| LLM 适配 | 自建 UnifiedLLMGateway | OpenAI 兼容，单接口 |
| Git 库 | GitPython | pygit2 |
| Observation | Scheduler 内执行 analyzer fn，混在调度循环 | Coordinator finalize post-success 软阶段，Pod 内执行；失败不影响 Job 终态 |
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
├── trenni/                  # Scheduler
│   ├── trenni/
│   │   ├── supervisor.py    # 事件消费 + 调度决策
│   │   ├── state.py         # Task/Job 状态 (从事件重建)
│   │   ├── pod_manager.py   # Pod 创建/等待/销毁
│   │   ├── container_api.py # 容器原语 API server
│   │   └── config.py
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

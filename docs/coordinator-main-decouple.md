# Coordinator `main.py` 解耦与拆分方案

> 术语说明：本文中保留的旧称呼 `JobManager`，在当前代码里对应 `Supervisor`。若与实现命名不一致，以代码为准。

**状态**: Draft v1（供 reviewer 判断后拆任务）
**日期**: 2026-04-18
**范围**: `coordinator/src/coordinator/main.py`、`capability.py`、`socket_server.py`、Trenni 侧 pod env 注入

---

## 0. 背景

当前 `main.py` 584 行、`main()` 函数本体 ~170 行单一 `try/except/finally`，覆盖 PREPARE / BIND / START / WAIT / FINALIZE / POST-SUCCESS 全部阶段。随着 capability 机制增加（S3、observation 分析器、POD_TOKEN 认证），`main()` 已经成为每个新特性都要往里塞一点的"上帝函数"。

本文档列出需要改的点、改动的理由、已考虑的权衡、以及建议的任务拆分顺序，供 reviewer 判断是否展开执行。

---

## 1. 确定保留的现状（不改）

- **bundle 的 clone 保留在 coordinator**。bundle 是 coordinator 的配置来源（capability 模块、observation 分析器、`bundle.yaml`），是 capability **上游**而非 capability 的产物。bundle 的只读性和角色判定属于"能力侧"决策，不下沉到 capability。
- **`role`、`goal`、`job_id`、`task_id`** 等业务字段保留为 `CoordinatorConfig` 顶层字段，继续从 Trenni 传入。
- **3 层终态综合**（supervisor > runtime > agent）在 Trenni 侧，coordinator 不动。

---

## 2. 待改动点清单

### 2.1 【高】拆分 `main()` 大 try-catch

**现状**: `main.py:251-401` 单个 `try:` 覆盖五个阶段，`except Exception` 笼统映射到 `runtime.job.failed`。

**问题**:
- 错误归因模糊，事件里没有 stage 字段。
- 清理逻辑挤在单一 `finally`，无法按阶段回滚。
- 不可单元测试。

**改法**: 拆成阶段函数，每个阶段自己负责自己的语义错误映射：

```
_stage_prepare(cfg)           -> PrepareResult(bundle_sha, bundle_yaml, caps, s3, old_artifacts)
_stage_start_agent(cfg, ...)  -> socket.socket (已 bind 并启动了 agent)
_stage_wait(cfg, server)      -> AgentResult
_stage_finalize(cfg, ...)     -> None  (调 finalize / 上传 artifacts / push / emit)
_stage_post_success(cfg, ...) -> None  (软阶段，独立 try)
```

外层 `main()` 变薄：顺序调用阶段；捕获异常时附带 `stage` 字段 emit `runtime.job.failed`。`post_success` 单独 try/except，不改 job 终态。

**非目标**: 不把 post-success 迁出 coordinator；它仍然是"成功后软阶段"。

---

### 2.2 【高】Capability 返回 `(ok, events)`，由 coordinator 代发事件

**现状** (`capability.py:34-58`):
```python
def run_capability_setup(caps, *, job_id, trenni_url, pod_token) -> None
```
capability 拿到 `trenni_url` + `pod_token`，自己决定挂卷/挂网络、自己 emit 事件、失败 raise。

**问题**:
- capability 作者要懂 emitter、事件契约、错误包装 —— 职责泄露。
- 失败时谁 emit `capability.failed` 不明确（现在靠 exception 冒泡到大 catch，事件内容靠 coordinator 猜）。
- 无法 mock 测试（每个 cap 要起 Trenni fake）。

**改法**: 引入 `CapabilityContext` + `CapabilityResult`：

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
    type: str
    data: dict

@dataclass
class CapabilityResult:
    ok: bool
    events: list[EventSpec] = field(default_factory=list)
    error: str | None = None

def setup(ctx: CapabilityContext) -> CapabilityResult: ...
def finalize(ctx: CapabilityContext) -> CapabilityResult: ...
```

coordinator 负责：
- 构造 `ctx`
- 调用 capability，收到 `result.events` 逐条 emit
- `result.ok=False` 时 emit `capability.failed` 并抛出（终止 stage）

**兼容性**:
- 这是一次 **breaking change**。旧签名 `setup(*, job_id, trenni_url, pod_token)` / `finalize(*, job_id)` 不再承诺兼容，bundle capability 必须迁移到 `setup(ctx)` / `finalize(ctx)`。
- 可接受的“遗留容错”仅限于：能力模块已经迁移到 `ctx` 签名，但仍返回 `None` 或直接抛异常；coordinator 会把这两种情况分别视为“legacy success”与“legacy failure”处理。

**失败兜底语义**:
- capability 自己应尽量在发生副作用后立即把对应事件追加到本地 `events` 列表，再返回 `CapabilityResult`。
- coordinator 侧 runner 在跨 capability 链条上需要保留 `all_events`；如果后续 capability 直接崩溃，`CapabilityError.events` 应包含“此前已累积的成功事件 + 当前 capability.failed”，避免事件流丢失已经发生的 side effect。
- 不引入 `yield`/generator 合约。当前需求是“失败时不丢事件”，不是“流式进度汇报”；生成器会额外引入消费生命周期和兼容复杂度，不值得。

**权衡**: 失去"流式进度"能力 —— 如果某个 capability 要跑几分钟并汇报中间态，需要加个 `emit_progress` 回调。目前没有这种 capability，先不上。

---

### 2.3 【中】POD_* 环境变量由 Trenni 统一注入

**现状**: coordinator 里 `_resolve_pod_id`、`_resolve_trenni_api_url` 有 hostname fallback 兜底，说明契约漏了。`bundle_volume`、`target_volume`、`comms_volume` 默认值硬编码在 `CoordinatorConfig`。

**改法**: Trenni 建 pod 时往 coordinator（以及将来的 agent）env 一并注入：

```
POD_ID
POD_TOKEN
POD_BUNDLE_VOL      # e.g. /volumes/bundle
POD_TARGET_VOL
POD_COMMS_VOL
POD_TRENNI_URL      # e.g. http://127.0.0.1:9090
```

coordinator 侧：
- 删除 `_resolve_pod_id`、`_resolve_trenni_api_url`
- `CoordinatorConfig` 里这些字段改为无默认值、必填；缺失直接 fail-fast
- 卷名规则（`{pod_id}-{bundle,target,comms}-vol`）在 `_build_agent_launch` 里继续用，但现在 pod_id 来自环境，不再猜 hostname

**Trenni 侧**: `JobManager` 在建 pod 时把上述 env 作为 pod 级默认（或每个 container 都塞一份）。需要一个 test 覆盖 env 完整传递。

---

### 2.4 【中】`accept_agent_result` 总读取时长无上界

**现状** (`socket_server.py:43-76`): `server.settimeout(timeout_seconds)` 给了 accept 超时；但 L59-63 的 recv 循环只有 `conn.settimeout(30.0)`（每次 recv 超时 30s）。Agent 只要每 29 秒发 1 字节，就能让 coordinator 卡无限久。

**改法**: 进入 recv 循环前记 `deadline = time.monotonic() + read_timeout`，每次 `conn.settimeout(max(0.1, deadline - now))`。`read_timeout` 建议 60s（summary payload 通常几 KB）。

**独立小 patch，不阻塞其他改动。**

---

### 2.5 【中】Capability 拥有 target 工作区生命周期（不拥有 bundle）

**现状**: `main.py:257-258` 无条件 `git_clone(target)`；`L359-360` 无条件 `git_push(bundle)` + `git_push(target)`。硬编码 git 假设，且 bundle/target 的角色语义混在 coordinator 里。

根据 P0 确定：**bundle clone 保留在 coordinator**（bundle 是 coordinator 的配置源，不是 capability 的产物）。

**改法**: 只把 **target 工作区准备** 下沉为 capability：

- 新增 `git` capability：
  - `setup(ctx)`：在 `ctx.workspace_path` 执行 `git clone` + 身份配置
  - `finalize(ctx)`：检查 diff，按 `ctx.role` 判断是否 push（见 memory `change_role_push.md`）
- coordinator 只保证 `target_volume` 存在且可写，不 clone 也不 push target
- coordinator 仍然 clone bundle、push bundle（bundle push 的角色判定保留在 coordinator，因为它不是能力可选项）
- bundle 的 `capabilities:` 列表里显式声明 `git`（或有 target 就必填）

**权衡**:
- 依赖 2.2 的新契约稳定后才能做（capability 要能返回 events，比如 `capability.git.pushed` 带 commit sha）。
- 现有 bundle yaml 需要迁移增加 `git` 到 capabilities 列表。
- 若 bundle 声明了 target 但没声明 git capability，需要 fail-fast 明确报错。

**capability 模块位置**: bundle 内，禁止 coordinator 代码树内登记。所有 capability 必须随 bundle SHA 版本化，避免隐式升级导致的 drift。Coordinator 不提供任何 "built-in" capability registry。

---

## 3. 执行顺序建议

| 顺序 | 任务 | 依赖 | 风险 |
|------|------|------|------|
| 1 | 2.1 拆阶段函数 | 无 | 低（纯重构，行为不变） |
| 2 | 2.4 recv 总超时 | 无 | 低（独立 patch） |
| 3 | 2.2 capability 返回契约 | 2.1 | 中（契约变更，影响 capability 作者） |
| 4 | 2.3 POD_* env 注入 | 无，但最好在 2.1 之后 | 中（跨 Trenni / coordinator） |
| 5 | 2.5 target 下沉到 git capability | 2.2 + 2.3 | 高（bundle 迁移 + 角色分支落位） |

---

## 4. 验收点

每个任务完成的验收建议：

- **2.1**: 原有 smoke test 通过；失败路径的事件里包含 `stage` 字段；`main()` 本体 ≤ 60 行。
- **2.2**: 至少一个 capability（示例 cap 或现有 cap）迁移到新签名；新增 capability 单元测试不依赖 Trenni fake。
- **2.3**: coordinator 中 `_resolve_pod_id` / `_resolve_trenni_api_url` 被删除；Trenni 端新增 env 传递 test。
- **2.4**: socket_server 新增一个单测：慢速 trickle 数据触发总超时。
- **2.5**: 新建 git capability；coordinator 不再直接 `git_clone(target)` / `git_push(target)`；现有 bundle 迁移完成 smoke test 通过。

---

## 5. 非目标（明确不做）

- 不把 bundle 的 clone 下沉到 capability
- 不重写事件 schema
- 不迁移 observation 分析器的软/硬阶段语义
- 不改 Trenni 的 3 层终态综合逻辑
- 不引入 capability 流式进度回调（无实际需求）

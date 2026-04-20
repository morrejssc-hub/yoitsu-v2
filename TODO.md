# Yoitsu-v2 暂缓项清单

记录已讨论、有共识但当前不做的工程改造。每条注明：动机、暂缓原因、重新考虑触发条件。

`redesign.md` 仍是设计权威；本文件只记"想做但暂缓"的工程改造，避免它们被遗忘或在不合适的时机被仓促引入。

---

## 1. JobManager 后端抽象 + `podman kube play` 化

**动机**

- 让 JobManager 可以替换后端（`PodmanJobManager` / `KubernetesJobManager`），为 redesign §10 "Phase 3+ 评估 k8s" 铺路。
- 把 Pod / container 创建从 imperative `podman run` 统一为 declarative k8s YAML 模板；同一份模板既能喂 podman 又能喂 kubectl。

**暂缓原因**

`podman kube play` 没有"往运行中的 Pod 增量加 container"的语义——k8s 里 Pod spec 本身不可变，`podman kube play --replace` 会 tear down 整个 Pod 再重建，杀掉运行中的 Coordinator / Agent。

而 yoitsu 的 Pod 模型（redesign §6.1）要求 Pod 起来时**只有 Coordinator**，Agent 和 sidecar 由 capability.setup() 通过 container_api 动态拉起。这与 `kube play` 的 declarative apply 模型在 podman 当前实现下无法两全。

**重新考虑触发**

任意一项：

- `podman kube play` 增加 Pod 增量更新能力（关注 podman 上游 roadmap）；或
- yoitsu 决定改 Pod 模型为"启动时一次性 declare 所有 container"（需重写 redesign §6 + capability 抽象）；或
- 项目实际开始迁 k8s（届时 ephemeral container / `kubectl exec` 等可作为 declarative add 的替代路径）。

**当前如何不被绊倒**

- JobManager 的对外接口（`launch_job` / `destroy_job` / 容器原语 API）保持后端无关——未来换实现只动 JobManager 内部，不破 TaskManager 与 Coordinator client。

---

## 2. `CapabilityContext` 字段收敛（coordinator-main-decouple 后续）

**动机**

目前 `CapabilityContext` 塞了 `job_id / task_id / goal / role / trenni_url / pod_token / bundle_path / target_path / bundle_repo / target_repo / bundle_sha / agent_result` 共 12 项。其中 `task_id`、`goal` 几乎没有真实使用场景 —— 事件丰富化是 coordinator 的职责（capability 只返回 `(type, data)`），capability 没必要知道 task 级语义。

**暂缓原因**

当前没有 capability 真的依赖这两个字段，改动安全；但删除是一个契约 breaking change，影响所有 bundle 作者，值得和其他 capability 合约清理一起做（比如引入正式的 capability 版本号、或者把 `CapabilityContext` 拆成 `Required` + `Optional` 两段）。

**重新考虑触发**

任意一项：

- 新增第二类需要类似上下文"切片"的 capability（比如 observation、secret management），届时一起设计 context 分层；
- bundle 作者反馈 context 字段太多用不明白；
- 第一次需要给 `CapabilityContext` 加 breaking 字段，顺便清理。

**当前如何不被绊倒**

- capability 作者自行克制使用 `task_id / goal`；coordinator 方不在事件 payload 里依赖 capability 回填这两项（已经是现状）。

---

## 3. `_emit_job_failed` 解耦 `traceback.format_exc()` 栈状态依赖

**动机**

`coordinator/main.py:_emit_job_failed` 内部调 `traceback.format_exc()`，依赖它被**同步**、**在 except handler 栈内**调用。当前调用路径合规，但这是一个隐性约束，下次有人把 `_emit_job_failed` 挪进 `finally` 或异步任务里就会拿到空字符串。

**暂缓原因**

改动本身很小（改为 `traceback.format_exception(exc)` + 用 `exc.__traceback__`），但会小幅动到函数签名/调用点；等下一次 stage 机制迭代时顺手改。

**重新考虑触发**

- `_emit_job_failed` 需要被新增调用点（非 except 直接调用）；
- 或引入 async coordinator 阶段（调用栈不再与 except 一致）。

**当前如何不被绊倒**

- 只从 except 块**同步**调用 `_emit_job_failed`，不要挪进 `finally` 或起任务。

---

## 4. Factorio bundle 独立 repo 的 capability 迁移

**动机**

`coordinator-main-decouple` Task 3/5 要求 bundle capabilities 迁移到新契约（`CapabilityResult` 签名）并新增 `git` capability。yoitsu-v2 这边 `factorio-bundle/capabilities/*.py` 被 .gitignore，不在本仓库提交范围。

**暂缓原因**

bundle 是独立 repo，需要在 bundle repo 内单独提 PR：
- `factorio_server.py` 迁移到 `setup(ctx) -> CapabilityResult` / `finalize(ctx) -> CapabilityResult`
- 新增 `git.py`（target workspace clone/push，含 role-based push 判定）
- `bundle.yaml` 的 `capabilities:` 列表新增 `git`

**重新考虑触发**

- coordinator 侧 smoke test 通过后，在 bundle repo 内立刻提交（否则 smoke test 跑不起来）。

**当前如何不被绊倒**

- 这是 smoke test 的**硬依赖**；smoke test 失败首个怀疑点就是 bundle 里缺 `git.py` 或 capability 签名还是老的。


## 5. Trenni Lifecycle

start/pause/resume/stop

---

## 6. Task 级事实验证层（evaluator / analyzer 幻觉兜底）

**动机**

Pipeline 已移除 `require_commit` 硬 gate —— agent clean stop 即 job 成功。这让"已完成所以不 commit"这类幂等 run 不再误判，但也把"agent 声称完成实际没做"这类幻觉的判定责任完全挪到了上层。

目前闭环缺口：implementer 说"已实施"但文件根本不存在 / 内容不对 → job 成功 → 下游 worker 才会踩到。虽然 observation→optimizer→implementer 的链路能最终发现，但错误点离原因太远，排障成本高。

**设想方案**

任一：
- 新增 `evaluator` role，在 implementer 完成后自动 spawn，按 PROPOSAL 验证文件存在 + 内容符合描述，不符时发 `evaluator.verification.failed` 事件
- 把验证合并进 analyzer（`observations/*.py`），利用现有 observation 管线，无需新 role
- Coordinator capability 层在 finalize 时做轻量断言（比如"workspace HEAD 相比 clone 时必须有 diff"），但这会回到 `require_commit` 的老路，慎用

**暂缓原因**

- 当前系统 analyzer 机制已在，优先完善 analyzer 路径而非新增 role
- 需先跑几轮真实 smoke 看幻觉到底多频繁，再决定投入方式
- evaluator 会再加一层 job 数/延迟成本，需要权衡

**重新考虑触发**

- smoke test 出现 implementer 假完成导致 worker 级失败；
- 或 orchestrator 任务链路收敛慢（幻觉重试成本过高）；
- 或 bundle 作者主动要求对 implementer 产物做结构化校验。

**当前如何不被绊倒**

- prompt 里要求 implementer 完成前 `cat` + `git log` 自验证（已是现状）；
- 下游 worker 的失败事件里带上"读不到预期文件"的具体原因，便于事后定位。

---

## 7. Coordinator `_stage_finalize` 重复 push 导致 non-fast-forward 错误

**动机**

演化冒烟测试中发现：runner 侧的内置 finalization（`_try_git_commit`）已在 agent 执行后将 workspace 变更 push 到 target_repo；但 coordinator 的 `_stage_finalize`（`main.py:477`）随后又对 `bundle_repo` 调用一次 `git_push`。

当 `bundle_url == target_repo`（smoke test 默认配置）时，两次 push 指向同一 remote：
- 第一次（runner）：成功，remote SHA 前进；
- 第二次（coordinator finalize）：失败，本地 clone 落后 → `_pygit2.GitError: cannot push because a reference that you are trying to update on the remote contains commits that are not present locally`

同时，与 implementer 并发运行的 worker 也在 finalize 时推送旧 SHA，同样触发此错误，导致 coordinator.job.failed。实际演化结果（SHA 变更）不受影响，但日志里出现误导性的 job failure，且 Trenni 的 task.failed 事件可能影响后续 observation 计数。

**暂缓原因**

- 当前 coordinator finalize 里这次 push 的意图不完全明确（可能是为 worker 推 observations/artifacts，也可能是历史遗留）；需先确认它的语义再决定删除还是改为 fetch-rebase-push；
- 已知 smoke test 依然 pass，演化功能正确，紧急度低；

**重新考虑触发**

- coordinator.job.failed 导致 Trenni 误判 task 失败并触发非预期重试；
- 或引入真正的 artifact push 需求，届时统一设计 finalize push 路径。

**当前如何不被绊倒**

- Trenni 侧 `orchestrator.task.failed` 已由真实的 job 失败决定，目前 implementer 的 push 成功（git.pushed 事件正常），coordinator.job.failed 只影响 task 状态标记；
- 监控 `coordinator.job.failed` 事件的 `stage: finalize` 字段可快速区分此类误报。

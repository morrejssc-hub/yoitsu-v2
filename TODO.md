# Yoitsu-v2 暂缓项清单

记录已讨论、有共识但当前不做的工程改造。每条注明：动机、暂缓原因、重新考虑触发条件。

当前权威设计见 `docs/README.md` 下列出的 `docs/design/` 文档。`redesign.md` 只保留历史背景；`docs/reports/` 只保留报告，不作为实现契约。

---

## 1. Supervisor 后端抽象 + `podman kube play` 化

**动机**

- 让 Supervisor 可以替换后端（`PodmanSupervisor` / `KubernetesSupervisor`），为后续 k8s 迁移铺路。
- 把 Pod / container 创建从 imperative `podman run` 统一为 declarative k8s YAML 模板；同一份模板既能喂 podman 又能喂 kubectl。

**暂缓原因**

`podman kube play` 没有"往运行中的 Pod 增量加 container"的语义——k8s 里 Pod spec 本身不可变，`podman kube play --replace` 会 tear down 整个 Pod 再重建，杀掉运行中的 Coordinator / Agent。

而 yoitsu 的 Pod 模型要求 Pod 起来时**只有 Coordinator**，Agent 和 sidecar 由 capability setup 通过 container primitives 动态拉起。这与 `kube play` 的 declarative apply 模型在 podman 当前实现下无法两全。

**重新考虑触发**

任意一项：

- `podman kube play` 增加 Pod 增量更新能力（关注 podman 上游 roadmap）；或
- yoitsu 决定改 Pod 模型为"启动时一次性 declare 所有 container"（需重写 `docs/design/trenni-pod-runtime.md` + capability 抽象）；或
- 项目实际开始迁 k8s（届时 ephemeral container / `kubectl exec` 等可作为 declarative add 的替代路径）。

**当前如何不被绊倒**

- Supervisor 的对外接口（`launch_job` / `destroy_job` / container primitives）保持后端无关，未来换实现时不破 Orchestrator 与 Coordinator client。

---

## 2. `CapabilityContext` 字段收敛

**动机**

目前 `CapabilityContext` 塞了 `job_id / task_id / goal / role / trenni_url / pod_token / bundle_path / workspace_path / bundle_repo / workspace_repo / bundle_sha / agent_result` 共 12 项。其中 `task_id`、`goal` 几乎没有真实使用场景 —— 事件丰富化是 coordinator 的职责（capability 只返回 `(type, data)`），capability 没必要知道 task 级语义。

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

## 4. Trenni Lifecycle

start/pause/resume/stop

---

## 5. PR resolver 自动修复（Phase 4）

**动机**

- 当 GitHub webhook 报告 `ci_failed` 或真实可确认的 merge conflict 时，自动派生修复 job，减少人工重跑与人工 cherry-pick。
- 把 branch + PR 流程的最后一段闭环补齐，让 GitHub 成为 merge gate，yoitsu 只负责异步修复。

**暂缓原因**

当前 Trenni 的 task terminal model 把 entry/exit job 完成视为 task 完成；在这个模型里，PR 失败信号到达时再往同一 task 里注入 resolver job，会与“completed task 不再调度新 job”的约束正面冲突。

另外，原设计里打算通过 `pull_request.synchronize + mergeable=false` 推断 `pr_conflict`，但 GitHub 对 `mergeable` 的可靠语义是在 `GET /pulls/{number}` 响应里，而不是 webhook 契约本身。继续把 Phase 4 硬接进当前状态机，只会把编排层做得比问题本身更复杂。

**重新考虑触发**

任意一项：

- Trenni 引入明确的“PR 后处理 / repair”任务模型，允许 PR 信号落到独立 task，而不是重开已完成 task；
- 或 webhook 冲突信号改为可验证来源（例如显式补 `GET /pulls/{number}` 查询，或改由别的稳定事件源驱动）；
- 或真实运行中人工处理 PR 失败已成为持续性瓶颈，值得为此重做状态机边界。

**当前如何不被绊倒**

- Phase 3 只保留 ingress → `ingress.github.received` → `orchestrator.pr.updated` 的信号路径，不在 Trenni 内自动 spawn resolver job。
- CI 失败 / merge conflict 先走人工处理或重跑；若 Phase 3 也要推迟，短期 fallback 仍是给 git capability 加受限的 rebase-retry loop，而不是把 repair 逻辑塞进现有 task 生命周期。

---

## ~~6. Task 级事实验证层~~（概念合并，2026-04-20）

evaluator 已作为 exit role 概念内建于 Trenni 调度层（`default_exit_role`），不需要额外实现。

---

## ~~7. Coordinator `_stage_finalize` 重复 push~~（已解决，2026-04-20）

bundle 是 coordinator 的只读加载物，不再在 finalize 阶段 push。workspace 的 clone/push 统一下放到 capability（`factorio-bundle/capabilities/git.py`）。同时把 `target_path/target_repo` 概念重命名为 `workspace_path/workspace_repo`，消除"target"带来的歧义。

---

## 9. 演化评测边界 / epoch / audit suite

**动机**

自演化闭环（observation → optimizer → implementer）已跑通 Phase 2，但当前没有机制回答"这次演化真的更好了吗"。需要引入最小版本的 epoch / audit 机制：冻结一次比较周期内使用的 baseline bundle、candidate bundle、evaluator bundle、suite manifest、promotion rule，跑一组固定 audit tasks，记录 keep / promote / reject。

**暂缓原因**

当前还没有跑过一轮完整的 candidate → audit → promote 循环，过早定义 `baseline_bundle_sha` / `evaluator_bundle_sha` / `promotion_rule_version` / `epoch_id` 等契约，会在 `docs/design/` 里再堆一批未经验证的前瞻性术语，违背刚做完 2026-04-23 对齐的精神。先让 observation 跑出长期运行证据，再回头写契约。

先落地的前置动作是 `docs/proposals/2026-04-23-task-environment-fingerprint.md`——没有环境指纹，audit 比较不可重建。

**重新考虑触发**

任意一项：

- 任务环境指纹已落地，两次同配置运行可通过 digest 对比；
- observation pipeline 稳定连续运行超过一周，有可比较的演化样本；
- 已手动做过一次 baseline vs candidate 的对比并得出结论，值得沉淀为机制。

**当前如何不被绊倒**

- 不在事件 payload 里散养"疑似 epoch"字段；任何新增 bundle 级字段都走 `artifact-reference-model.md` 的 `git_ref`。
- 演化尝试的比较，先用手工脚本 + smoke test，不进 Trenni 调度层。

---

## 10. 演化周期事件契约

**动机**

让"本次候选是谁 / 本次基线是谁 / 当前 evaluator / suite / rule / 结论"这件事本身进入事件流，可追溯。

**暂缓原因**

与第 9 项同步——没跑过一轮之前不定义事件名。

**重新考虑触发**

第 9 项 epoch 机制最小版本落地后顺带。

---

## 11. Bundle 演化权限边界

**动机**

bundle 可以改什么 / 在同一 epoch 内不能改什么 / 哪些允许递归优化 / 哪些必须跨 epoch 才生效——当前完全靠约定。

**暂缓原因**

在没有 epoch 概念的情况下谈"epoch 内不能改 X"毫无抓手。先有 epoch（第 9 项），再有权限边界。

**重新考虑触发**

第 9 项 epoch 机制落地后。

---

## 12. Observation 下游价值度量

**动机**

当前 analyzer 被隐式用"触发了多少次优化"评价。正确的度量是：它促成的 commit 是否提高任务表现、是否减少重复失败、是否对一类任务有效。

**暂缓原因**

需要先有可比较的任务运行数据（环境指纹 + audit suite），否则度量分母都不存在。

**重新考虑触发**

任务环境指纹 + 第 9 项 epoch 最小机制到位，且 observation 累积了多轮运行数据。

**当前如何不被绊倒**

- 不把 analyzer 活动量（emit 次数、trigger 次数）作为"observation 工作正常"的判定依据；
- PR 描述里提到 observation 效果时，至少引用一次具体任务的前后对比，而不是统计次数。

---

## 8. Git branch + PR 流程硬化

**动机**

用每个 job 独立 `job/<job_id>` 分支 + GitHub PR 作为 workspace 发布路径，避免多个 worker 并发直接 push `main` 时互相覆盖。

**当前事实**

- `coordinator.git_ops` 已有 branch、push、create PR、auto-merge、fetch PR、rebase helper。
- Coordinator 能从 `coordinator.capability.completed` / `data.name = "git.pr_opened"` 中提取 PR URL，并写入 `coordinator.job.completed.data.published_refs`。
- `ingress` + Orchestrator 已能接收 PR webhook 并 emit `orchestrator.pr.updated`。
- 但根目录可见的 `factorio-bundle/capabilities/git.py` 仍直接 push `main`，不能再称为“真实 bundle 已完成 branch + PR 迁移”。

**暂缓原因**

branch + PR 是跨 bundle、GitHub repo settings、CI required checks 的发布策略，不只是根仓库 helper 函数。当前先保留 helper 与 ingress 通路，不强行声明所有 bundle 已迁移。

**重新考虑触发**

任意一项：

- factorio bundle 重新纳入根仓库维护，并决定以 PR 作为默认发布方式；
- 多 worker 并发 push `main` 在真实运行里再次成为瓶颈；
- workspace 仓库已配置 GitHub Actions、required checks 和 auto-merge。

**当前如何不被绊倒**

- 真实 bundle 未迁移前，不依赖 PR webhook 完成 task 闭环。
- 迁移时必须让 git capability 显式传 `branch=job/<job_id>`，不要依赖 `git_push()` 的 `main` 默认值。
- 自动 resolver 仍按第 5 项暂缓处理，不把 repair 逻辑塞进现有 task 生命周期。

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

## ~~5. Task 级事实验证层~~（概念合并，2026-04-20）

evaluator 已作为 exit role 概念内建于 Trenni 调度层（`default_exit_role`），不需要额外实现。

---

## ~~6. Coordinator `_stage_finalize` 重复 push~~（已解决，2026-04-20）

bundle 是 coordinator 的只读加载物，不再在 finalize 阶段 push。workspace 的 clone/push 统一下放到 capability（`factorio-bundle/capabilities/git.py`）。同时把 `target_path/target_repo` 概念重命名为 `workspace_path/workspace_repo`，消除"target"带来的歧义。

---

## ~~7. Git capability 并发 push 冲突~~（Phase 1 已完成，2026-04-20）

git capability 现已切换到每个 job 使用独立 `job/<job_id>` 工作分支，并在 finalize 阶段通过 GitHub API 创建 PR；Coordinator 会把 PR URL 纳入 `published_refs`，避免多个 worker 并发直接 push `main` 时互相冲突。

Phase 1 已完成，branch+PR mode 已生效。若 Phase 3（webhook 事件回流）推进延后，短期 fallback 是在 `git.py` 增加 rebase-retry loop，降低同一基线下多 PR 自动合并/串行落地主分支时的失败率。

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

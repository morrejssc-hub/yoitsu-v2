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

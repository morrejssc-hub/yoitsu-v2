# Trenni Pod 运行时语义

**状态**: Active
**日期**: 2026-04-23
**范围**: `trenni.supervisor`、`trenni.container_api`、`coordinator.main` 的 Pod / Container 生命周期约定

## 1. 目标

本文只定义一件事：**Trenni 对外和对内都坚持使用 Pod 语义**。

不讨论“更抽象的 sandbox / workload 模型”，只约定以下对象：

- `Pod`：一个 Job 的运行边界
- `Container`：Pod 内的具体进程单元
- `Coordinator`：每个 Job Pod 的第一个容器
- `Agent`：由 Coordinator 在 Pod 内动态拉起的工作容器
- `Sidecar`：由 Coordinator 在 Pod 内动态拉起的辅助容器

目标是让当前实现和后续演进都围绕同一组稳定操作展开：

- 创建 Pod
- 在 Pod 内创建 Container
- 查询 Container 状态
- 停止 Container
- 销毁 Pod

## 2. 核心决策

### 2.1 Pod 是 Job 的唯一运行边界

每个 Job 对应一个 Pod。

Pod 负责承载：

- Pod 级身份：`pod_id`、`POD_TOKEN`
- Pod 级共享资源：bundle / target / artifacts / comms 等卷
- Pod 内共享网络命名空间
- Pod 内所有容器的统一清理边界

这意味着：

- `Coordinator`、`Agent`、所有 `Sidecar` 都属于同一个 Job Pod
- Job 结束时，直接销毁整个 Pod，而不是逐个判断容器是否保留
- “sidecar 能不能和主任务协作”这个问题，默认用“是否在同一个 Pod 内”回答

### 2.2 Container 是 Pod 内的运行单元

Container 永远从属于某个 Pod，不能脱离 Pod 单独存在。

本文约定的容器角色：

- `coordinator`：Pod 创建后由 Supervisor 立即拉起
- `agent`：Coordinator 在 PREPARE / START 阶段后按需拉起
- `sidecar-*`：Coordinator 按 capability 或 bundle 需要动态拉起

Container 级 API 只解决：

- 镜像
- 环境变量
- 挂载
- 命令
- 端口
- 状态查询

Container 不拥有独立的调度语义。调度语义属于 Job / Pod。

### 2.3 Sidecar 的语义是“Pod 内辅助容器”

只要 sidecar 能在 Job 运行时被拉起，并与 `Coordinator` / `Agent` 共享 Pod 资源，就满足需求。

本文不要求：

- sidecar 必须在 Pod 创建时一次性声明完成
- sidecar 必须和 Agent 同时启动
- sidecar 的终态必须单独决定 Job 成败

本文要求：

- sidecar 必须属于当前 Job Pod
- sidecar 必须能访问 Pod 共享卷和 Pod 网络
- sidecar 生命周期必须受 Pod 销毁约束

## 3. Pod 资源模型

### 3.1 Pod 创建时就确定的资源

Supervisor 在 `create_pod(job)` 时负责准备：

- `pod_id`
- `POD_TOKEN`
- bundle volume
- target/workspace volume
- artifacts volume
- comms volume
- Pod 共享网络

当前代码中，这些资源通过以下约定落地：

- `POD_ID`
- `POD_TOKEN`
- `POD_TRENNI_URL`
- `POD_BUNDLE_VOL`
- `POD_TARGET_VOL`
- `POD_COMMS_VOL`

Coordinator 启动时必须一次性拿到这些变量；缺失任一项都属于运行时错误，应 fail-fast。

### 3.2 Pod 内固定挂载路径

卷名是 Pod 级资源名，容器内路径是固定约定：

- bundle: `/volumes/bundle`
- target: `/volumes/target`
- artifacts: `/volumes/artifacts`
- comms: `/volumes/comms`

Coordinator 和 Agent 都只依赖固定挂载路径，不依赖底层卷名生成规则。

## 4. 生命周期

### 4.1 Job 启动

Supervisor 对一个 ready job 执行以下流程：

1. 创建 Pod
2. 创建 Pod 级共享卷
3. 签发 `POD_TOKEN`
4. 在 Pod 内启动 `Coordinator`
5. 开始观察 `Coordinator` 容器退出

此时 Job 进入“Pod 已建立、Coordinator 已接管”的状态。

### 4.2 Coordinator 阶段

Coordinator 在自己的容器内负责：

1. PREPARE：clone bundle、确保 workspace 可写、运行 capability setup
2. START：通过 Trenni Container API 在同一个 Pod 内拉起 `agent` 或其它 sidecar
3. WAIT：等待 Agent 通过 comms socket 回报结果
4. FINALIZE：做 finalize / git push / artifact 上传
5. POST-SUCCESS：运行 observation analyzers

关键点：

- `Coordinator` 是 Pod 内唯一有权动态创建其它容器的角色
- `Agent` 只是 Pod 内的工作容器，不直接管理 Pod
- sidecar 与 Agent 一样，都是由 Coordinator 通过 Container API 拉起

### 4.3 Job 结束

Job 的最终清理由 Supervisor 负责。

建议语义：

1. 以 `Coordinator` 作为 Job 主容器
2. `Coordinator` 正常完成或失败后，Supervisor 综合事件流决定 Job 终态
3. 一旦 Job 终态确定，直接销毁整个 Pod

也就是说：

- 不要求 sidecar 自己先退出完再结束 Job
- 不要求 Agent / sidecar 单独决定 Pod 生命周期
- Pod 是最终清理单位

## 5. API 语义

### 5.1 Supervisor 对外暴露的核心操作

运行时层只需要稳定支持以下操作：

```python
launch_job(job, on_exit, emit_event?) -> pod_id
start_container_in_pod(pod_id, spec) -> container_id
get_container_status(pod_id, container_id) -> {state, exit_code?}
stop_container(pod_id, container_id) -> bool
destroy_job(pod_id) -> None
```

其中：

- `launch_job` 内部负责 Pod 级共享资源、身份初始化和 Coordinator 启动
- `start_container_in_pod` 是 Coordinator 动态拉 sidecar / agent 的统一入口
- `destroy_job` 必须是最终清理动作

### 5.2 Container API 是 Pod 内部控制面

Trenni 提供的 HTTP API 语义不是“任意启动容器”，而是：

- **在当前认证 Pod 内**启动容器
- **在当前认证 Pod 内**停止容器
- **在当前认证 Pod 内**查询容器状态

认证方式：

- Pod 创建时签发 `POD_TOKEN`
- Coordinator 调用 Container API 时带 Bearer token
- Trenni 服务器把 token 反查为 `pod_id`

因此 API 不需要在 URL 或 body 里显式传入 `pod_id`。

## 6. 与当前代码的对应关系

当前代码符合这套语义。

### 6.1 Supervisor

当前职责已经接近本文定义：

- `_create_pod(pod_id)`：创建 Pod、Pod 级卷并签发 token
- `_start_coordinator(pod_id, job)`：在 Pod 内启动 Coordinator
- `launch_job(...)`：创建 Pod、启动 Coordinator、注册 watcher 并 emit `supervisor.job.launched`
- `start_container_in_pod(...)`：在 Pod 内启动 agent / sidecar
- `destroy_job(pod_id)`：停止并删除 Pod

### 6.2 Container API

当前 `trenni.container_api` 已经符合 Pod 语义：

- `/containers`：在认证 Pod 内启动容器
- `/containers/{id}`：在认证 Pod 内停止 / 查询容器
- `/pod`：返回当前 token 对应的 Pod 身份

这是正确方向，应继续保留。

### 6.3 Coordinator

当前 `CoordinatorConfig` 对 `POD_*` 环境变量和固定挂载路径有明确依赖，这也是正确的。

需要坚持的边界是：

- Coordinator 关心 `POD_*` 和固定挂载路径
- Coordinator 不关心底层 CLI 是 `podman`、`docker` 还是别的工具
- 但不论底层工具如何变化，**外部语义都保持 Pod / Container**

## 7. 非目标

本文明确不做以下事情：

- 不把 Pod 语义替换成更抽象的 `sandbox` / `workload`
- 不讨论跨 Pod 共享 sidecar
- 不讨论“一个 Job 对应多个 Pod”
- 不讨论 sidecar 脱离 Coordinator 直接由 Agent 管理
- 不讨论把 Job 清理单位从 Pod 改成 Container 集合

## 8. 后续实现建议

按本文，下一阶段实现应优先做这些事：

1. 把 `Supervisor` 的运行时操作明确整理成 Pod / Container 两组方法
2. 保持 `Coordinator -> Container API -> start_container_in_pod()` 这条链路不变
3. 把 sidecar 场景直接建模为“Coordinator 在当前 Pod 内追加容器”
4. 让 Job 结束时统一走 `destroy_pod(pod_id)`
5. 把测试断言集中到 Pod 级行为：
   - 创建 Pod 后必须有 `POD_*` env
   - Agent / sidecar 必须运行在同 Pod 内
   - 销毁 Job 必须销毁整个 Pod

## 9. 一句话结论

**Job 的运行边界就是 Pod；Coordinator、Agent、sidecar 都是这个 Pod 里的容器；创建、追加、查询、清理都围绕 Pod 展开。**

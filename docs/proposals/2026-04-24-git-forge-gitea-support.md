# 提案：Git Forge 多来源支持（GitHub + 本机 Gitea）

**状态**: 📝 Draft — **未实施**
**日期**: 2026-04-24
**来源**: 本机 Gitea 作为 GitHub 同级 git 来源的可行性评估
**依赖**:
- `docs/design/github-pr-ingress.md`
- `docs/design/event-taxonomy.md`
- `docs/design/artifact-reference-model.md`

---

## 0. 实施状态

本文是设计提案，当前没有任何代码路径已经实现 Gitea PR / webhook / CI 信号支持。

当前系统只可以在有限意义上使用 Gitea：如果 `bundle_url` / `workspace_repo` 指向一个普通 git remote，Coordinator 与 capability 的 clone / push 路径大体可以工作；但 PR 创建、webhook 接入、PR URL 归一化和 auto-merge 仍是 GitHub 专用。

本提案不改变现有 GitHub 行为，也不把 `docs/design/github-pr-ingress.md` 的当前契约改写为通用契约。只有在完成本文 Phase 2 并补齐测试后，才应把通用 Git Forge 契约晋升到 `docs/design/`。

## 1. 动机

本机部署 Gitea 的目标不是替换 GitHub，而是让 Yoitsu 可以同时接受两类 git 来源：

- GitHub：保留现有远端仓库、PR、webhook、Actions / required checks 路径。
- 本机 Gitea：作为局域网 / localhost 上的可 clone、可 push、可开 PR 的同级 git forge，用于隐私优先、本地演化、自托管 smoke 与断网场景。

这件事的关键不是 `git clone` 能否访问 Gitea，而是当前哪些控制流把 GitHub 当成唯一 forge。PR、webhook 与 CI 信号会影响 task 状态，因此必须保持事件权威和 replay 约束：同一组事件不应因为后来某个 forge 的在线状态或 API 返回变化而 replay 出不同结果。

## 2. 当前代码事实

| 层 | 当前状态 | 影响 |
|---|---|---|
| Coordinator bundle clone | `git_clone(cfg.bundle_repo, ...)`，URL 基本通用 | Gitea 作为普通 remote 可用 |
| Workspace clone / push | capability 调 `git_clone` / `git_push`，URL 基本通用 | SSH remote 优先可用；HTTPS token 需要适配 |
| PR 创建 | `create_pull_request()` 硬编码 GitHub API | Gitea PR 不可用 |
| Auto-merge | `enable_pr_auto_merge()` 硬编码 GitHub GraphQL | 不应作为 Gitea v0 目标 |
| Ingress | `/github/webhook`、`GITHUB_WEBHOOK_SECRET`、GitHub header / payload | Gitea webhook 不会进入事件流 |
| Orchestrator PR routing | GitHub PR URL 归一化后索引 job | Gitea PR URL 不能可靠匹配 |
| Event contract | `ingress.github.received` 命名带 provider | 通用化需要兼容旧事件 |
| 真实 `factorio-bundle` git capability | 当前 direct push `main` | 本机 Gitea direct push 可先跑通，不依赖 PR |

## 3. 目标

1. 同一 Trenni 实例内，GitHub job 和 Gitea job 可以并存，provider 由 `bundle_url` / `workspace_repo` 或显式配置决定。
2. clone / push 保持通用 git remote 语义，不把 Gitea 特化进 Coordinator 主流程。
3. PR 创建、webhook 映射、PR URL 归一化通过 provider adapter 处理。
4. 事件里记录足够的 provider / host / owner / repo / number / url 信息，使 replay 不依赖在线 forge 查询。
5. 保留现有 GitHub ingress 与事件兼容性；历史 `ingress.github.received` 仍可 replay。

## 4. 非目标

- 不在本提案里部署 Gitea 服务本身。
- 不自动迁移 GitHub 仓库到 Gitea。
- 不实现跨 forge mirror / sync。
- 不实现 Gitea auto-merge 或 required checks 等价层。
- 不恢复已暂缓的 PR resolver 自动派生修复 job。
- 不把所有 git remote 都要求变成 PR 流程；direct push capability 仍可作为 bundle 策略存在。

## 5. 设计草案

### 5.1 Provider 识别

新增一个轻量 `GitForgeRef` 解析结果：

```json
{
  "provider": "github",
  "base_url": "https://github.com",
  "api_base_url": "https://api.github.com",
  "owner": "morrejssc-hub",
  "repo": "factorio-bundle"
}
```

Gitea 示例：

```json
{
  "provider": "gitea",
  "base_url": "http://127.0.0.1:3000",
  "api_base_url": "http://127.0.0.1:3000/api/v1",
  "owner": "holo",
  "repo": "factorio-bundle"
}
```

provider 识别优先级：

1. trigger / job metadata 显式传入 `git_forge_provider` 与 `git_forge_base_url`。
2. 从 remote URL host 匹配配置表，例如 `github.com -> github`、`127.0.0.1:3000 -> gitea`。
3. 无法识别时仍允许 clone / push，但禁用 PR API 与 forge webhook routing。

### 5.2 Git Forge adapter

在 Coordinator 侧把 GitHub 专用 PR helper 抽成 provider adapter：

```python
class GitForgeClient(Protocol):
    def create_pull_request(
        self,
        remote_url: str,
        head: str,
        base: str,
        title: str,
        body: str,
    ) -> PullRequestRef: ...
```

`PullRequestRef` 至少包含：

```json
{
  "provider": "gitea",
  "host": "127.0.0.1:3000",
  "owner": "holo",
  "repo": "factorio-bundle",
  "number": 7,
  "url": "http://127.0.0.1:3000/holo/factorio-bundle/pulls/7",
  "head_sha": "abc123"
}
```

GitHub adapter 保留当前 REST API 行为。Gitea adapter 使用 `POST /api/v1/repos/{owner}/{repo}/pulls`，请求体沿用 `title / body / head / base`。

### 5.3 HTTPS 凭据

当前 HTTPS git credential 使用 GitHub 的 `x-access-token` 用户名。需要改为按 provider / host 配置：

| 配置 | 含义 |
|---|---|
| `GIT_TOKEN` | 兼容现有默认 token |
| `GITHUB_TOKEN` | GitHub API / HTTPS token |
| `GITEA_TOKEN` | Gitea API / HTTPS token |
| `GIT_HTTP_USERNAME_<HOST_KEY>` | 指定某 host 的 HTTPS git username |
| `GIT_HTTP_TOKEN_<HOST_KEY>` | 指定某 host 的 HTTPS git token |

v0 推荐先使用 SSH remote，避免把 HTTPS token 差异作为首个阻塞点。

### 5.4 Ingress

Ingress 保留 `/github/webhook`，新增 `/gitea/webhook` 或通用 `/webhooks/{provider}`。

Gitea webhook adapter 负责：

- 校验 `X-Gitea-Signature`。
- 读取 `X-Gitea-Event` / `X-Gitea-Delivery`。
- 将 `pull_request` closed / merged 映射为 `pr_merged` 或 `pr_abandoned`。
- 将可确认的 CI / Actions 失败映射为 `ci_failed`；若 Gitea payload 不稳定，先不生成 CI 失败信号。

### 5.5 Event contract

短期兼容：

- 继续接受 `ingress.github.received`。
- 新增 `ingress.git_pr.received` 作为 provider-neutral 事件。
- Orchestrator 同时处理两种 ingress 事件，并 emit 现有 `orchestrator.pr.updated`。

`ingress.git_pr.received.data` 示例：

```json
{
  "provider": "gitea",
  "host": "127.0.0.1:3000",
  "owner": "holo",
  "repo": "factorio-bundle",
  "number": 7,
  "pr_url": "http://127.0.0.1:3000/holo/factorio-bundle/pulls/7",
  "kind": "pr_merged",
  "head_sha": "abc123",
  "delivery_id": "delivery-1",
  "forge_event": "pull_request"
}
```

PR 索引 key 不应只依赖原始 URL 字符串。建议同时建立：

- normalized URL key
- `(provider, host, owner, repo, number)` tuple key

### 5.6 文档边界

在本提案完成前，`docs/design/github-pr-ingress.md` 继续只描述 GitHub 当前实现。实现完成后新增或替换为 `docs/design/git-forge-pr-ingress.md`，再把 GitHub 作为一个 provider 记录进去。

## 6. 实施 phases

| Phase | 状态 | 内容 | 主要文件 |
|---|---|---|---|
| 0 | 未实施 | 本机 Gitea 作为普通 git remote 跑 clone / direct push smoke；优先 SSH URL | `.env.example`、运行手册 / smoke 脚本 |
| 1 | 未实施 | provider 解析与 HTTPS 凭据配置；不碰 PR / webhook | `coordinator/src/coordinator/git_ops.py`、测试 |
| 2 | 未实施 | GitHub/Gitea PR create adapter；capability 可根据 provider 创建 PR | `coordinator/src/coordinator/git_ops.py` 或新 `git_forge.py`、capability 测试 |
| 3 | 未实施 | Gitea webhook ingress，映射到 provider-neutral PR 事件 | `ingress/src/ingress/app.py`、`contracts/src/yoitsu_contracts/events.py` |
| 4 | 未实施 | Orchestrator 处理 provider-neutral PR 事件与 tuple key 索引 | `trenni/src/trenni/orchestrator.py`、`trenni/tests/test_pr_webhooks.py` |
| 5 | 未实施 | 文档晋升：当前 GitHub 文档迁移为 Git Forge PR / ingress 契约 | `docs/design/`、`docs/README.md` |

## 7. 验收

Phase 0 验收：

- `bundle_url` 指向本机 Gitea SSH remote 时，Coordinator 能 clone bundle。
- `workspace_repo` 指向本机 Gitea SSH remote 时，真实 bundle capability 能 push。
- 同一环境仍可使用 GitHub remote。

Phase 2 验收：

- GitHub remote 仍调用 GitHub API 创建 PR。
- Gitea remote 调用 Gitea API 创建 PR。
- `coordinator.job.completed.data.published_refs` 包含 provider 对应的 PR URL。

Phase 4 验收：

- GitHub webhook 仍产生现有 task 完成行为。
- Gitea PR merged webhook 能匹配已知 job 并 emit `orchestrator.pr.updated`。
- replay 历史事件不需要访问 GitHub 或 Gitea API。

## 8. 风险

- Gitea 与 GitHub webhook payload 不完全等价，尤其 CI / Actions 失败信号不应强行套用。
- 本机 Gitea 如果使用 `localhost` URL，容器网络必须确认：当前 job pod 使用 host network 时可行；未来若改 network 模型，需要显式服务发现。
- HTTPS token 的用户名规则与 GitHub 不同，首版建议 SSH 优先。
- provider-neutral event 新增后，历史 `ingress.github.received` 必须继续 replay；不能做硬切事件名迁移。
- PR resolver 仍是暂缓项；不要把多 forge 支持顺手扩大成自动修复闭环。

## 9. 参考

- Gitea Webhooks: https://docs.gitea.com/usage/repository/webhooks
- Gitea API: https://docs.gitea.com/api/1.26/

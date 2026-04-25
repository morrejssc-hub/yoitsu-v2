# GitHub PR 与 Ingress 流程

**状态**: Active
**日期**: 2026-04-23
**范围**: branch/PR helper、GitHub webhook ingress、Orchestrator PR 信号处理

本文吸收已废弃 taskplane 中仍有效的 GitHub PR / ingress 信息。taskplane 的“完成状态”不再作为事实来源；代码和本文描述不一致时，以当前代码为准。

## 1. 当前实现

`coordinator.git_ops` 已提供 branch/PR 辅助函数：

- `git_checkout_work_branch(repo_path, job_id)` 创建并切到 `job/<job_id>`。
- `git_push(repo_path, remote_url, branch=...)` 能把 HEAD 推到指定分支。
- `create_pull_request(...)` 通过 GitHub REST API 创建 PR。
- `enable_pr_auto_merge(...)` 通过 GitHub GraphQL 开启 auto-merge。
- `git_fetch_pr(...)` / `git_rebase_onto(...)` 可作为未来 resolver 的底层工具。

Coordinator 会从 capability finalize 返回的 canonical 事件中识别 PR：

```json
{
  "type": "coordinator.capability.completed",
  "data": {
    "job_id": "job-id",
    "name": "git.pr_opened",
    "phase": "finalize",
    "pr_url": "https://github.com/org/repo/pull/123"
  }
}
```

识别到 `git.pr_opened` 后，Coordinator 会把 PR URL 写入 `coordinator.job.completed.data.published_refs`，`name` 为 `pull_request`。

`ingress` 服务当前处理 GitHub webhook：

- webhook 签名使用 `GITHUB_WEBHOOK_SECRET` 校验，Pasloe 地址来自 `PASLOE_URL`。
- ingress 使用 `GITHUB_WEBHOOK_SOURCE_ID` 注册/选择 Pasloe source，metadata 中写入
  `kind=github_webhook`、`github_secret`、`allowed_repo`、`base_branch`。
- 如果环境里没有 `PASLOE_PUSH_KEY_<SOURCE_ID>` / `PASLOE_GITHUB_PUSH_KEY`，
  ingress 会用 `PASLOE_SOURCE_REGISTRATION_KEY` 向 Pasloe `/sources` 注册并取得
  source push key。
- 有效 GitHub payload 会原样转发到 Pasloe `/webhooks/github/{source_id}`，并附带
  `Authorization: Bearer <source_push_key>`；Pasloe 负责把
  `pull_request.closed && merged=true && base.ref=<base_branch>` 直写为
  `evolution.candidate.produced`。
- ingress 不再写 `ingress.github.received`。历史事件仍可 replay，但新 GitHub merge
  信号以 canonical `evolution.*` 事件为准。

历史 `ingress.github.received` 事件 replay 时，Orchestrator 会维护 PR URL 到 job 的索引。
如果 PR URL 能匹配已知 job：

- emit `orchestrator.pr.updated`；
- `kind=pr_merged` 且 task 尚未结束时，会把对应 task 标记为 completed；
- `ci_failed` / `pr_abandoned` 目前只记录信号，不自动派生修复 job。

## 2. 当前未实现

根目录可见的 `factorio-bundle/capabilities/git.py` 尚未迁到 branch + PR 流程；它仍在允许的 role finalize 时直接 push `main`。因此不能再沿用 taskplane TP-001 中“git capability 已切换到每 job 独立 branch + PR”的结论。

PR resolver 也没有实现。`ci_failed` / `pr_conflict` 自动派生修复 job 是暂缓项，当前状态机不允许在已完成 task 内继续注入 resolver job。

Ingress 当前不会可靠地产生 `pr_conflict`。GitHub webhook 里的 `mergeable` 语义不稳定，真实冲突判断需要补充 `GET /pulls/{number}` 或使用其他稳定事件源。

GitHub Actions workflow、repository settings、required checks 属于具体 workspace / bundle repo 的运维配置，不由根仓库当前代码自动创建。

## 3. 启用 branch + PR 的约束

如果迁移真实 bundle git capability，应满足以下流程：

1. setup 阶段 clone workspace 后切到 `job/<job_id>`。
2. finalize 阶段只在允许 publish 的 role 中提交和 push。
3. push 必须显式传入 `branch=branch_name`，不要依赖 `git_push()` 的 `main` 默认值。
4. 创建 PR 后 emit `coordinator.capability.completed`，并使用 `data.name = "git.pr_opened"`。
5. 如需 auto-merge，GitHub 仓库必须启用 auto-merge，并配置 required checks。

需要的环境变量：

- `GITHUB_TOKEN` 或 `GIT_TOKEN`: GitHub API / HTTPS git 凭据。
- `GITHUB_WEBHOOK_SECRET`: ingress webhook HMAC secret。
- `PASLOE_URL`: ingress 转发目标。
- `PASLOE_SOURCE_REGISTRATION_KEY`: ingress 首次注册/轮转 GitHub webhook source 时使用。
- `GITHUB_WEBHOOK_SOURCE_ID`: Pasloe source id，默认 `github-main`。
- `GITHUB_WEBHOOK_ALLOWED_REPO`: 允许写入 candidate 的仓库，例如 `morrejssc-hub/factorio-bundle`。
- `GITHUB_WEBHOOK_BASE_BRANCH`: 允许写入 candidate 的 base branch，默认 `main`。

## 4. Taskplane 迁移结论

- TP-003 的 webhook ingress 基本有效，已由当前 `ingress` 服务承载。
- TP-001 只保留 helper 与事件形状；“真实 bundle 已完成 branch + PR”结论废弃。
- TP-002 的 CI workflow/settings 是 workspace 仓库配置，不进入当前设计契约。
- TP-004 resolver 未实现，保留为根目录 `TODO.md` 暂缓项。
- TP-005 cleanup 任务本身随 taskplane 一起删除。

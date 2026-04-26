# Factorio Bundle 总结

**状态**: Active
**日期**: 2026-04-25
**范围**: `factorio-bundle/` 的当前职责、结构、发布路径、audit 边界和待讨论问题

本文是给讨论使用的当前状态总结。实现事实以 `factorio-bundle/` 当前代码为准；`docs/reports/` 是历史报告，不作为契约。

## 1. 一句话定位

`factorio-bundle` 是 Yoitsu-v2 当前用于验证自演化闭环的版本化任务宇宙：它定义 Factorio 自动化任务如何启动、如何让 agent 操作游戏、如何把 bundle 自身的改动发布出去，以及如何用固定 save + acceptance 脚本做最小评测。

它不是一个通用 benchmark 框架，也不是 Yoitsu 核心代码的一部分。它是一个独立 bundle repo，放在根仓库下只是为了本机开发和 smoke 方便。

## 2. 和 Yoitsu 核心的边界

Yoitsu 核心负责：

- 接收 trigger / webhook，写入 Pasloe 事件流。
- 由 Trenni 把 task 调度成 job，并为每个 job 启动 Pod。
- Pod 内 coordinator 按 bundle 定义加载 role、capability、prompt、tool。
- runner 执行 agent loop。
- capability 返回 canonical events，coordinator 负责 emit。

`factorio-bundle` 负责：

- 定义 Factorio 任务角色：`worker`、`optimizer`、`implementer`、`auditor`。
- 定义角色可用工具、prompt 和 context。
- 定义需要的 capability：`factorio_server` 和 `git`。
- 定义 Factorio 环境基线、observation 阈值、audit suite。
- 承载会被 agent 修改的脚本、prompt、role 和工具代码。

关键边界是：Yoitsu 核心把 bundle 当作只读加载物；workspace 的 clone、修改、发布由 bundle capability 处理。事件流仍是因果真相，Git / S3 / GitHub 只承载外部字节和引用。

## 3. 当前目录结构

当前主要内容：

| 路径 | 作用 |
|---|---|
| `bundle.yaml` | bundle 元数据、role 列表、role capability 映射、调度并发、任务环境基线、observation 配置 |
| `roles/` | role 到 `JobSpec` 的声明，决定 prompt、tool、context |
| `prompts/` | worker / optimizer / implementer 的系统提示 |
| `capabilities/factorio_server.py` | 启动 Factorio sidecar、准备 save、等待 RCON、finalize 时保存或审计 |
| `capabilities/git.py` | clone workspace，切 job 分支，发布 PR，并尝试 auto-merge |
| `tools/` | RCON 工具与协议实现，供 worker 直接操作 Factorio |
| `scripts/` | Factorio Lua 查询脚本，供 RCON 调用 |
| `observations/` | analyzer，用于从运行事件中提取问题信号 |
| `contexts/` | 给 optimizer 注入最近 observation 上下文 |
| `audit/` | audit case manifest 和 acceptance.lua |
| `.github/workflows/policy.yml` | GitHub PR policy，阻止普通 PR 修改受保护路径 |

## 4. Role 模型

`bundle.yaml` 当前声明四个 role：

- `worker`: 默认 entry 和 exit role，带 `factorio_server` capability。它通过 RCON / Lua 操作游戏，完成具体 Factorio 目标。
- `optimizer`: 读取近期 observation，提出 bundle 改进方向。它不直接拿 Factorio server。
- `implementer`: 带 `git` capability，负责修改并发布 bundle 代码。
- `auditor`: 带 `factorio_server` capability，用固定 audit case 验证 baseline / candidate。

目前 role capability 是显式映射：

- `worker`、`auditor` 可以启动 Factorio sidecar。
- `implementer` 可以发布 bundle 改动。
- `optimizer` 主要负责分析和派生后续 job。

这个映射避免所有 role 都默认拿到全部能力，也让“谁能改 bundle / 谁能接触游戏状态”更容易讨论。

## 5. Factorio 运行方式

`factorio_server` capability 在 setup 阶段通过 Trenni container primitive 在 job Pod 内启动 `docker.io/factoriotools/factorio:stable` sidecar。

启动时会：

- 写入 RCON 密码和 server settings。
- 从 `task_env_ref.save_ref` 准备初始 save，当前支持 `s3://` 和 `file://`。
- 设置固定的 Pod 内端口：Factorio `34198`，RCON `27016`。
- 等容器 running，再等待 RCON ready。
- 通过 RCON 执行 `/silent-command game.tick_paused = false`，读取两次
  `game.tick` 确认世界在推进。
- emit `factorio.container_started` 和 `factorio.ready` 事件；`factorio.ready`
  的 details 应包含已验证推进后的 `game_tick`。

finalize 时：

- `worker` 会保存最终游戏状态，写入 `factorio.final_save_ref`。
- `auditor` 会执行 audit case，写入 `factorio.audit_result`。
- 最后停止 Factorio sidecar。

这里的关键点是“固定 Pod 内端口”。并发任务应依赖每个 job 独立 Pod/network，而不是 host network 上抢同一个端口。

另一个运行面注意点是 Pasloe 历史事件：普通长期服务的旧 observation /
analyzer 事件会影响后续 bundle observation threshold，可能在 smoke 任务后自动
触发 optimizer/implementer。需要验证干净启动时，先用
`./scripts/deploy-quadlet.sh --clear-pasloe` 清空普通 Pasloe，或使用
`scripts/smoke-factorio.sh` 的隔离 Pasloe 模式。

## 6. 任务环境基线

`bundle.yaml` 当前包含 `task_environment`，用于给 Factorio 任务提供默认环境指纹：

- `factorio_version`: `1.1.110`
- `scenario`: `freeplay`
- `save.uri`: `s3://yoitsu/saves/audit/bootstrap-base-v1.zip`
- `save.digest`: 固定 sha256
- `save.size`: 固定字节数

trigger payload 里的 task env 可以覆盖 bundle 默认值。讨论 audit / replay / baseline 时，必须把 save、Factorio 版本、scenario、预算等视为输入契约，而不是运行时背景噪声。

## 7. 发布路径

当前 `factorio-bundle/capabilities/git.py` 的代码路径是：

1. setup 阶段 clone `workspace_repo`。
2. 切到 `job/<job_id>` 分支。
3. finalize 阶段只允许 `implementer` 发布。
4. 如果 workspace HEAD 与 `bundle_sha` 一样，认为没有改动并跳过。
5. push `job/<job_id>` 分支。
6. 调 GitHub API 创建指向 `main` 的 PR。
7. 调 GitHub GraphQL 开启 squash auto-merge。
8. emit `git.pr_opened` / `git.auto_merge_enabled` 等 capability events。

这意味着当前代码事实已经不是“直接 push main”。但仓库里仍有部分历史设计文字写着“根目录可见的真实 bundle 仍 direct push main”，这些文字需要后续清理或重新对齐。

发布路径依赖的外部条件包括：

- `GITHUB_TOKEN` 或 `GIT_TOKEN` 可用于 git / GitHub API。
- GitHub 仓库启用 auto-merge。
- required checks 配置正确。
- webhook ingress 能把 merged PR 信号写回事件流。

## 8. 受保护路径和 audit 边界

当前 `factorio-bundle/.github/workflows/policy.yml` 定义 `protected-paths` check：

- 普通 PR 如果修改 `audit/` 或 `.github/`，check 失败。
- push 到 `main` 只报告 policy marker。

这个边界支持当前 v0 选择：audit suite 暂时留在同一个 `factorio-bundle` repo 内，但普通 implementer 不能通过自动 PR 改 audit 规则或 CI policy。

这不是最终治理模型。它只是 MVP 阶段的最小隔离：普通 bundle 改动和 audit 治理路径先分开。

## 9. Audit suite 当前形态

`audit/suite.yaml` 当前有两个 case：

- `bootstrap-smoke`: 从固定 bootstrap save 开始，至少放置一个 wooden chest，预算 600 秒。
- `bootstrap-base`: 从固定 bootstrap save 开始，生产 automation science，要求 `red_science_pack_min: 500`，预算 1800 秒。

每个 case 都携带：

- `task_env_ref`
- 初始 save 引用和 digest
- Factorio 版本
- scenario
- acceptance.lua 路径
- pass criteria

这套 audit 不是“完整证明 bundle 变好了”，而是最小可复现比较入口。后续 promotion / reject 机制还需要更明确的 epoch、baseline、candidate、audit ref 和结果记录。

## 10. Observation 和自演化闭环

`bundle.yaml` 当前配置：

- analyzers: `tool_repetition`、`goal_outcome`
- `accumulate: 5`
- `cooldown_minutes: 10`
- `max_concurrent_jobs: 4`

基本闭环是：

1. worker / auditor 运行产生事件。
2. observation analyzer 汇总重复失败、目标结果等信号。
3. 达到阈值后触发 optimizer。
4. optimizer 基于近期 observation 派生 implementer。
5. implementer 修改 bundle 并通过 PR 发布 candidate。
6. audit / 人工检查决定是否接受该 candidate。

当前应避免把“触发了 optimizer”当作改进有效的证明。真正的判断需要同一任务环境下的 baseline vs candidate audit 结果。

## 11. 已知问题和讨论点

当前最值得讨论的问题：

- **文档漂移**：`TODO.md` 和 `docs/design/github-pr-ingress.md` 中关于真实 bundle 仍 direct push main 的描述已经与当前 `factorio-bundle/capabilities/git.py` 不一致。
- **audit 隔离**：audit 暂放同 repo + protected paths 是 MVP 选择；以后是否拆出独立 audit repo，要看自动 PR 保护和人工治理是否够用。
- **epoch / promotion 契约**：当前还缺少正式的 baseline/candidate/audit ref/promotion rule 事件模型。
- **任务环境指纹**：已有 `task_environment` 和 `task_env_ref`，但后续需要确保所有 audit 和 replay 比较都固定在同一个环境输入上。
- **Factorio 进度推进**：最近 audit 暴露过游戏可能停在 tick 0、worker 缺少稳定 `advance_ticks` / `wait_until` primitive 的问题。
- **并发运行**：bundle 配置 `max_concurrent_jobs: 4`，运行时必须使用每 job 独立 pod/network，避免 host network 端口冲突。
- **PR resolver**：CI failed / merge conflict 后的自动修复仍是暂缓项，不应塞回已完成 task 生命周期。

## 12. 可以带去讨论的结论

- `factorio-bundle` 是当前 Yoitsu 自演化的实验载体：足够真实，可以产生代码改动和运行状态；也足够小，便于约束和审计。
- bundle repo 本身就是演化对象，Yoitsu 核心只负责调度、事件和 runtime contract。
- Factorio save / task env / audit acceptance 必须被当成版本化输入，否则“更好”不可比较。
- 普通改动走 implementer PR + auto-merge；audit / policy 路径必须保持人工治理。
- 下一步重点不是继续扩大功能，而是补齐比较闭环：固定 baseline/candidate/audit ref，跑可复现 audit，记录 promote / reject。

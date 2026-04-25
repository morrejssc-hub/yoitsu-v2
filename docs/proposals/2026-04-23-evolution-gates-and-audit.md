# 提案：演化评估闸门（Audit Suite + Epoch）

**状态**: ✅ v0 已完成 — **手工 audit 三段链路已跑通，并已产出第一次 `baseline_sha != candidate_sha` 的真实对比报告；`bootstrap-base` 生产目标仍未通过；§4 及之后为目标设计草案，暂不实施**
**日期**: 2026-04-23
**来源**: `docs/gptpro/03-§1`（演化评测边界文档）
**依赖**:
- `docs/proposals/2026-04-23-task-environment-fingerprint.md`（task_env_ref，已归档）
- `docs/design/artifact-reference-model.md`
- `TODO.md §9 §10`（演化评测边界 / 演化周期事件契约——本提案必须尊重那里的"先手工、后契约"约束）

---

## 0. 本提案的两层结构

Reviewer 指出 v1 的 contracts/state/runtime 改动与 `TODO.md §9` 的收敛原则冲突——那里明确"先用手工脚本 + smoke test，不进 Trenni 调度层；跑过一轮手工 baseline vs candidate 之后再定事件契约"。

因此本文档分两层：

- **§1 — §2：动机与核心观点**（共用）
- **§3-v0：v0 手工落地**（本次实施的全部内容）
- **§4 — §9：目标设计草案**（仅作为方向，**不在当前这一轮实施**，须待 v0 跑过一轮 baseline/candidate 对比并产出报告后才评估是否晋升为正式设计）

进入下一轮实施的前提：v0 产出一份 `docs/reports/audit-YYYY-MM-DD.md`，里面至少有一次 baseline bundle sha 和 candidate bundle sha 在同一 audit case 上的对比结果，以及由此暴露出的"下一步真正需要的机制是什么"。

**2026-04-24 更新**：该前提已在 smoke 级别满足。`bootstrap-base` 真实运行证明当前 bundle 尚不能完成 500 红瓶目标；随后新增较低门槛的 `bootstrap-smoke`，验证固定 save → worker 改图 → fresh final save → auditor 读取 save → report 的 v0 闭环已经可用。过程记录见 `docs/reports/evolution-audit-v0-process-2026-04-24.md`。

**2026-04-24 连续运行更新**：`long-20260424-182103` 产出了第一次 `baseline_sha != candidate_sha` 的真实 audit 对比。baseline 为 `90be69a9522600d1b609d0f1c6b455906ac06e96`，candidate 为 `48f228f443461e69be9ab87caf2d478a3605234b`；两者在 `bootstrap-base` 上均未通过，`red_science_pack=0`、`must_complete=false`。报告见 `docs/reports/continuous-long-run-2026-04-24.md` 与 `docs/reports/audit-long-20260424-182103.md`。该结果完成 v0 手工 audit 的证据要求，但不触发 candidate promotion。

---

## 1. 动机

当前自演化链路是：

```
coordinator.analyzer.result → _check_observation_threshold → _spawn_review_task
                                                                  │
                                                        orchestrator.task.created(optimizer)
                                                                  │
                                                          implementer task
                                                                  │
                                                  新 bundle sha + step-3 eval role 判"做到承诺了吗"
```

**问题**：没有任何机制在这条链之外判断"这次演化是否真的让系统变好了"。step-3 eval 是 candidate 自己的 role，判的是"执行对了吗"；它既回答不了"优化目标是否值得追求"，也回答不了"新 bundle 是否至少没把事情搞砸"。

缺这层判定的后果：

- **方向漂移**：每一代 evaluator 也在演化，参照系跟着漂（Goodhart）。
- **灾难污染**：能力退化的 candidate 一旦进入链路，后续所有 candidate 在它之上叠加。
- **优化风暴**：没有外部参照系时，递归自优化没有收敛信号。

## 2. 核心观点

"这次演化是否合适"逻辑上有两个正交职责，误判方向相反：

| 层 | 名字 | 频率 | 成本 | 判定方向 | 误判非对称 |
|---|---|---|---|---|---|
| L1 | Safety gate | per-candidate | 秒–分钟 | "没明显崩" | 宁错拒，不漏放灾难 |
| L2 | **Audit suite（本提案主题）** | per-epoch | 小时级 | "相对 baseline 是否真的更好" | 宁漏放平庸，不错晋升污染 baseline |

L1 本提案不做（见 §9）。L2 本轮只做 v0 手工版（§3）。

### 2.1 Audit suite 设计原则

- **粗糙**：单一或 2–3 个正交维度，阈值式 pass/fail，不做综合评分，不用 LLM judge。
- **强可验证**：旁路测量，从不可被 bundle 触碰的物理层读事实（Factorio 场景即 server state / save 内容）。
- **长周期**：audit 反馈延迟到 epoch 边界，自演化链路在 epoch 之间看不到 audit 梯度，无法学 game。

### 2.2 Scope 约束

> audit scope bounds evolution scope：audit 能粗糙量的那部分，才允许自演化触碰。

不为了扩大演化覆盖引入"聪明"的 audit。抗劫持性远比判断精度重要。

---

## 3-v0. 本轮实施：手工 audit 段

目标：**跑通一次 baseline vs candidate 手工对比**，产出报告。不实现 epoch / promotion gate / `evolution.*` 事件 / Pasloe schema。为保证固定 bundle ref 与固定 save 可复跑，v0 允许最小前置 plumbing：`bundle_ref` 透传、`CapabilityContext.task_env_ref`、S3 final save 引用。

### 3-v0.1 交付物

| # | 交付 | 位置 |
|---|---|---|
| A | `audit/suite.yaml` — 定义 1 个 case（`bootstrap-base`）的 goal / task_env_ref / acceptance / pass_criteria | `factorio-bundle/audit/suite.yaml` |
| B | `audit/bootstrap-base/acceptance.lua` — 从 save / server state 直接读指标的脚本 | `factorio-bundle/audit/bootstrap-base/acceptance.lua` |
| C | `scripts/run-audit.sh` — 手工入口：编排 baseline run → candidate run → audit task 三段式流程，输出结构化 JSON 结果（详见 §3-v0.3） | `scripts/run-audit.sh` |
| D | 报告模板 `docs/reports/audit-TEMPLATE.md`（必含 §3-v0.4 的固定字段） | `docs/reports/audit-TEMPLATE.md` |
| E | 至少一次真实记录 `docs/reports/audit-YYYY-MM-DD.md`——记录 baseline sha、candidate sha、audit_tree_sha、pass/fail、观察到的问题 | `docs/reports/` |
| F | 扩展现有 `factorio_server` capability 的 `finalize`：停容器前保存最终 save、计算 digest、上传 S3、emit `final_save_ref`（uri / digest / size）。**不新增独立 capability。** | `factorio-bundle/capabilities/factorio_server.py` |

### 3-v0.2 bootstrap-base case（示例）

```yaml
# factorio-bundle/audit/suite.yaml
version: 0
cases:
  - id: bootstrap-base
    goal: "从固定 save 启动并完成基础资源采集"
    task_env_ref:
      save_ref:
        uri: "s3://yoitsu/saves/audit/bootstrap-base-v1.zip"
        digest: "sha256:..."
        size: 0
      factorio_version: "1.1.110"
      scenario: freeplay
      map_seed: "12345"
      budget:
        wall_seconds: 1800
    acceptance:
      path: audit/bootstrap-base/acceptance.lua
    pass_criteria:
      red_science_pack_min: 500
      must_complete: true
```

### 3-v0.3 `run-audit.sh` 做什么（三段式）

**CLI**：

```
run-audit.sh \
    --baseline-ref <repo>@<sha> \
    --candidate-ref <repo>@<sha> \
    --audit-ref <repo>@<sha> \
    --case bootstrap-base
```

**为什么是 `<repo>@<sha>` 而不是裸 `<sha>`**：复跑一个**任意历史 sha**（例如去年的 baseline）必须同时固定 repo 与 commit。v0 入口把二者拆成 `bundle_url + bundle_ref` 传入 Coordinator，避免 `<repo>@<sha>` 字符串在后续链路中继续流转。

**三段式语义（run / run / audit 分离）**：

```
阶段 1 — baseline run task：
  1. 按 <baseline-repo>@<sha> 拆出 bundle_url + bundle_ref，Coordinator clone 后 checkout bundle_ref
  2. 用 suite.yaml 里 case 的 task_env_ref.save_ref 作为起点，提交一次普通 task
  3. 该 task 的 factorio_server capability 在 finalize 前保存 save 到 S3，
     emit final_save_ref {uri, digest, size}
  4. 从 coordinator.job.completed.data.bundle_sha 校验运行 sha == 预期 sha；不匹配则 infra_invalid
  5. 记录 baseline_task_id、baseline_final_save_ref

阶段 2 — candidate run task：
  同阶段 1，但用 <candidate-repo>@<sha>。记录 candidate_task_id、candidate_final_save_ref

阶段 3 — audit task：
  1. 提交一个独立的普通 task，bundle 固定为 `--audit-ref` 指定的 audit suite commit
  2. 该 task 的 task_env_ref.save_ref 依次指向阶段 1、2 产出的两个 final_save_ref
  3. 执行 audit/<case>/acceptance.lua，按 pass_criteria 判 baseline / candidate 各自 pass
  4. 写 JSON 到 docs/reports/audit-<date>/<case>.json，包含两组 task_id / bundle_sha /
     final_save_ref / audit_task_id / audit_tree_sha / suite_version / per-label pass
```

**Fail-closed 语义（MVP threat model）**：

MVP 不把"candidate 恶意伪造 save"当作威胁。真实威胁只是"candidate 改坏了 factorio_server 导致没有可用 save / save 损坏"。以下情况**不计入 audit fail**，直接标 `infra_invalid` 或 `catastrophic_fail`，不进入 baseline/candidate 比较：

- run task 未 emit `final_save_ref`
- `final_save_ref.digest` 与 S3 对象实际内容不匹配
- audit task 阶段加载 save 失败（文件损坏、版本不兼容、scenario 启动失败）
- run task 的 `coordinator.job.completed.data.bundle_sha` 与预期不匹配

换句话说：**audit fail 必须来自 acceptance.lua 的 pass_criteria 判定**；其他任何异常都归为 infra/灾难类，不是 candidate 的"败绩"。

**其他关键属性**：

- **复用现有任务链路**：三段都是普通 task，不走 epoch 开关、不需要 Pasloe schema / 查询能力改动、不需要新事件类型。
- **v0 判定数据源限制**：audit task 的判定仅基于 `final_save_ref` 的 save 内容（以及 acceptance.lua 同步产出的 metrics）。`run-audit.sh` 会用现有 Pasloe 事件查询编排任务、提取 `final_save_ref`，但 pass/fail 判定不读取 Pasloe 事件流事实。
- **Artifact 存储**：使用 S3（`s3://yoitsu/saves/audit/...`）。本地 file:// 会需要 Trenni / Coordinator 额外的卷挂载与跨 pod 传输逻辑，违反 §3-v0.5 "不动 Trenni"。S3 仅是 capability 的上传目的地，Trenni 不感知。
- **MVP 安全范围**：只保护 `audit/**`（§3-v0.6）。`capabilities/factorio_server.py` 仍是 bundle 可演化部分，**不进** CODEOWNERS 保护列表；candidate 改坏它由 fail-closed 兜底，不由事前拦截兜底。

### 3-v0.4 报告模板

报告**必须包含**以下固定字段（不是可选）：

```markdown
# Audit Report YYYY-MM-DD

## Runs
| label     | bundle_sha | run_task_id | final_save_ref                         | audit_task_id | audit_tree_sha | suite_version | case_id        | result_json                                 | pass |
|-----------|------------|-------------|----------------------------------------|---------------|----------------|---------------|----------------|---------------------------------------------|------|
| baseline  | abc123     | T-9001      | s3://yoitsu/saves/audit/T-9001.zip     | T-9003        | 7f8e...        | 0             | bootstrap-base | audit-2026-04-23/bootstrap-base.json        | ✅   |
| candidate | def456     | T-9002      | s3://yoitsu/saves/audit/T-9002.zip     | T-9003        | 7f8e...        | 0             | bootstrap-base | audit-2026-04-23/bootstrap-base.json        | ❌   |

## Metrics detail
| bundle_sha | red_science_pack | must_complete |
|---|---|---|
| abc123 | 612 | true |
| def456 | 380 | true |

## Observations
- ...

## Next
- 本轮暴露的机制需求：...
```

**字段语义**：

| 字段 | 来源 | 为什么必须 |
|---|---|---|
| `bundle_sha`（按 label 分 baseline / candidate） | baseline: 手工指定；candidate: **PR 合并后的 main head sha**（见 §3-v0.7），不是 job completed 时 workspace 的 sha | auto-merge 之后真正生效的 candidate 是 main head |
| `run_task_id` | 阶段 1 / 阶段 2 run task 的 task_id | 事件流可溯源、可重放 |
| `final_save_ref` | `factorio_server` capability 写入 artifacts manifest 并由 Coordinator 上传 S3 后 emit 的 `{uri,digest,size}` | 证明 audit task 消费的 save 与 run task 产出一致（digest 核对） |
| `audit_task_id` | 阶段 3 audit task 的 task_id | 判定过程本身可溯源；与 run task 区分 |
| `audit_tree_sha` | `git rev-parse <audit_ref>:audit` | bundle 业务代码改了不影响 audit sha；audit 改了能和旧结果区分 |
| `suite_version` | `audit/suite.yaml` 里的 `version` 字段 | 显式协议版本，便于后续升级 |
| `case_id` | 对应 suite.yaml 里 case 的 id | 结果与定义可追溯 |
| `result_json` | `run-audit.sh` 输出路径 | 详细数据可复核 |
| `pass` | pass_criteria 判定结果 | 最终结论 |

### 3-v0.5 v0 的明确边界

- **不做** `evolution.*` 事件、不做 `evolution_id` 字段
- **不做** Trenni 侧的 "epoch open" 开关
- **不做** Pasloe schema / index / 新查询能力
- **不把** `bundle_ref` / `task_env_ref` 扩展解释为 epoch contract；它们只是 v0 可复跑所需的运行输入
- **不把 audit 当 promotion gate**：v0 里 audit 结果只进报告，**不触发任何 rollback / promote 自动化**；任何"根据结果晋升或拒绝"都是人读报告之后的手工动作

> v0 的 audit 放在 `factorio-bundle/audit/` 内是**可接受的**，前提是 §3-v0.6 的保护机制和 §3-v0.7 的 PR + auto-merge 流程同时落地——implementer 不能直接 push main、修改 `audit/**` 必须人工 approve。这两条让 "inline 锁 sha" 从纸面保障变成真实保障，因此不急于拆独立 `factorio-audit` repo。

### 3-v0.6 `audit/**` 作为受保护路径

GitHub 侧配置（由 repo owner 手工配置，**本提案不自动化**）：

- **Branch protection / rulesets** on `main`：
  - required status checks 通过
  - `audit/**` 的修改需要 code owner review（通过 `CODEOWNERS` 指定人工 owner）
- **CODEOWNERS**：
  ```
  /audit/  @<human-owner>
  ```
- 普通演化 PR（不碰 `audit/**`）：required CI 通过 → auto-merge 满足 → 合并
- 触碰 `audit/**` 的 PR：code owner review 强制；没 approval 时 auto-merge 因不满足 merge requirements 不会合并

这样 implementer 物理上可以提出修改 `audit/**` 的 PR，但**合不进 main**。Audit 是否被污染以 main 的 `audit_tree_sha` 为准。

### 3-v0.7 Bundle 发布路径（PR + auto-merge）

取代 implementer 直接 push main 的现状：

```
implementer 完成后:
  1. git capability push 到 job/<job_id> branch
  2. git capability 创建 PR: job/<job_id> -> main
  3. GitHub auto-merge 启用于该 PR
  4. 若 PR 不碰 audit/** 且 required CI 通过 → 自动合并到 main
  5. 若 PR 碰 audit/**      → 等人工 approve，否则永不合并
```

**Candidate 的晋升语义（reviewer 修正）**：

- ❌ 不把 implementer job completed 当作"candidate 已晋升"
- ✅ candidate 真正生效的时刻是 **PR merged 后 main 的 head sha**
- `run-audit.sh` 的 `--bundle-ref <repo>@<sha>` 里的 sha 应当是这个 merged main sha，不是 job workspace 状态

**当前代码需要改什么**（仅作指向，不在本 v0 实施范围，除非它阻塞 v0 报告产出）：

- `factorio-bundle/capabilities/git.py:20` 的 push 行为改为 push branch + create PR + enable auto-merge
- GitHub repo 侧配置 branch protection / CODEOWNERS

GitHub 文档参考：
- auto-merge: https://docs.github.com/github/collaborating-with-issues-and-pull-requests/automatically-merging-a-pull-request
- CODEOWNERS: https://docs.github.com/articles/about-codeowners

### 3-v0.8 验收

- 交付物 A–D、F 全部入库（F = `factorio_server` capability 的 finalize 扩展，含 S3 上传 + `final_save_ref`）
- 交付物 E：至少一次真实运行记录，包含**完整三段链路**（baseline run task → candidate run task → audit task），两个 label 的结果对比，§3-v0.4 所有必填列齐全
- 报告中 `run_task_id`（baseline / candidate）与 `audit_task_id` 分别记录
- 报告 `audit_tree_sha` 和 `bundle_sha` 分别记录，证明"audit 演化"与"bundle 演化"被区分
- 至少覆盖一次 fail-closed 路径的人工验证：故意让 run task 不产出 `final_save_ref`（或 digest 错）时，`run-audit.sh` 标 `infra_invalid` 而非 audit fail
- 报告末尾 "Next" 段落基于这次运行**明确提出下一步需要的机制**（事件驱动判定？Trenni 开关？独立 repo？capability 保护？），作为后续是否晋升 §4+ 设计的依据

> §3-v0.6（CODEOWNERS/branch protection）和 §3-v0.7（PR+auto-merge）**不是 v0 验收的硬依赖**——v0 主目的是"跑通对比 + 产出报告"。但如果 v0 报告结论将 audit 升级为 gate，这两条就变成后续 hard prerequisite。

### 3-v0.9 2026-04-24 实际状态

v0 当前按两层结论记录：

- **tooling / plumbing**：已完成。`bundle_ref`、`task_env_ref`、S3 `final_save_ref`、auditor role、`run-audit.sh`、动态 metrics 报告、可重建部署路径都已跑通。
- **真实运行记录**：已完成。`bootstrap-smoke` 报告为 `docs/reports/audit-2026-04-24-smoke.md`，baseline 与 candidate 均通过，`wooden_chest_count=1`、`must_complete=true`。
- **生产型 audit 目标**：未完成。`bootstrap-base` 报告为 `docs/reports/audit-2026-04-24.md`，baseline 与 candidate 均完成基础设施链路，但语义指标 `red_science_pack=0`、`must_complete=false`。
- **第一次差异化 audit**：已完成。`docs/reports/audit-long-20260424-182103.md` 记录了 `baseline_sha != candidate_sha` 的真实对比；baseline 和 candidate 均完成 run/audit plumbing，但 `bootstrap-base` 指标同为 fail，因此 candidate 未晋升。
- **本轮暴露的实现缺口**：`case_id` 曾在 Trenni `task_env_ref` 合成时被白名单丢弃，导致 auditor 回退到默认 `bootstrap-base`；`factorio_server` 曾接受旧 save mtime，导致 final save ref 指向未更新的 bootstrap save。二者均已修复并由 smoke audit 验证。
- **连续运行暴露的新缺口**：audit task 会被普通 observation threshold 计入并触发新的 optimizer/implementer 链路；后续需要隔离 audit run 与普通演化触发。

因此，本提案的 v0 状态不再是"真实 audit 报告未完成"，而是"手工三段式 audit 已完成，并已产生一次 baseline/candidate 差异化对比；下一步应在不新增 epoch/gate 机制的前提下逐步抬高 case 难度并隔离 audit 触发"。§4+ 仍保持草案状态。

---

## 4. 目标设计草案：Epoch 作为"快门"（**暂不实施**）

> 下列 §4–§7 在 v0 跑过一轮之前**不作为实施契约**，仅作为讨论素材保留。v0 运行后可能需要大幅修改。

v1 语义：epoch 不是"让 bundle 在窗口期内继续演化、末端与起点比"的窗口，而是**一次停下来测一下**的快门：

```
正常演化链路运行中 …
     │
     ▼
┌────────────────────────────────────────┐
│  evolution.epoch.started(epoch_id, bundle_sha)
│  ↓ 冻结自演化链（见 §4.1）
│  触发 audit tasks（带 evolution_id）
│  ↓ 人工按 promotion rule 决定
│  evolution.epoch.promoted   OR   evolution.epoch.rollback
└────────────────────────────────────────┘
     │
     ▼
恢复正常演化链路
```

### 4.1 真正的冻结点（**修正 reviewer 指出的错误**）

optimizer 的实际入口**不是** `trigger.* optimizer/implementer`，而是：

- `orchestrator.py:498` — `coordinator.analyzer.result` 事件触发 `_check_observation_threshold`
- `orchestrator.py:940` — 阈值满足时 `_spawn_review_task` 直接 emit `orchestrator.task.created`

因此 "epoch 期间冻结自演化" 的正确拦截点是 `_check_observation_threshold` / `_spawn_review_task`，而不是 trigger 分发层。具体选项：

- 选项 A：`_check_observation_threshold` 在 `evolution_epoch_open` 非空时直接 return，observation 计数保留，epoch 结束后下一次 analyzer.result 再尝试
- 选项 B：`_spawn_review_task` 入口检查 epoch 状态，挂起到内部队列，epoch 结束后冲刷

两个选项都需要 orchestrator 能感知 epoch 状态。v0 不实现，等 v0 报告之后再选。

### 4.2 Git tag 作为不可变锚点（草案）

每次 epoch 在 bundle repo 上打一组 tag：

- `evolution/<epoch_id>/under_test`
- `evolution/<epoch_id>/promoted`（若判定通过）
- `evolution/<epoch_id>/rollback`（若判定退化）

---

## 5. 事件契约草案（**暂不落地**）

> v0 不引入任何新事件。以下仅作方向记录。

| 事件 | 字段（草案） | 说明 |
|---|---|---|
| `evolution.epoch.started` | `epoch_id`, `bundle_sha`, `audit_suite_ref`, `started_by` | 打开 epoch |
| `evolution.epoch.promoted` | `epoch_id`, `bundle_sha`, `audit_task_ids`, `decided_by` | 判定通过 |
| `evolution.epoch.rollback` | `epoch_id`, `bundle_sha`, `reason`, `failing_cases`, `decided_by` | 判定退化 |

**查询能力的预警（reviewer 指出）**：如果 audit task 要按 `evolution_id` 查询，`pasloe/src/pasloe/api.py:75` 当前只支持 `type / type_prefix / job_id`，`detail_tasks` 也没有 `evolution_id` 索引。走这条路要么加索引、要么加新 detail 表（`audit.*` / `epoch.*`）、要么只能全量拉回来按 type 过滤。这是 v1 契约化之前要先决定的事情，不能默认成立。

---

## 6. Audit 结果如何结构化（**v0 之后再定**）

reviewer 指出 v0 的 pass/fail 只靠人工看日志没法追溯。v0 的临时解是 §3-v0.3 产出 JSON 文件 + §3-v0.4 报告。之后的选项：

- **选项 A**：加一个 `audit.result` 事件类型，data 里带 case_id / bundle_sha / metrics / pass
- **选项 B**：定义 `audit_result_ref`（blob_ref 指向 JSON 结果文件），附在 `evolution.epoch.*` 事件里
- **选项 C**：新增 `detail_audits` domain 表

三选一要看 v0 跑出来之后"追溯的真实需求长什么样"。本提案不预判。

---

## 7. Open questions（**保持开放**）

### Q1. Audit suite 存放位置

v0 在 `factorio-bundle/audit/`，配合 §3-v0.6 + §3-v0.7（CODEOWNERS + PR + auto-merge）作为结构保障。**这是 reviewer 第二轮明确接受的方案**：

- PR 流程取代 implementer 直接 push → candidate 走 main 而非 workspace
- `audit/**` 被 CODEOWNERS 保护 → implementer 物理可提修改但合不进 main
- 报告用 `audit_tree_sha`（`git rev-parse <commit>:audit`）独立追踪 → 区分 bundle 业务变更和 audit 变更

独立 `factorio-audit` repo 不再是硬要求。只有在实际发现"同 repo 保护不够"时才考虑迁移。

### Q2. Evaluator 冻结

v0 无此问题（不跑自演化）。v1 再看。

### Q3. Epoch 触发自动化

v0 全手工。长期 open。

### Q4. 多分支 epoch

v2 及以后。v1 即使做了也是线性链。

---

## 8. v0 之后的决策点

v0 报告产出后，回来看这份文档，对每个"暂不实施"段做一次决策：

- §4.1 冻结点：需要吗？选 A 还是 B？
- §5 事件契约：现在加还是再等？
- §6 结果结构化：选 A/B/C？
- §7 Q1：是否到了迁移独立 repo 的时机？

**决策依据来自 v0 报告里真实跑出来的痛点**，不来自前瞻性论证。

---

## 9. 不做 / 暂缓

- **Safety gate（L1）**：未来工作。需要先想清楚由谁执行、怎么定义最小 smoke、失败 bundle 如何流转。本提案不涉及。
- **Trenni 侧任何 runtime 改动**：v0 不做
- **contracts / state.py / checkpoint 序列化改动**：v0 不做
- **Pasloe schema / 索引**：v0 不做
- **Bundle.yaml schema 改动**：v0 不做（audit suite 是 bundle 内的资源，不是 schema 字段）
- **把 step-3 eval role 与 audit 合并**：职责正交，永远不做
- **事件流驱动的判定**（audit task 调用 Pasloe `/events?task_id=...` 读 run task 过程事件来算指标）：v0 不做；v0 判定仅基于 `final_save_ref` 的 save 内容 + acceptance.lua 同步产出的 metrics
- **Pasloe `/events` 按 task_id 过滤 / `evolution_id` 索引**：v0 不需要（三段式判定不依赖事件反查）
- **独立 `factorio-audit` repo**：不做；用 §3-v0.6 + §3-v0.7 的 PR + CODEOWNERS 方案替代

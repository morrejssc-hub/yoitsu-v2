# 提案：慢 Audit 环境下的 LCK 演化搜索

**状态**: 📝 Draft — v0 只作为候选组织与报告结构，不新增事件、不改 Trenni、不改变现有 audit gate 设计
**日期**: 2026-04-24
**背景来源**: arXiv 2604.19341 `Evaluation-driven Scaling for Scientific Discovery` / SimpleTES 思路
**依赖**:
- `docs/proposals/2026-04-23-evolution-gates-and-audit.md`
- `docs/proposals/2026-04-23-task-environment-fingerprint.md`
- `docs/design/flat-task-model.md`
- `docs/design/github-pr-ingress.md`
- `docs/design/event-taxonomy.md`

---

## 0. 摘要

SimpleTES 把 evaluation-driven loop 拆成三个主要预算维度：

- **C**: global width，多条独立 trajectory；
- **L**: refinement depth，每条 trajectory 的纵向迭代步数；
- **K**: local sample size，每一步生成多个局部候选再做选择。

这套结构对 Yoitsu 有启发，但不能机械照搬为“每一步都跑完整 audit 并选最优”。Factorio 类任务存在两个约束：

1. **Audit 很慢**：当前 audit suite 是 per-epoch、小时级、抗 Goodhart 的外部参照系，不应进入每一步局部选择。
2. **目标模糊**：单步优化经常没有清晰可排序的分数；许多改动的价值是打开后续能力空间，而不是立刻提高某个指标。

因此，本提案把 LCK 改写为：

> **多路探索 + 低成本筛坏 + 长周期验真。**

其中：

- **K** 不表示“每步完整评估后选最优”，而表示“每步产生多个候选，经过 cheap triage 后保留仍值得继续的路线”。
- **L** 不表示“每一步都被 audit 证明更好”，而表示“候选路线在进入 audit 前允许成熟的步数”。
- **C** 不只是并行数量，而是不同策略家族，避免长期陷在同一错误抽象层。
- **Audit** 只在 epoch / promotion 边界运行，负责“是否真的相对 baseline 更好”，不作为日常搜索梯度。

---

## 1. 动机

现有自演化链路大致是：

```text
coordinator.analyzer.result
  → observation threshold
  → optimizer
  → implementer
  → new bundle sha
```

这个链路能产生改动，但有两个风险：

### 1.1 单轨 hill climbing

若每次只沿一个 optimizer → implementer 方向继续，系统等价于：

```text
C = 1
K = 1
L = unbounded
```

这会让早期错误判断被后续 refinement 放大。一旦第一轮方向选错，后续所有优化都可能在错误空间内精修。

### 1.2 慢 audit 与局部选择混淆

已有 audit 提案刻意把 audit 放在长周期边界：baseline run → candidate run → audit task。它的职责是 promotion 判断，不是给 optimizer 提供 dense reward。

如果把完整 audit 接到每个 candidate step，会引入三个问题：

- 成本不可接受；
- 局部指标噪声大，容易误判；
- audit 反馈过密，反而更容易被演化链路 Goodhart。

因此需要一层介于 implementer 和 audit 之间的候选组织机制：它能增加探索宽度，但不把慢 audit 降级成每步选择器。

---

## 2. 核心观点

### 2.1 Selection 不等于 Promotion

本提案强制区分：

| 概念 | 发生频率 | 含义 | 是否说明“更好” |
|---|---:|---|---|
| `triage_passed` | per-candidate | 没有明显坏，值得保留 | 否 |
| `lineage_selected` | per-step | 被选为某条 trajectory 下一步输入 | 否 |
| `audit_eligible` | per-trajectory / per-epoch | 足够成熟，值得送入慢 audit | 否 |
| `audited` | per-audit | 已被 audit suite 检查 | 取决于结果 |
| `promoted` | per-epoch | 通过 audit，并经规则或人工确认进入 main/baseline | 是 |

局部选择只表示“继续投入预算”，不表示“已经证明比 baseline 好”。

### 2.2 Local selection 应是 triage classifier，不是 ranker

Factorio 中很多候选没有可比较的即时分数。例如：

- 改进 RCON retry；
- 新增 Lua helper；
- 改进 planner prompt；
- 修复 final save 保存路径；
- 改进 observation 上下文。

这些改动之间不一定能在单步 smoke 中排序。局部选择器不应强行输出线性 score，而应回答：

```text
这个候选是否明显坏？
是否破坏受保护路径？
是否能加载并完成最小 smoke？
是否保持 non-inferiority？
是否代表一个值得继续探索的方向？
```

### 2.3 C 在模糊任务中比 K 更重要

K 解决同一路线下的实现扰动；C 解决路线本身的多样性。

在 Factorio 这类系统中，最大风险往往不是“同一 patch 的实现 A/B 选错”，而是整个系统一直在错误层面优化。例如一直调 prompt，但真正瓶颈是 `task_env_ref`、`final_save_ref`、RCON 稳定性、Lua 工具能力或 PR 发布边界。

因此初期建议把预算优先给 C：

```text
C = 3 或 4
K = 2
L = 2 或 3
audit_slots = 1 或 2
```

---

## 3. LCK 在 Yoitsu 中的改写

| 符号 | SimpleTES 直觉 | Yoitsu / Factorio 改写 |
|---|---|---|
| C | 并行独立 trajectory | 不同策略家族 / 不同演化方向 |
| L | 每条 trajectory 的 refinement depth | 进入 audit 前允许候选成熟的步数 |
| K | 每一步采样多个局部候选并选择 | 每一步产生多个候选，做 cheap triage，不跑完整 audit |

### 3.1 推荐流程

```text
固定 task_env_ref
  ↓
开启 C 条 trajectory
  ↓
每条 trajectory 内：
  step = 1..L
    生成 K 个 candidate patches / branches
    ↓
    跑 static / smoke / proxy triage
    ↓
    reject 明显坏的候选
    ↓
    从剩余候选中按 non-inferiority + diversity + risk 选择下一步输入
  ↓
epoch 边界：
  每条 trajectory 至多提交少量 mature candidate
  ↓
从 mature candidates 中选 audit_slots 个 challenger
  ↓
运行慢 audit suite
  ↓
通过 audit + 人工/策略确认后，promotion
```

### 3.2 不是 Beam Search

本提案不要求保留完整搜索树，也不要求每层 beam 扩展。v0 只保留：

- 每条 trajectory 的 committed lineage；
- 被 reject / archive 的候选摘要；
- 每个候选的 evidence；
- 最终 audit eligible candidate。

这避免把候选组织机制变成指数级搜索系统。

---

## 4. Evaluator 分层

本提案把 evaluator 拆成三层。

### 4.1 L0: Static gate

**频率**: 每个 candidate
**成本**: 秒级
**目的**: 明显坏的候选直接拒绝

示例检查：

```text
- bundle.yaml 可解析
- roles 可 import
- prompts/tools/contexts/capabilities 可加载
- Python type / lint / unit smoke 通过
- 未修改 audit/** 受保护路径
- 未修改禁止区域
- diff size 未超出阈值
- 没有 secret 泄露形态
```

L0 结果只允许：

```text
pass | reject | infra_invalid
```

### 4.2 L1: Cheap smoke / proxy

**频率**: triage 后的 candidate
**成本**: 分钟级
**目的**: 判断是否值得继续 refinement，不判断是否全局更优

示例检查：

```text
- 能否启动 Factorio sidecar
- 能否完成一次基础 RCON
- 能否产出 final_save_ref
- tiny save 上是否能完成最小目标
- tool runtime_error / timeout 是否没有明显上升
- 新增工具是否能被 role 正确调用
```

L1 结果建议使用分类，不使用单一总分：

```text
smoke_passed
smoke_failed
catastrophic_fail
non_inferior
promising_proxy
unclear_but_valid
```

### 4.3 L2: Audit suite

**频率**: epoch / promotion 边界
**成本**: 小时级
**目的**: 判断相对 baseline 是否真的值得 promotion

L2 仍沿用现有 audit 提案：

```text
baseline run task
candidate run task
audit task
```

关键约束保持不变：

- audit 不读 agent 自述；
- pass/fail 来自 `final_save_ref` 的 save 内容与 acceptance 脚本；
- infra 异常不混入 audit fail；
- v0 先产出报告，不自动 promotion / rollback。

---

## 5. Candidate 生命周期

### 5.1 状态机

```text
sampled
  → static_rejected
  → static_passed
      → smoke_rejected
      → triage_passed
          → lineage_selected
          → archived
              → audit_eligible
                  → audited
                      → promoted
                      → audit_rejected
```

### 5.2 状态语义

| 状态 | 语义 |
|---|---|
| `sampled` | K 生成的候选，尚无证据 |
| `static_rejected` | L0 失败 |
| `static_passed` | L0 通过，可进入 L1 |
| `smoke_rejected` | L1 发现明显坏 |
| `triage_passed` | 没有明显坏，但不声明更优 |
| `lineage_selected` | 作为该 trajectory 下一步输入 |
| `archived` | 暂不继续，但保留历史 |
| `audit_eligible` | 值得进入 epoch 候选池 |
| `audited` | 已跑 L2 audit |
| `promoted` | audit 通过，并经规则/人工确认 |
| `audit_rejected` | audit 未通过或未达 promotion 标准 |

### 5.3 决策原因枚举

```text
clear_regression
protected_path_touched
infra_invalid
catastrophic_fail
not_worse_low_risk
diversity
new_capability
stability_improvement
proxy_improvement
human_selected
audit_passed
audit_failed
```

---

## 6. v0 数据结构：只进报告，不进事件契约

v0 不新增 `evolution.*` 事件，不新增 Pasloe detail 表，不改 checkpoint，不改 Orchestrator。

候选轨迹先通过 JSON 报告保存，例如：

```json
{
  "proposal_version": 0,
  "strategy": {
    "C": 3,
    "L": 2,
    "K": 2,
    "audit_slots": 1,
    "audit_policy": "epoch_only"
  },
  "task_env_ref_hash": "sha256:...",
  "baseline": {
    "bundle_url": "https://github.com/org/factorio-bundle.git",
    "bundle_sha": "abc123"
  },
  "trajectories": [
    {
      "trajectory_id": "traj-rcon-stability",
      "strategy_family": "capability_stability",
      "nodes": [
        {
          "candidate_id": "cand-001",
          "step": 1,
          "parent_candidate_id": null,
          "branch": "job/<job_id>",
          "bundle_ref": "repo@sha-or-branch",
          "status": "lineage_selected",
          "decision_reason": "not_worse_low_risk",
          "evidence": [
            {
              "level": "static",
              "outcome": "pass",
              "metrics": {}
            },
            {
              "level": "smoke",
              "outcome": "non_inferior",
              "metrics": {
                "final_save_ref_emitted": true,
                "rcon_basic_ok": true
              }
            }
          ]
        }
      ]
    }
  ],
  "audit_candidates": [
    {
      "candidate_id": "cand-001",
      "reason": "mature_low_risk_challenger"
    }
  ]
}
```

该 JSON 可以作为 `docs/reports/lck-search-YYYY-MM-DD/<case>.json`，并被 audit report 引用。

---

## 7. Branch / PR 边界

K 会产生多个候选。如果候选直接 push main，会污染 baseline，也会让 audit 失去意义。因此：

```text
candidate = branch / PR
main = 只接收 promoted candidate
```

v0 可先手工执行，但目标语义应是：

1. 每个 candidate 在 `job/<job_id>` 或 `candidate/<candidate_id>` 分支上产生；
2. L0/L1 只读分支，不合并；
3. `audit_eligible` candidate 可以打开 PR，但不表示 promotion；
4. 只有 audit 通过并经规则/人工确认后才进入 main；
5. 修改 `audit/**` 的候选必须走人工 CODEOWNERS review，不允许自动合并。

如果当前 bundle git capability 仍直接 push main，则 LCK 只能作为离线实验，不应作为正式演化链路。

---

## 8. Selection 策略

### 8.1 Hard reject

以下情况直接拒绝：

```text
- static gate 失败
- 触碰受保护 audit 路径且无人工批准
- smoke 中无法启动基础环境
- 无法产出 final_save_ref
- 明显破坏已有 role/tool 加载
- diff 超出候选预算
```

### 8.2 Non-inferiority band

局部选择不要求 candidate 明显优于 parent，只要求“不明显差”。

示例：

```text
candidate 可继续，当满足：
  smoke_passed == true
  fatal_errors == 0
  final_save_ref_emitted == true
  wall_time <= parent_wall_time * 1.25
  tool_runtime_error_rate <= parent_rate + epsilon
```

这避免在噪声很大的代理指标上做伪精确排序。

### 8.3 Diversity preference

当多个候选都 non-inferior 时，优先保留能增加策略多样性的候选：

```text
priority = hard_safety
         > artifact_validity
         > protected_path_clean
         > low_blast_radius
         > strategy_diversity
         > new_capability_surface
         > proxy_improvement
```

### 8.4 Human override

v0 允许人工选择 `lineage_selected` 或 `audit_eligible`，但报告必须记录：

```text
selected_by: human
reason: ...
evidence_available_at_decision: ...
```

---

## 9. 与现有 Yoitsu 设计的关系

### 9.1 与 `task_env_ref`

LCK 的所有 baseline / candidate 比较必须在同一个 `task_env_ref` 下进行。否则候选差异可能来自 save、mods、Factorio 版本、scenario、map seed、acceptance 或 budget 变化。

因此 candidate report 必须记录：

```text
task_env_ref_hash
save_ref.digest
factorio_version
acceptance_ref / audit_tree_sha
budget
```

### 9.2 与 flat task model

v0 不要求新增 Task 类型。候选生成、smoke、audit 都可以通过现有普通 task / job 表达；`spawn_job` 已足够表达同一 Task 下的 sibling jobs。

不过，v0 不要求 Orchestrator 理解 trajectory。trajectory 只是报告层概念。

### 9.3 与 event taxonomy

v0 不新增事件。后续如果需要契约化，可考虑：

```text
evolution.candidate.sampled
evolution.candidate.triaged
evolution.candidate.selected
evolution.candidate.audited
```

但这些事件必须等至少一次手工 LCK + audit 报告跑完后再定。

### 9.4 与 PR ingress

PR webhook 可以作为未来的候选状态输入，例如：

```text
PR merged      → candidate promoted candidate ref 可确认
CI failed      → candidate smoke/proxy rejected
PR abandoned   → candidate archived
```

但 resolver 自动修复不在本提案范围。

---

## 10. 实施计划

### Phase 0 — 报告约定，不动 runtime

交付：

```text
- docs/reports/lck-search-TEMPLATE.md
- docs/reports/lck-search-YYYY-MM-DD/<case>.json 示例
- 在 audit report 中增加 lck_search_ref 字段
```

验收：

```text
- 能手工记录 C/L/K 参数
- 能记录每个 candidate 的 static/smoke/audit evidence
- 能区分 triage_passed / promoted
- audit report 能引用 lck-search JSON
```

### Phase 1 — 手工 triage 脚本

新增脚本草案：

```bash
scripts/run-candidate-triage.sh \
  --candidate-ref <repo>@<sha-or-branch> \
  --task-env-ref <json> \
  --case bootstrap-base \
  --out docs/reports/lck-search-YYYY-MM-DD/cand-001.json
```

脚本只做 L0/L1，不跑完整 audit。

### Phase 2 — LCK orchestration helper

新增手工入口：

```bash
scripts/run-lck-search.sh \
  --baseline-ref <repo>@<sha> \
  --strategy-file evolution/strategies/bootstrap.yaml \
  --C 3 --L 2 --K 2 \
  --audit-slots 1
```

它可以生成候选任务、收集 triage 结果、输出候选报告，但仍不自动 promotion。

### Phase 3 — 是否契约化

只有当 Phase 0-2 跑出真实痛点后，才评估是否引入：

```text
- evolution.* 事件
- candidate detail 表
- Orchestrator 感知 trajectory
- epoch freeze 与 audit queue
```

---

## 11. 验收标准

本提案 v0 通过的标准：

1. 至少一次运行记录包含：`C/L/K/audit_slots/task_env_ref_hash/baseline_ref/candidate_refs`。
2. 至少两个不同 strategy_family 的 trajectory 被记录。
3. 至少一个 candidate 被 `static_rejected` 或 `smoke_rejected`。
4. 至少一个 candidate 被标为 `triage_passed` 但未 `promoted`，证明 selection 与 promotion 被区分。
5. 至少一个 mature candidate 进入现有 audit 三段式流程。
6. audit report 明确引用 LCK search report，并记录最终是否 promotion。
7. 没有新增 Pasloe schema、没有新增 `evolution.*` 事件、没有改 Trenni 状态机。

---

## 12. 非目标

本提案明确不做：

- 不把完整 audit 放进每一步 K selection；
- 不用 LLM judge 作为 promotion gate；
- 不引入单一综合 score；
- 不自动更新 baseline；
- 不自动 rollback；
- 不新增 event contract；
- 不新增 Pasloe index / detail 表；
- 不实现 PR resolver；
- 不允许未经 audit 的 candidate 直接污染 main。

---

## 13. Open Questions

### Q1. `strategy_family` 应该由谁定义？

选项：

- 手工在 strategy file 中定义；
- optimizer 输出时自报；
- triage 脚本根据 diff 分类。

v0 建议手工定义，避免分类器本身成为新的复杂度来源。

### Q2. L1 smoke 的边界在哪里？

需要通过实际运行决定哪些 proxy 足够便宜且有价值。初始建议只保留最稳定的几项：

```text
bundle load
role load
Factorio setup
basic RCON
final_save_ref emitted
```

### Q3. `archive` 的候选是否可复活？

v0 可以人工复活，但必须保留原始 evidence 与复活原因。

### Q4. Audit slots 如何分配？

初始建议：

```text
每个 epoch 最多 audit 1-2 个 challenger。
优先选择：
  1. 低风险且成熟的 candidate；
  2. 覆盖当前 baseline 最大瓶颈的 candidate；
  3. 代表新能力面而非同质小修的 candidate。
```

---

## 14. 一句话结论

在 Yoitsu / Factorio 中，LCK 不应解释为“每一步完整评估并选最优”，而应解释为：

> **用 C 保持路线多样性，用 K 增加局部候选，用 L 允许候选成熟；用 cheap triage 筛掉明显坏的，用慢 audit 只在 epoch 边界验证真正值得晋升的 candidate。**

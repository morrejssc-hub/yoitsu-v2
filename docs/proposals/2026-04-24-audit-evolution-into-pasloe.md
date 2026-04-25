# 提案：把 audit 演化事实从 JSONL projection 迁入 Pasloe

**状态**: ✅ 已完成（2026-04-25）
**日期**: 2026-04-24
**关联**:
- `docs/proposals/2026-04-23-evolution-gates-and-audit.md`（v0 已完成；§4+ 继续暂缓）
- `docs/2026-04-24-next-steps-continuous-run.md`（连续运行已完成）
- `docs/reports/continuous-long-run-2026-04-24.md`（首次差异化 audit 记录）
- `docs/reports/evolution-log.jsonl`（当前临时 projection）
- `docs/reports/last-audited-baseline.json`（当前临时 baseline 指针）

---

## 0.1 2026-04-25 完成记录

本提案的主线已落地：

- `evolution.baseline.accepted` / `evolution.candidate.produced` /
  `evolution.audit.compared` / `evolution.candidate.rejected` 已进入
  `yoitsu_contracts.events`，并带 emitter-side payload 校验。
- Trenni 已实现 `EvolutionProjection` 与 `GET /evolution/state`，`run_audit.py`
  可从该只读端点解析 baseline / candidate。
- audit run 通过 `task_env.audit_run=true` 隔离，live 与 replay 两条
  `coordinator.analyzer.result` 计数路径都不会把 audit observation 计入普通演化阈值。
- `run_audit.py` 会在有效 SHA 可用时写 `evolution.audit.compared`；infra-invalid 且
  SHA 不完整时跳过 malformed evolution fact。
- Pasloe 已改为 source push-key 认证：Trenni 启动时注册并轮转内部
  `trenni` / `coordinator` / `runner` sources，再把 key 注入运行环境。
- GitHub merge webhook 已有 Pasloe 直写入口 `/webhooks/github/{source_id}`，
  校验 source push key 与 GitHub signature 后直接写
  `evolution.candidate.produced`，不再经由 `ingress.github.received`。

实现时做了两处收口：

- `evolution.candidate.produced.parent_sha` 改为可选。GitHub webhook 不再用
  PR `base.sha` 伪造 lineage；当前只写可靠的 `child_sha`（优先
  `merge_commit_sha`）。
- 投影字段从 `active_candidate_sha` 改名为 `latest_candidate_sha`，活跃待审计
  候选以 `recommended_audit_candidate_sha` 为准。

已验证：

- `UV_CACHE_DIR=/tmp/uv-cache uv run pytest -q`：399 passed。
- `SMOKE_PASLOE_MODE=postgres CLEANUP=1 CLEANUP_PODS=1 UV_CACHE_DIR=/tmp/uv-cache ./scripts/smoke-factorio.sh --pasloe-mode postgres`：通过，任务 `factorio-smoke-1777113990` completed。

## 0. 这份提案的边界

这份提案**不**展开 §4 的 epoch / 快门、§5 的事件契约扩展、§6 的结果结构化、§7 Q1 的独立 repo 决策——上一轮 v0 报告的"Next"段落明确说**回到主循环跑一段时间**，所以那些都继续暂缓。

这份提案只做一件事：

> 把当前 `evolution-log.jsonl` 和 `last-audited-baseline.json` 这两份临时 operator projection 承担的"事实"——baseline 接受、candidate 产生、audit 比较、audit 拒绝、audit 期间未审计 head 前进——迁入 Pasloe 事件管理；同时解决连续运行报告里点出的"audit task 被普通 observation threshold 计入"这个语义污染。

迁移之后，文件报告退化为**可读产物**，不再是状态源。Trenni 从 Pasloe 事件投影出"当前 accepted baseline / active candidate / pending audit boundary / 未审计 head"。

**为什么现在做**：上一轮连续运行已经暴露两个事实——(a) 临时 projection 的字段语义已经不够（短 SHA、`audit_touched` 含义模糊、缺少 audit→evolution 因果边），(b) audit run 被记成 observation 又触发新一轮 implementer，bundle head 在没人审计的情况下继续往前漂。两个问题都不会自己消失，下一轮连续跑会原样复现。

---

## 1. 当前 projection 暴露的具体问题

来自上一轮评估，按"一旦下一轮跑就会复现"的优先级排：

1. **audit 不隔离 observation threshold（高）**
   `orchestrator.py:498` 的 `_check_observation_threshold` 对所有 `coordinator.analyzer.result` 一视同仁。Auditor / audit-baseline / audit-candidate 三类 job 的 analyzer 结果都会被计入观察阈值，触发新的 optimizer→implementer 链路。
   实际后果见 `evolution-log.jsonl:6`：bundle 在 audit 进行中从 `48f228f` 漂到 `1f0a572`，没有任何人审计这个 head。

2. **状态源分裂（高）**
   "当前 baseline 是哪一个 SHA"、"当前 active candidate 是哪一个 SHA"、"audit 报告对应的 candidate 是不是当前 head" 这几个事实，目前同时分散在：
   - `last-audited-baseline.json`（人工维护的 JSON）
   - `evolution-log.jsonl`（追加，不消费）
   - `audit-long-*.md`（自由文本）
   - `factorio-bundle` 的 git 历史（push 顺序）
   下一轮跑只要任意一项忘记更新，几条事实就开始彼此矛盾。

3. **未审计 head 没有显式概念（中）**
   `evolution-log.jsonl:6` 用 `unreviewed_head_advanced` 临时表达"audit 之后又前进过、还没被任何 audit 覆盖的 head"。这是一个**需要被状态投影承认**的概念，不是 log 的修饰词。否则下一次手工 audit 仍然可能比错 SHA。

4. **字段语义已经歪（低，但会越来越歪）**
   - 第 6 行 `child_sha: "1f0a572"` 是 7 位短 SHA，前 5 行都是 40 位。
   - `audit_touched` 字段在所有 6 行里都是 `false`，但它原意指"是否触动受保护的 `audit/**` 路径"，而不是"是不是 audit 事件"——非常容易反向理解。
   - `push_event_id` 全 null，目前没起作用，但保留在 schema 里会暗示后续读者它有意义。

---

## 2. 范围

**做**：

- 在 Pasloe 中新增 4 个事件类型（事实层），每个都只携带其他事件已经携带过的引用类型（`bundle_sha`、`task_id`、`audit_task_id`），不引入新的 blob/ref schema。
- 在 Trenni 中加一个最小投影，从这 4 个事件重建 `(accepted_baseline_sha, active_candidate_sha, last_audit, unreviewed_head_sha)` 四元组。`unreviewed_head_sha` **是派生量**（candidate.produced 集合减去 audit.compared 覆盖的 SHA 集合），不对应任何事件。供 `run-audit.sh` 通过 Trenni 只读 HTTP 端点读取，**不**作为调度决策输入。
- 在 orchestrator **和** state replay 两条路径上加 audit 隔离：来自 audit 三段式（baseline run / candidate run / auditor）的 analyzer.result **不**计入 `bundle_observations`，而不是 hard skip——它们仍然走正常 emit / replay 路径，只是被计数器排除。
- 把 `run-audit.sh` / `run_audit.py` 在产出报告之外，**额外** emit `evolution.audit.compared`；baseline-promotion / candidate-rejection 由手工脚本 emit。`audit-long-*.md` / `bootstrap-base.json` 等 audit 产物**继续生成**，作为人类可读 / 复核产物，不是状态源。
- 把 `candidate.produced` 的 emit 锚点放在 **GitHub PR merged webhook 进入 Trenni 之后**，而不是 git capability finalize、也不是 implementer job completed。Finalize 只继续 emit `git.pr_opened` / `git.auto_merge_enabled`；真正的 main head advance 必须等 GitHub 的 merge 事件回流。
- 仅以 `evolution-log.jsonl` 和 `last-audited-baseline.json` **作为状态源**的角色被替代——这两个文件由投影定期回写，作为人读导出保留；audit 报告和结果 JSON **不**在替代范围内。

**不做**：

- §4 的 epoch / 快门 / 冻结点：继续暂缓。这份提案产生的事件**不构成** epoch 契约，只是事实记录。
- §5 中 `evolution.epoch.*` 那一组事件：本提案的事件名故意避开 `epoch` 词根。
- §6 的 `audit.result` 事件 / `audit_result_ref` blob / `detail_audits` 域表：v0 报告还是 JSON 文件，本提案只在事件里带 `audit_report_path`，不结构化结果。
- 任何自动 promotion / 自动 rollback：promotion 仍然是手工 emit `baseline.accepted`。
- Pasloe 索引扩展（`evolution_id` 之类）：这 4 个事件用现有 `type / type_prefix / job_id` 已能查询。
- 独立 `factorio-audit` repo：继续不做。
- bundle.yaml / capability schema：不动。

---

## 3. 事件契约（最小集）

4 个事件，全部走 Pasloe 现有事件流，命名按 `<source>.<type>.<verb>`。`source` 一律为 `evolution`，与 `coordinator.*` / `orchestrator.*` 区分。

| 事件 | data 字段 | 触发方 | 含义 |
|---|---|---|---|
| `evolution.baseline.accepted` | `bundle_sha`, `prior_baseline_sha?`, `audit_report_path?`, `decided_by` | 手工脚本 | 人工接受某个 SHA 为新的 accepted baseline |
| `evolution.candidate.produced` | `parent_sha`, `child_sha`, `producer_role`, `producer_job_id`, `pr_url?`, `merge_method?` | GitHub PR merged webhook 进入 Trenni 后 emit（见 §3.1） | bundle main head 真的前进过一步 |
| `evolution.audit.compared` | `baseline_sha`, `candidate_sha`, `audit_tree_sha`, `case_id`, `audit_task_id`, `audit_report_path`, `outcome ∈ {pass, fail, infra_invalid}` | `run-audit.sh` 完成时 | 一次 baseline vs candidate 的对比已完成（结果在报告里） |
| `evolution.candidate.rejected` | `candidate_sha`, `reason`, `decided_by`, `audit_task_id?` | 手工脚本 | candidate 被人工拒绝；不晋升 |

字段约定：

- 所有 `*_sha` 一律 40 位完整 SHA，禁止短 SHA。
- `audit_report_path` 是 repo 内相对路径（如 `docs/reports/audit-long-20260424-182103.md`），不是 blob_ref。这是有意的退让：v0 报告还是文件，本提案不引入 blob 上传。
- `candidate.produced` 的 `parent_sha` 必须是 merge **前**的 main head，`child_sha` 是 merge **后**的 main head；都从 GitHub merge 事件 payload 读取，不来自本地推断、也不来自 git capability 的 push 结果（push 的目标是 job branch，不是 main）。
- 没有 `evolution.head.unreviewed` 事件。这是上一稿的边界泄漏——投影不能 emit 事实事件。"未审计 head" 是纯派生量，定义见 §4。如果将来需要"远端 main 被人手动改了"这一事实进入事件流，事件源必须是 git capability / webhook / 手工脚本，绝不是投影。

去掉了原 jsonl 里的 `audit_touched`、`push_event_id`、`mode` 三个字段：前两个没起作用，第三个由 source/type 已经表达。

### 3.1 GitHub merge webhook → `candidate.produced` 的最小实现

当前 `ingress/` 已经接 GitHub webhook 进 Pasloe（`ingress.github.received`），但下游没有把 `pull_request.closed` + `merged=true` 翻译成演化层事实。本提案要补的最小桥接：

- ingress 继续无差别接 webhook 进 Pasloe（已有，不动）。
- Trenni 订阅 `ingress.github.received`，过滤 `event=pull_request` 且 `action=closed` 且 `payload.pull_request.merged=true` 且 `base.ref=main` 且 `repo` 属于 bundle workspace。
- 命中后从 payload 读取 `parent_sha = base.sha`、`child_sha = merge_commit_sha`、`pr_url`、`merge_method`，并从 PR head branch 名（约定 `job/<job_id>`）回查 `producer_job_id` / `producer_role`，然后 emit `evolution.candidate.produced`。
- 若 `producer_job_id` 解析不到（比如人工合的非 job 分支 PR），仍 emit 事件但 `producer_role` 留空、`producer_job_id=null`，便于 §4 的 `unreviewed_head_sha` 派生能正常工作——这是"远端被人手动合了"这条路径的合法表达。

这一段是本提案需要的最小新代码量。Gitea 多源（见 obs 793 的 git forge proposal）将来用同一座桥接，只是 ingress 入口换。

---

## 4. Trenni 投影

新增一个只读投影 `EvolutionProjection`，订阅上述 4 个事件，状态：

```python
class EvolutionState:
    accepted_baseline_sha: str | None        # 最近一次 baseline.accepted.bundle_sha
    active_candidate_sha: str | None         # 最近一次 candidate.produced.child_sha；被 candidate.rejected 命中后清空
    last_audit: AuditRecord | None           # 最近一次 audit.compared
    unreviewed_head_sha: str | None          # 派生：candidate.produced.child_sha 集合 \ 已覆盖集合，取最新一个
    recommended_audit_candidate_sha: str | None  # 推荐给 run-audit 的未覆盖 candidate
```

`unreviewed_head_sha` 派生规则：所有 `candidate.produced.child_sha` 减去已覆盖集合，剩余集合按时间取最新。已覆盖集合包括：

- 出现在某个 `audit.compared.candidate_sha` 里的 SHA；
- 被 `baseline.accepted.bundle_sha` 接受的 SHA；
- 被 `candidate.rejected.candidate_sha` 拒绝的 SHA。

`recommended_audit_candidate_sha` 是给 `run-audit.sh` 的无歧义读侧字段，等于最新的未覆盖 candidate。脚本不需要在 `active_candidate_sha` 和 `unreviewed_head_sha` 之间自行猜测。

`active_candidate_sha` 表示最近一次尚未被 `candidate.rejected` 清空的 produced candidate，主要供人观察当前演化头；它可能已经被 audit 比较过但尚未人工接受/拒绝，因此不直接作为 audit 脚本的默认 candidate。

投影只用作**读侧**：

- `run-audit.sh` 启动时通过 Trenni 的只读 HTTP 端点（**新增** `GET /evolution/state`）查询 `accepted_baseline_sha` 作为 baseline，`recommended_audit_candidate_sha` 作为 candidate；不再读 JSON 文件，也不直接访问 Trenni 内存。
- 一个简单的导出器周期性把投影写回 `evolution-log.jsonl` 和 `last-audited-baseline.json`，文件保留**只为人读**。
- Trenni 调度器**不**消费这个投影。本提案不让 audit 状态影响 worker / optimizer / implementer 的调度决策——那是 §4 epoch 的范畴。

为什么是 HTTP 端点而不是脚本自己重跑投影：投影逻辑只能有一处实现，否则 Trenni 投影和脚本投影会漂移。把 Trenni 拉进 audit 关键路径是已知代价，可接受。

---

## 5. Audit 触发隔离（解决评估里的 follow-up #1）

audit 三段式（baseline run / candidate run / auditor task）的 `coordinator.analyzer.result` **不**计入 `bundle_observations`。两条路径必须同时改：

- **Live**：`trenni/src/trenni/orchestrator.py:519` `_dispatch` → `_check_observation_threshold`（`orchestrator.py:963`）。
- **Replay**：`trenni/src/trenni/state.py:316-325` 在 replay `coordinator.analyzer.result` 时也累加 `bundle_observations`。**只改 live 那条不够**——Trenni 重启 replay 一次，audit observation 会原样累加回去，污染随重启复活。

落地方式（避免分裂）：把判断抽成单点函数 `_counts_toward_observation(event) -> bool`，Live 和 replay 共用。

事件自描述路径（默认方案 A）：

1. `scripts/run-audit.sh` / `run_audit.py` 在创建 baseline run、candidate run、auditor task 时，统一向 `task_env` 注入 `audit_run: true`。
2. **task_env 白名单必须放行 `audit_run`**——上一轮 `case_id` 曾被 Trenni `task_env_ref` 合成时白名单丢弃（obs S30），同样的故障模式不能复发。这一步必须先做，否则后续全部失效。
3. coordinator 在 emit `coordinator.analyzer.result` 时，从 task_env 读取 `audit_run` 并拷贝进 event data。
4. `_counts_toward_observation` 看 `event.data.audit_run`（不看 role：baseline/candidate run 的 role 实际上是 `worker`，按 role 过滤会漏掉前两段）。

副作用：implementer / optimizer 仍然能正常被 worker analyzer 触发；audit 只是不再"自我喂养"演化链。

---

## 6. 迁移步骤

1. 扩展 `task_env` 白名单放行 `audit_run`；coordinator 把它从 task_env 拷贝进 `coordinator.analyzer.result.data`。**这步先做**，否则 §5 隔离会静默失效。
2. 抽出 `_counts_toward_observation`，让 `orchestrator.py` live 路径和 `state.py` replay 路径共用；两者都按 `event.data.audit_run` 排除计数。
3. 实现 4 个事件的 emit 点：
   - `candidate.produced`：按 §3.1，由 Trenni 订阅 `ingress.github.received` 中 PR merged 事件后 emit；git capability finalize 不动，继续只 emit `git.pr_opened` / `git.auto_merge_enabled`；
   - `audit.compared`：`run-audit.sh` 完成时 emit；audit 报告和结果 JSON **照常生成**；
   - `baseline.accepted` / `candidate.rejected`：手工脚本 emit。
   
   先与现有 jsonl 写入**双写**。
4. 实现投影 + Trenni `GET /evolution/state` 端点 + 文件导出器。在双写期间，导出文件和手写文件应该收敛，差异即 bug。
5. 把 `run-audit.sh` 改成走 HTTP 端点读 baseline / candidate，不再读 JSON 文件。
6. 运行第二次连续运行 + 第二次 audit。验收条件见 §7。
7. 验收通过后删除手工写 jsonl / baseline JSON 的代码路径，文件改为只由投影写。**audit 报告 / 结果 JSON 不在此次替代范围内，继续由 `run-audit.sh` 生成。**

注意：`evolution.audit.compared.outcome=fail` 不自动等价于 `evolution.candidate.rejected`。Audit 只记录对比事实；candidate 是否拒绝仍由人工脚本显式 emit `candidate.rejected`。这样可以保留“audit fail 但暂不决定”的中间状态。

---

## 7. 验收

下一次连续运行 + audit 跑完，必须同时满足：

- Pasloe 事件流里能完整重建出 baseline 接受 → candidate 产生 → audit 比较 → candidate 接受/拒绝 的事实链，不依赖 jsonl。
- `candidate.produced` 的 `child_sha` 在 GitHub 上确实是合入后的 main head（用 `git ls-remote` 可证伪）。
- audit 运行期间不再出现"observation threshold 被 audit 自身的 analyzer.result 触发"的事件，且 Trenni 重启 replay 后 `bundle_observations` 不变（live + replay 双路径都验证过）。
- `evolution-log.jsonl` 由投影自动产出，与 Pasloe 事件流校对一致。
- `unreviewed_head_sha` 和 `recommended_audit_candidate_sha` 在 Trenni `GET /evolution/state` 返回值里可读，且与 `candidate.produced - (audit.compared + baseline.accepted + candidate.rejected)` 派生定义一致。
- `audit.compared.outcome=fail` 后，如果没有人工 `candidate.rejected`，投影仍能表达“已 audit 但未决”的状态，而不会把它误当成自动 rejected。
- 任何 SHA 字段都是 40 位。
- 报告文件继续存在，但任何字段都能从事件流回填。

---

## 8. 不在本提案，但关联（按下一步优先级排）

这些不做，但下一次连续运行如果想产出"指标差异 ≠ 0"的 audit，必须有人推：

1. **拆 `bootstrap-base`**：当前 baseline 和 candidate 在 `bootstrap-base` 上同为 fail，audit 区分度 = 0。在区分度还是 0 的前提下，§4 epoch 设计再精也没用。属于语义层（bundle / case），不属于本提案。
2. **§4 epoch 决策**：等本提案落地、且至少出现一次 candidate 与 baseline 真正分叉（不论方向）的 audit 之后再回头看。
3. **`audit/**` 受保护路径在远端的真实强制**：当前 ruleset 仍是 disabled（见 obs 803）。和本提案正交，但缺它的话 audit 事件再可信，远端仍可能被绕过。

---

## 9. 一句话

**用 4 个最小事件把 baseline/candidate 状态从 jsonl 搬到 Pasloe，candidate.produced 锚定到 GitHub merge webhook，audit 隔离同时覆盖 live 和 replay；audit 报告继续是文件，epoch / gate / 自动 promotion 继续不做。**

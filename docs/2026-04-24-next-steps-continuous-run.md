# 下一步：连续运行 + 累积后再 audit

**状态**: ✅ 已完成 — 真实连续运行已产出 `baseline_sha != candidate_sha` 的 audit 报告；candidate 未晋升
**日期**: 2026-04-24
**关联**:
- `docs/proposals/2026-04-23-evolution-gates-and-audit.md`（v0 smoke 已完成）
- `docs/proposals/2026-04-24-lck-slow-audit-search.md`（Draft，暂不实施）
- `docs/reports/audit-2026-04-24.md` / `audit-2026-04-24-smoke.md`

---

## 已经跑通的事

1. **最简自演化触发链路**：N × worker task → analyzer 阈值 → optimizer → implementer 已验证可触发；本阶段要重新确认 `new bundle sha → worker 使用新 bundle` 的最后一跳
2. **Audit 三段式 plumbing**：baseline run → candidate run → audit task → 报告产出、S3 artifact 传递、digest 校验、audit_tree_sha 独立追踪
3. **两份真实报告**：`bootstrap-smoke` 通过，`bootstrap-base` 未通过
4. **bundle 发布路径已收窄**：`factorio-bundle/capabilities/git.py` 当前走 `job/<id>` 分支 → PR → auto-merge；`factorio-bundle/.github/workflows/policy.yml` 阻止 PR 修改 `audit/` 和 `.github/`

## 2026-04-24 完成记录

本 operator projection 已由 `long-20260424-182103` 完成。过程与结论见：

- `docs/reports/continuous-long-run-2026-04-24.md`
- `docs/reports/audit-long-20260424-182103.md`
- `docs/reports/audit-long-20260424-182103/bootstrap-base.json`

实际结果：

- 12 个 worker task 中 11 个完成，1 个在 bundle clone prepare 阶段遇到 transient SSL failure。
- 第一轮 optimizer → implementer 成功把 bundle 从 `90be69a9522600d1b609d0f1c6b455906ac06e96` 推进到 `48f228f443461e69be9ab87caf2d478a3605234b`。
- 手工 audit 完成了第一次 `baseline_sha != candidate_sha` 的真实对比。
- baseline 和 candidate 都未通过 `bootstrap-base`：`red_science_pack=0`、`must_complete=false`。
- candidate 未晋升，`last-audited-baseline.json` 不更新。
- audit run 本身又触发了第二轮演化，bundle 后续推进到 `1f0a572`；这暴露出 audit task 需要隔离出普通 observation threshold。

## 两份报告的真实语义

两份报告里 `baseline_sha == candidate_sha`。这验证了 **plumbing**，不是真正的两个不同 bundle 的对比。第一次 `baseline_sha != candidate_sha` 的 audit 对比还没发生过。

同时，本轮接受当前 `factorio-bundle` main head `7b2715285f094a01525c42893cb94ddd1dc64e60` 作为首次连续运行的 exploratory baseline。此前的 `e6b1e07d49c0ed3890cafe49b27a64b660b970e4` smoke 结果视为 v0 plumbing / smoke 参照，不作为当前连续运行的正式 baseline。

## 下一步判断

前提：factorio bundle 足够简单，"连续演化一段时间之后再重跑一次 audit" 不是难题，不需要 LCK 的多 trajectory 编排、不需要 epoch 契约、不需要 Trenni schema 改动。

所以下一步不是实施 LCK、也不是扩展 audit 契约，而是：

> **让现有链路跑，给多样化的 task 输入，积累若干次 bundle 演化后，手工触发一次 audit，用 accepted baseline 的 `bundle_sha` vs `current_main_head` 做真实对比。**

临时做 audit（v0 smoke）是为了先建参照系，不是目的。参照系已有，回到主循环。

## 当前运行边界

这次连续运行不是 direct-main push。当前 bundle git capability 已经走 PR + auto-merge；`audit/` 和 `.github/` 也有 workflow 保护。

但它仍然不是完整 promotion pipeline，原因是：

- accepted baseline 还没有成为 Pasloe 事件和 Trenni state 的正式状态；
- bundle head 变化还没有一条明确的 `parent_sha → child_sha` 演化事件；
- audit 结果只进入报告，不自动触发 promotion / rollback；
- GitHub 远端的 required checks / auto-merge 设置仍需作为运行前 preflight 确认。

因此本轮仍标为 **exploratory continuous run**。允许 main head 随 PR auto-merge 前进，但不得把每次 head 变化直接称为 promoted baseline。

开跑前记录：

- `initial_head`：`7b2715285f094a01525c42893cb94ddd1dc64e60`
- 当前 accepted baseline projection：`docs/reports/last-audited-baseline.json`
- 当前演化日志 projection：`docs/reports/evolution-log.jsonl`

失败后的回退优先使用 revert commit，不默认 force push。如果必须 force-with-lease，记录旧 head、新 head、操作者、原因，并立刻重跑 `bootstrap-smoke`。

## 临时 projection 文件

这些文件是第一次连续运行的 operator projection，不是最终架构。

1. **accepted baseline projection**：`docs/reports/last-audited-baseline.json`
   - 作用：锚定"当前人工接受的 baseline 指针"，便于下一次手工 audit 不靠人脑记 sha。
   - 不是效果本身。效果事实仍在 audit report、result artifact、Pasloe 事件图里。
   - 只有 candidate 被人工接受为新的 baseline 后才更新；单纯跑完 audit 不更新。

2. **evolution log projection**：`docs/reports/evolution-log.jsonl`
   - 作用：临时记录每一次 bundle head 变化，给首次连续运行和后续 LCK/epoch 设计提供 retrospective 原料。
   - 当前 JSONL 不改事件契约、不改 Pasloe schema。
   - 长期应由 Pasloe 事件承载，Trenni state 投影出当前 accepted baseline、active candidate、pending audit boundary。

长期正式归属应该是：

- Pasloe 事件流保存 `baseline accepted`、`bundle head advanced`、`audit compared`、`candidate accepted/rejected` 等事实；
- Trenni state 从事件重建当前 baseline / active candidate / audit boundary；
- 文件报告只做可读产物，不作为状态源。

## 开跑前的最小 checklist

都是分钟级工作，不是新机制：

1. **确认 baseline projection 已写入**：`docs/reports/last-audited-baseline.json` 指向 `7b2715285f094a01525c42893cb94ddd1dc64e60`。
2. **确认 evolution log 初始行已写入**：`docs/reports/evolution-log.jsonl` 至少有一次 `baseline.accepted` 记录。
3. **发布权限检查**：确认 GitHub required checks / auto-merge 设置仍能阻止修改 `audit/` 和 `.github/` 的 PR 合入。
4. **运行面检查**：Pasloe、Trenni、S3/RustFS、GitHub token / SSH remote 均可用；不要只看容器 exited code。
5. **任务多样性**：准备 2-3 个差异化 worker task 场景。反复跑同一 task 会让 observation 单向放大，bundle 只会在一个方向 hill climb。

## 任务多样性边界

当前 `factorio-bundle` 很薄：`git`、`factorio_server`、worker/optimizer/implementer/auditor、少量 RCON 查询脚本、两个 audit case。第一批任务应限制在固定 save 上可由 RCON 或 acceptance.lua 明确验证的目标。

建议第一批 worker task：

1. **bootstrap-smoke 保底**：从固定 save 启动，放置并保存至少一个 `wooden-chest`。
2. **最小铁板链路**：构造或修复 burner mining drill → stone furnace → iron plate 的最小链路，用 `scripts/query_iron_plate_line.lua` 验证燃料、输入、输出和阻塞原因。
3. **小型 automation science milestone**：先用 `automation-science-pack >= 1/5/10`，不要直接回到 500 红瓶。

如果某个 task 要晋升为 audit milestone，再手工添加新的 `audit/<case>/acceptance.lua` 和 `suite.yaml` case；这属于受保护路径，需要人工 review，不让 implementer 自动合入。

## Regression 规则

任何一次 audit 判 candidate 严格差于 accepted baseline：

- 不更新 `last-audited-baseline.json`；
- 在 `evolution-log.jsonl` 记录 rejected candidate；
- 手工 revert 到 accepted baseline 或创建修复 PR 后继续跑；
- 回退后重跑 `bootstrap-smoke`，确认 v0 plumbing 未坏。

## 可验证的下一个里程碑（已完成）

不是"演化了 N 次"，而是：

> 连续运行一段时间后产出 **第一份 `baseline_sha != candidate_sha` 的 audit 报告**，报告里至少出现一次 candidate 相对 accepted baseline 的指标差异（方向不限，好或坏都是信息）。

这是第一次真正意义上"自演化产生了可测量差异"的证据。在此之前的演化都是盲跑。

这份报告必须同时说明：

- baseline 来自 `last-audited-baseline.json`；
- candidate 来自本轮连续运行的 `current_main_head`；
- 两者使用同一个 `task_env_ref` / `case_id` / `audit_tree_sha`；
- candidate 是否被人工接受为新的 baseline；
- 若未接受，回退方式与回退后的 smoke 结果。

完成状态：

- `baseline_sha != candidate_sha`：已满足，见 `audit-long-20260424-182103.md`。
- 指标差异：未出现改善；baseline 和 candidate 在 `bootstrap-base` 上同为 fail。
- 人工接受：未接受，baseline projection 保持不变。
- 回退：未执行强制回退；candidate 没有晋升，后续 bundle head 只作为未审计 head 继续存在。

## 两份 proposal 的状态（完成后）

- `2026-04-23-evolution-gates-and-audit.md`：v0 手工 audit 提案已完成到"第一次差异化 audit"证据层。`bootstrap-base` 仍未通过，§4+ 仍不实施。
- `2026-04-24-lck-slow-audit-search.md`：继续 Draft，不实施。连续运行阶段会被动产生 LCK 想记录的东西（strategy family、trajectory），但先以 `evolution-log.jsonl` 的形式，不以 schema 形式。等到出现"指标差异显著但人读不懂方向"的 audit 报告时，LCK 的结构化需求才是真痛点。
- `docs/design/github-pr-ingress.md` / audit 提案里的 branch + PR + CODEOWNERS 路径：本地 bundle 代码已有 PR + policy 形态；正式 promotion pipeline 仍需把 accepted baseline / audit decision 集成到 Pasloe 事件和 Trenni state。

## 不做

- 不实施 LCK
- 不新增正式事件契约
- 不改 Trenni / Pasloe schema
- 不自动化 audit 触发（手工 `run-audit.sh` 就够）
- 不自动 rollback
- 不把每次 merged head 变化称为 promotion
- 不把 failed audit 后的 `current_main_head` 记录为 accepted baseline

## 一句话

**参照系已建好，当前 baseline 先用临时 projection 锚定；回到主循环跑一段时间，让第一次真实差异化 audit 自然浮现。** 在此之前所有机制化设计都是提前优化。

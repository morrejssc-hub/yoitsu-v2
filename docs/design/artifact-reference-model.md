# Artifact 引用模型

**状态**: Active
**日期**: 2026-04-23
**范围**: 事件 payload 里 artifact 引用的最小契约；coordinator / capability / agent 产生的外部内容如何入事件流

## 1. 目标

定义一件事：**事件流需要引用外部内容（代码、二进制、save 文件、观测结果）时，引用本身长什么样。**

不定义：

- 不定义 artifact 存储实现
- 不定义 artifact 的 CRUD API
- 不定义 artifact 的 commit graph / branch / merge / revert

artifact 的谱系（lineage）由事件图表达，不由 artifact 子系统自己表达。yoitsu-v2 不为 artifact 发明第二套 git。

## 2. 两种引用

所有外部内容引用归入两类之一：

### 2.1 `git_ref` — 代码 / 文本 / 可 diff 内容

适用于：bundle、workspace 仓库代码、agent 修改的脚本、可以 `git diff` 的任意文本。

必填字段：

| 字段 | 说明 |
|---|---|
| `repo` | Git URL（HTTPS / SSH），指向不可变远端 |
| `sha` | commit sha（完整 40 位） |

可选字段：

| 字段 | 说明 |
|---|---|
| `path` | 仓库内相对路径（如只引用某个文件 / 子树） |
| `ref_hint` | 人类可读分支 / tag 名，仅用于溯源显示，**不参与因果判定** |

示例：

```json
{
  "bundle_ref": {
    "repo": "https://github.com/org/factorio-bundle",
    "sha": "92100d1a...",
    "ref_hint": "main"
  }
}
```

### 2.2 `blob_ref` — 二进制 / 非 repo 产物

适用于：Factorio save 文件、截图、评测报告、模型权重、任何不适合进 Git 的内容。

必填字段：

| 字段 | 说明 |
|---|---|
| `uri` | 稳定 URI（`s3://`、`file://`、HTTP(S)）。读 `latest` 形式不允许 |
| `digest` | 内容 digest，格式 `<alg>:<hex>`，如 `sha256:ab12...` |
| `size` | 字节数 |

可选字段：

| 字段 | 说明 |
|---|---|
| `mime` | MIME type，如 `application/x-factorio-save` |
| `storage_version` | 对象存储的 version id（若存储支持强版本号） |

示例：

```json
{
  "save_ref": {
    "uri": "s3://yoitsu-artifacts/saves/run-4823.zip",
    "digest": "sha256:ab12cd34...",
    "size": 8421376,
    "mime": "application/x-factorio-save"
  }
}
```

## 3. 引用出现的位置

引用以字段形式嵌入事件 `data`，不以独立事件类型存在。

建议命名约定：

- 输入引用：`<name>_ref`（如 `bundle_ref`、`baseline_save_ref`）
- 输出引用：`<name>_ref` 放在产生它的事件 payload 里

示例事件：

| 事件 | 引用字段 |
|---|---|
| `orchestrator.task.created` | `bundle_ref`（代替当前 `bundle_sha`，向后兼容期内保留旧字段） |
| `coordinator.job.completed` | `published_refs` 为 `git_ref` 数组 |
| `coordinator.capability.completed`（save/artifact capability） | `data.artifact` 为 `blob_ref` |
| `coordinator.analyzer.result` | 若 analyzer 产生 artifact，`data.artifact` 为 `blob_ref` |

## 4. 非目标

- **不建 artifact commit graph**：两个 blob 之间的衍生关系，通过事件"A 读取输入 X，产出输出 Y" 的前后因果表达。
- **不建 artifact branch / merge**：演化分支由 bundle Git 承担；blob 只是 bundle/capability 的运行产物。
- **不建 artifact 自己的 lineage 表**：Pasloe 事件流 + domain detail 表（jobs / tools / observations）已覆盖。
- **不承诺 artifact 垃圾回收**：当前阶段假设存储容量充足；GC 属于后续运维问题。

## 5. 外部内容"读 latest"的禁令

不允许：

- 在事件 payload 里写 `https://github.com/org/repo`（无 sha）
- 在事件 payload 里写 `s3://bucket/latest.zip`（无 digest）
- 在 capability 里读 `main` 分支最新代码后，只把分支名写进事件

允许：

- capability 内部克隆 `main`，但 emit 事件时必须把实际 sha 钉入 `git_ref`
- capability 写对象存储，但 emit 事件时必须附 digest

原则：**外部内容 latest 可以是实现细节；一旦要入事件，就必须冻结为不可变引用。**

## 6. 与现状的差异

当前事件里已经有若干 ad hoc 的引用字段：

| 现状字段 | 状态 | 建议 |
|---|---|---|
| `orchestrator.task.created.data.bundle_sha` + `bundle_url` | 实际已是 `git_ref` 的扁平版本 | 保留；必要时可升级为 `bundle_ref: {repo, sha}`，向后兼容 |
| `coordinator.job.completed.data.published_refs` | 已是 PR URL 数组，非标准 | 未来可规整为 `git_ref` 数组，但当前不强制 |
| Factorio save / mods / scenario | **当前完全没入事件** | 见 `TODO.md` 的 "任务环境指纹" 项 |

本文不强制立刻重构现有字段。原则是：**新增 artifact 引用时按本文；存量字段在各自文档更新时顺手对齐。**

## 7. 一句话结论

**事件流只承诺引用的不可变性；字节去哪里，由现有系统（Git 远端、对象存储）承担。**

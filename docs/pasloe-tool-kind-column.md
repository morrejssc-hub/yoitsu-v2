# Pasloe: detail_tools 增加 kind 列

> 术语说明：本文中若提到旧称呼 `TaskManager` / `JobManager`，在当前代码里分别对应 `Orchestrator` / `Supervisor`。若与实现命名不一致，以代码为准。

## 背景

Runner PR-2 在 `agent.tool.result` 事件的 `data` 字段里加入了 `kind` 字段（`ok` / `argument_error` / `runtime_error` / `timeout` / `unknown_tool`）。当前 `detail_tools` 表不存储该字段，查询工具失败率时无法区分"参数错"和"工具挂"，`/tools/stats` 只有成功率，没有失败归因分布。

## 现状

`pasloe/src/pasloe/domains/tools.py` 的 `ToolDetail` 模型：

```python
class ToolDetail(EventDetailBase):
    __tablename__ = "detail_tools"
    event_id      # FK → events.id
    job_id        # index
    tool_name     # index
    tool_call_id
    state         # "called" | "result"（从 event_type 最后一段取）
    success       # bool, nullable（仅 result 事件有意义）
    duration_ms   # int, nullable
    # ← kind 列缺失
```

`from_event` 只在 `state == "result"` 时会有 `success` / `duration_ms`；`kind` 只在 `state == "result"` 时有意义（`called` 事件没有 kind）。

## 改动范围

### 1. `ToolDetail` 模型（tools.py）

增加一列：

```python
kind: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
```

`nullable=True`：旧事件和 `state == "called"` 行不填值，保持兼容。

`from_event` 里补充提取：

```python
kind=data.get("kind") or None,
```

`to_payload` 里跟 `success`/`duration_ms` 一样按需输出：

```python
for key in ("job_id", "tool_name", "tool_call_id", "success", "duration_ms", "kind"):
    ...
```

### 2. `/tools/stats` 端点

当前只按 `tool_name` 聚合计数 / 成功率 / 平均耗时，加上 `kind` 分布：

```json
{
  "by_tool": {
    "bash": {
      "calls": 120,
      "successes": 115,
      "avg_duration_ms": 340.2,
      "by_kind": {
        "ok": 115,
        "timeout": 3,
        "runtime_error": 2
      }
    },
    "spawn": {
      "calls": 8,
      "successes": 7,
      "by_kind": {
        "ok": 7,
        "argument_error": 1
      }
    }
  }
}
```

实现：对 `state == "result"` 的行按 `(tool_name, kind)` 做第二次聚合，或在同一查询里用 `GROUP BY tool_name, kind`，再在 Python 侧折叠成嵌套结构。

也可以加 `/tools/stats?group_by=kind` query param，按 `kind` 纬度汇总全局失败率（不区分 tool）——对报警规则更有用：`argument_error > N% → 提示模型在产出格式错的 tool call`。

### 3. 数据库迁移

新增 nullable 列 + index，无需回填，Alembic migration：

```python
def upgrade():
    op.add_column("detail_tools", sa.Column("kind", sa.String(), nullable=True))
    op.create_index("ix_detail_tools_kind", "detail_tools", ["kind"])

def downgrade():
    op.drop_index("ix_detail_tools_kind", "detail_tools")
    op.drop_column("detail_tools", "kind")
```

## 影响面

| 层 | 文件 | 改动 |
|---|---|---|
| 模型 | `pasloe/src/pasloe/domains/tools.py` | `ToolDetail` 加 `kind` 列，`from_event`/`to_payload` 更新 |
| API | `pasloe/src/pasloe/domains/tools.py` | `/tools/stats` 返回体加 `by_kind` |
| 迁移 | `pasloe/alembic/versions/` | 新增 migration 文件 |
| 下游 | Trenni 的 ControlPlane / TaskManager | 不受影响，不读 Pasloe 的 detail 表 |

## 不做的事

- **不回填旧数据**：`kind` nullable，旧行 `kind=NULL`，查询时 `WHERE kind IS NOT NULL` 或 `COALESCE(kind, 'unknown')` 即可。
- **不把 `kind` 加进 `/tools` list 端点的过滤参数**：目前没有按 kind 检索的诉求，等出现再加。
- **不在 `called` 事件里写 kind**：`kind` 只在 `result` 里有语义，`called` 行留 NULL。

## 优先级

可以在 runner PR-2 之后独立上。不阻塞任何现有功能，只影响 stats 可观测性。建议与下一次 schema migration 合并，不单独为一列开一个 migration。

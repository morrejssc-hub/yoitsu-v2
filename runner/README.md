# Runner — Agent Loop

在 agent 容器内运行的 LLM ↔ 工具循环。

**运行**: 由 Coordinator 在 Pod 内启动（`uv run python -m runner` 也可独立调试）
**设计**: Task 模型见 `../docs/design/flat-task-model.md`

内置工具: `bash`, `spawn_job`。Bundle 可补充自定义工具。

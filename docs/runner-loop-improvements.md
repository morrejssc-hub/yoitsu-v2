# Runner Agent Loop 改进设计

## 背景

Runner 是 yoitsu-v2 中"一次性 agent loop"的执行器，位于 Coordinator 容器之下、替代传统 IDE/会话型 agent。当前 `runner/src/runner/pipeline.py` 的循环足够跑通主流程，但在以下三处存在明确技术债：

1. **终止协议不明确** —— 依赖"两次无 tool 响应"启发式（`_IDLE_PROMPT`），这是早期为了兼容"模型偶尔输出格式错误的 tool call → OpenAI SDK 当作 text 返回 → loop 误判完工"问题的补丁。曾尝试过显式 `complete()` tool，但模型不稳定主动调用，最后把 tool 删了却留下了 idle 机制。
2. **Tool 调用无参数校验** —— 参数错误和工具运行错误都被吞成同一条 `Tool error: ...`，模型无法据此自我纠正。
3. **Tool 结果语义单一** —— `ToolResult` 只有 `success: bool`，不能区分"参数错/运行错/超时/未知工具"。

对标 `pi-mono/packages/agent`（pi-agent）后的结论：我们**不需要**把 runner 抬成 pi-agent 那种通用 loop runtime（不要 steering queue、follow-up queue、session/branch、AgentMessage 类型体系、并行 tool 执行、完整 `AgentLoopConfig`），但可以借鉴其中三个窄点：显式终止、前置参数校验、错误分类。

形态定位：**直接复用 pi-agent 的 `runAgentLoop` 级别的设计思路，不要 `Agent` 壳**。runner 是 job executor，不是会话 runtime。

## 本次改动目标

仅做两件事，拆成两个独立 PR：

### PR-1: 终止协议收敛

**去除 idle 启发式**，终止判定改为 `finish_reason` 驱动。

- 删除 `pipeline.py:251-271` 的 `idle_pending` / `candidate_summary` / `_IDLE_PROMPT` 常量。
- 新终止条件：`response.tool_calls == []` **且** `response.finish_reason == "stop"` → 结束，`summary` 取最后一条 assistant text。
- 应对"malformed tool call 被当 text 返回"：若 `finish_reason == "tool_calls"` 但 `tool_calls == []`（SDK 解析异常），回注一条 user 消息 "Your last response declared tool_calls but none were parseable — please retry using the proper tool calling API." 然后继续 loop（不当作完工）。
- `IterationLimitReached` 路径保持不变，返回 `status="partial"`。

**Why**：finish_reason 是协议层面的确定信号，不再依赖模型自觉调用 `complete()`，也不再浪费一次 LLM iteration 做"你做完了吗"的二次确认。

**验证**：需要观察一次 smoke 跑通，确认：
- `agent.job.completed` 事件正常发射
- `require_commit` 的 hallucination gate 行为不变（role 要求 commit 时仍然能拦住空退出）
- trace 里 iteration 数比改动前少 1（idle 确认消失）

### PR-2: Tool 参数校验 + 错误分类

**`ToolResult` 扩字段 + 前置校验**。

```python
@dataclass
class ToolResult:
    success: bool
    output: str
    kind: Literal["ok", "argument_error", "runtime_error", "timeout", "unknown_tool"] = "ok"
```

`ToolDispatcher.execute` 改造（`tools.py:196-249`）：

1. 进入前按 schema 校验：检查 `required` 字段存在、顶层 `type` 匹配（轻量实现，不引入 jsonschema 依赖）。失败返回 `ToolResult(success=False, output="missing required: X | wrong type: Y", kind="argument_error")`，**不进 func**。
2. 运行时异常仍按现在的路径捕获，但标记 `kind="runtime_error"`。`_bash` 的 `TimeoutExpired` 专门映射为 `kind="timeout"`。
3. 未知工具：`kind="unknown_tool"`。
4. 发给 LLM 的 `content` 前缀带 `[argument_error]` / `[runtime_error]` / `[timeout]`，帮助模型区分"是我传参错了"还是"工具挂了"。
5. Trace `agent.tool.result` 事件 `data` 里增加 `kind` 字段。

**Why**：模型对"参数错"和"工具错"的纠错策略应当不同（前者改参数，后者切换策略/报错）。目前混为一谈导致无效重试。

**验证**：
- 已有的 tool 成功路径不变（`kind="ok"` 不影响现有断言）
- 构造单测：故意传错参数（如 `bash` 没有 `command`），断言 `kind="argument_error"` 且 func 未被调用
- smoke：确认 `agent.tool.result` 事件里 `kind` 字段出现

## 明确**不做**的事

| 项 | 为什么不做 |
|---|---|
| Steering / follow-up queue | runner 是一次性 job，不是交互会话 |
| Session / branch / compaction | 那是 IDE agent 的会话管理层 |
| AgentMessage 类型体系 | dict 够用，现在没有 UI-only/notification 消息需求 |
| 并行 tool 执行 | runner 的 tool 组合（bash/spawn/git）几乎全是不可并行的有副作用操作，收益为零 |
| 完整 `AgentLoopConfig` 可配置接口 | runner 不是 library，不需要做成可扩展壳 |
| before/after tool hook | pod 已硬隔离，安全门禁价值低；输出裁剪/observation 提取等 nice-to-have，等具体诉求出现再加 |
| turn_id | job_id 就是单次 loop 身份，`iteration` 已足够区分轮次 |
| Per-turn context 注入 | coordinator 侧已做 4 阶段 context fn，runner 只承接组装好的 prompt；压缩等到真正溢出再说 |

## 落地顺序

**必须分两个 PR**，不要合并：

1. 先做 PR-1（终止协议）。它改变了 job 的退出行为，需要独立观察一次 smoke 的 `agent.job.completed` / `require_commit` / iteration 预算联动。
2. PR-1 稳定后再做 PR-2（参数校验 + 错误分类）。这是数据结构变动，影响面更大（trace 消费方、测试断言），单独过审。

## 影响面清单

**PR-1 影响**：
- `runner/src/runner/pipeline.py`：`_run_agent_loop` 主体
- 无新测试文件需要；runner 现有测试如果依赖 idle 行为，需要同步更新

**PR-2 影响**：
- `runner/src/runner/tools.py`：`ToolResult` dataclass、`ToolDispatcher.execute`
- Runner 测试：新增一个参数校验用例
- 下游 trace 消费方（Pasloe/Trenni）：`agent.tool.result` 多一个 `kind` 字段，属于向下兼容的扩展

## 参考

- 对标源：`pi-mono/packages/agent/src/agent-loop.ts:475-525` 的 `prepareToolCall`（`prepareArguments` → `validateToolArguments` → `beforeToolCall` 三层解耦）
- 当前 runner 终止逻辑：`runner/src/runner/pipeline.py:251-271`
- 当前 tool dispatch：`runner/src/runner/tools.py:196-249`

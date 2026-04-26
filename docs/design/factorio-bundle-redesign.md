# 实施阶段

**阶段 1（当前）：Audit 阶梯重排**
不碰运行时代码。新增 `bootstrap-burner-line`（≥10 iron-plate）和 `bootstrap-science-small`（≥5 automation-science-pack）两个中间 case，把 `bootstrap-base` 的 `must_complete` 改为 false。让 baseline/candidate 在每次 audit 里出现可比信号。

**阶段 2（下一步）：Worker prompt 收紧 + 移除 raw RCON**
新增 `factorio_script.py` Python 壳，暴露 `read.*` 和少量 `action.*` primitive；worker 只调这个工具，不再看到 raw RCON。所有 Lua 仍走 `rcon_run.py` 调用 bundle 脚本，**不引入 mod**。验证”worker 只调脚本”假说。

**阶段 3（仅当阶段 2 暴露出 rcon_run.py 的真实瓶颈时）：yoitsu_actor mod**
在游戏内维护 actor 状态、action queue、reservation。如果 rcon_run.py 已经够用，这一层跳过。domain plugin（§9.2）直接砍掉，不进任何阶段——bundle 策略让 worker 通过组合 primitive 自己演化，不硬编码。

---

我建议把它一步到位重构成 **”Factorio Actor Runtime”**：agent 不再直接操作 RCON / Lua，而是只调用一组脚本接口；插件在游戏内维护一个“受限 actor”，所有写入世界的动作都必须经过 actor 的移动、背包、距离、时间和实体规则校验。读世界可以强，写世界必须像玩家一样慢。

这能同时解决你提到的几个点：**玩家 vs 实体不混淆、玩家动作能做但实体不能做的问题、RCON 多行 Lua 不稳定、tick 不推进、agent 乱写 Lua、以及 audit 无法产生有效 signal**。当前 bundle 已经有 `worker / optimizer / implementer / auditor`、`factorio_server`、`git`、audit suite 和 protected path 边界，所以这个设计应放在 factorio-bundle 内作为它自己的游戏插件与工具层，而不是改 Yoitsu 核心。

---

# 1. 核心定义：不要再把“玩家”“实体”“agent”混成一个东西

Factorio 里 `LuaPlayer` 是玩家对象，但玩家可能没有 character；character 才是世界里跑来跑去的小人实体。官方 1.1.110 API 也明确说 player may or may not have a character。([Factorio API Docs][1]) 同时 `LuaControl` 是 `LuaPlayer` 和实体之间的共同接口，但如果通过实体访问 player-related function，这个实体必须是 character entity。([Factorio API Docs][2])

所以我建议引入一个独立概念：

```text
Agent      = LLM，在 Yoitsu runner 里
Actor      = Factorio 插件维护的“可行动角色”
Character  = 游戏里的 character entity，可选，只作为 actor 的物理/视觉载体
Player     = Factorio 的 LuaPlayer，可选；headless/RCON 下通常不要依赖它
Entity     = 游戏世界中的机器、资源、箱子、矿机、character 等
Force      = 阵营，例如 player force
```

**关键决策：agent 永远不直接操作 Entity。agent 只能提交 ActorAction。**

Actor 可以有一个绑定的 character entity，但 actor 的权威状态不是 `LuaPlayer`，而是插件内的：

```lua
global.yoitsu.actors[actor_id] = {
  actor_id = "worker-1",
  force = "player",
  surface = "nauvis",
  position = {x = 0, y = 0},
  character_unit_number = 12345, -- 可选
  inventory = "use_character_inventory_or_virtual_inventory",
  cursor = nil,                  -- v1 可以不建模手上物品
  queue = {},
  reserved_items = {},
  mode = "relaxed_physical"
}
```

这样就不会再出现“实体能不能做玩家动作”的概念混乱。**玩家动作由 actor runtime 解释，实体只是被读/被操作的对象。**

---

# 2. 总体架构

新的 factorio bundle 运行时分四层：

```text
Agent
  ↓ 只调用一个工具：factorio_script(name, args)
Python tool / RCON bridge
  ↓ 只调用 /yoitsu 或 remote.call("yoitsu_actor", ...)
Factorio 插件 yoitsu_actor
  ↓ read 直接执行；write 进入 action queue
Factorio 世界
```

Yoitsu 的 Pod 语义不用动：每个 Job 仍然是一个 Pod，Factorio 仍然是 worker/auditor Pod 内的 sidecar；这符合当前设计里“Coordinator 在当前 Pod 内动态拉起 agent/sidecar，Pod 是 Job 的运行边界”的模型。

Factorio 插件提供两个入口：

```lua
commands.add_command("yoitsu", "Yoitsu actor runtime command", function(command)
  -- command.parameter 是 JSON/base64 JSON
  -- 返回值用 rcon.print(JSON)
end)
```

以及可选的：

```lua
remote.add_interface("yoitsu_actor", {
  dispatch = function(request) ... end
})
```

Factorio 1.1.110 支持脚本注册 remote interface，其他脚本可通过 `remote.call` 调用；也支持 `commands.add_command` 注册自定义 console command；RCON 响应可以通过 `rcon.print` 返回给调用方。([Factorio API Docs][3])

---

# 3. 暴露给 agent 的唯一工具

worker role 不再暴露 `factorio_rcon`。只暴露：

```python
factorio_script(name: str, args: dict) -> dict
```

示例：

```json
{
  "name": "read.world_summary",
  "args": {"radius": 64}
}
```

```json
{
  "name": "actor.submit",
  "args": {
    "actor_id": "worker",
    "actions": [
      {"type": "move_to", "position": {"x": 10, "y": 5}},
      {"type": "place_entity", "item": "burner-mining-drill", "position": {"x": 12, "y": 5}, "direction": "east"},
      {"type": "insert_item", "target": {"entity_id": "..."}, "item": "coal", "count": 5},
      {"type": "wait_until", "condition": {"type": "item_count", "item": "iron-plate", "gte": 10}, "max_ticks": 3600}
    ]
  }
}
```

这实现你说的“最好只暴露脚本”：agent 调的是脚本名和结构化参数，不写 Lua，不拼 `/c`，不 require bundle 文件。最近 audit 里多行 `/c local ...` 失败、`require("scripts.query_game_state")` 失败，正是因为 agent 被迫直接理解 Factorio/RCON/Lua 运行环境。

---

# 4. 读写分离：读可以强，写必须受限

## 4.1 Read scripts：允许强读

读脚本可以直接扫世界、读实体、读配方、读科技、读统计。它们不改变世界。

建议第一批：

```text
read.actor_state
read.world_summary
read.entities
read.entity
read.resources
read.inventory
read.recipes
read.technologies
read.production
read.belts
read.machines
read.audit_metrics
```

这些可以使用 `LuaSurface.find_entities_filtered`、`count_entities_filtered` 等 API。Factorio surface API 支持按 area、position、radius、name、type、force 等过滤实体。([Factorio API Docs][4])

读返回必须是“agent 可用的语义数据”，不要把 LuaObject 原样序列化。例如：

```json
{
  "tick": 12345,
  "actor": {
    "position": {"x": 0, "y": 0},
    "inventory": {"iron-plate": 12, "coal": 5}
  },
  "nearby": {
    "resources": [
      {"id": "res:iron-ore:10:5", "name": "iron-ore", "amount": 834, "position": {"x": 10, "y": 5}}
    ],
    "entities": [
      {"id": "unit:123", "name": "burner-mining-drill", "force": "player", "position": {"x": 12, "y": 5}}
    ]
  }
}
```

## 4.2 Write scripts：只能提交动作，不直接改世界

写脚本只有：

```text
actor.submit
actor.status
actor.wait
actor.cancel
actor.reset
```

`actor.submit` 不直接放实体，而是把 action 放进队列：

```lua
global.yoitsu.actors[actor_id].queue[#queue+1] = action
```

插件每 tick 或每 N tick 执行队列。Factorio runtime stage 本来就是通过事件让 mod 参与游戏世界，runtime API 提供 `script` 事件注册和各类对象访问。([Factorio API Docs][5])

---

# 5. 动作模型：每个写动作都有 6 个阶段

所有动作统一走：

```text
validate → reserve → travel → manipulate → settle → verify
```

含义：

1. **validate**：参数、目标、距离、物品、碰撞、科技、配方、权限检查。
2. **reserve**：预留背包物品，防止队列里两个动作重复花同一件物品。
3. **travel**：如果不在范围内，消耗 ticks 移动过去。
4. **manipulate**：真正修改世界，例如放置、挖矿、插入物品。
5. **settle**：等待游戏自然推进，例如机器生产、矿机挖矿。
6. **verify**：确认结果，并返回结构化 diff。

动作状态：

```text
queued
running
blocked
completed
failed
cancelled
```

动作结果：

```json
{
  "action_id": "act-001",
  "status": "completed",
  "started_tick": 1000,
  "completed_tick": 1120,
  "cost": {
    "ticks": 120,
    "items": {"burner-mining-drill": 1}
  },
  "effects": {
    "created_entities": ["unit:123"],
    "inventory_delta": {"burner-mining-drill": -1}
  }
}
```

---

# 6. “玩家式”动作清单

## 6.1 移动

```json
{"type": "move_to", "position": {"x": 10, "y": 5}}
```

规则：

* 不允许瞬移式免费移动。
* 插件按距离计算 tick 成本。
* v1 可以“分段 teleport character entity”，但总耗时必须等于移动时间。
* 如果路径被水/建筑/悬崖阻挡，返回 blocked。
* 允许 `move_near(entity_id, range)` 作为便捷动作。

这个是“物理放松但不作弊”：实现上可以用 teleport 步进，但语义上付出移动时间。

## 6.2 放置实体

```json
{
  "type": "place_entity",
  "item": "burner-mining-drill",
  "position": {"x": 12, "y": 5},
  "direction": "east"
}
```

规则：

* actor 背包必须有该 item。
* actor 必须在 build range 内。
* item 必须能放置成实体。
* surface 必须允许放置。
* 成功后背包扣 1。

严格模式下，如果绑定了真实 `LuaPlayer`，可以使用 cursor + `build_from_cursor`；Factorio 的 `build_from_cursor` 会像玩家正常建造一样减少 cursor stack。([Factorio API Docs][1])

headless 模式下走 relaxed-physical：

1. 检查 `surface.can_place_entity(...)`。
2. 从 actor inventory/remove_item 扣物品。
3. `surface.create_entity(...)` 创建实体。
4. 记录 `raised_built` 或内部 action log。

Factorio 1.1.110 surface API 有 `can_place_entity` 做碰撞/地形检查，也有 `create_entity` 创建实体。([Factorio API Docs][4])

这正好对应你说的“可以适当放宽，例如不用真的先拿到手上，可以直接从背包放置”。我建议默认就是这样：**不建模 cursor，直接从背包扣物品再放置**。

## 6.3 拆除/挖矿

```json
{"type": "mine_entity", "target": {"entity_id": "unit:123"}}
```

规则：

* 必须在 mining range 内。
* 目标必须可挖。
* 消耗 mining time。
* 产物进入背包，背包满则 fail 或 spill，建议默认 fail。
* 如果有真实 `LuaPlayer`/character，可用 `mine_entity` 语义；官方 API 有“as if this player or character mined it”的方法。([Factorio API Docs][1])

## 6.4 合成

```json
{"type": "craft", "recipe": "burner-mining-drill", "count": 1}
```

规则：

* actor 必须有材料。
* recipe 必须已解锁。
* 消耗 crafting ticks。
* 成品进入背包。
* 不允许 instant craft，除非 audit setup mode 显式开启。

Factorio `LuaControl` / `LuaPlayer` 有 `get_craftable_count` 和 `begin_crafting` 这类能力；插件可以在 strict mode 下走原生 crafting，在 relaxed-physical 下自行根据 recipe 消耗材料并按时间结算。([Factorio API Docs][1])

## 6.5 插入/取出物品

```json
{
  "type": "insert_item",
  "target": {"entity_id": "unit:123"},
  "item": "coal",
  "count": 5
}
```

规则：

* actor 背包必须有物品。
* actor 必须在 reach range 内。
* target 必须有合适 inventory / burner inventory / input inventory。
* 插入成功后扣 actor 背包。
* 取出同理，但不能无限读机器内部后瞬间拿走；需要 reach + inventory availability。

Factorio 的 control/inventory 接口支持 `get_main_inventory`、`get_item_count`、`remove_item`、`insert` 这类操作。([Factorio API Docs][2])

## 6.6 设置机器配方

```json
{
  "type": "set_recipe",
  "target": {"entity_id": "unit:asm1"},
  "recipe": "automation-science-pack"
}
```

规则：

* actor 必须在 reach range 内。
* entity 必须是 assembling-machine。
* recipe 必须已解锁。
* 这属于玩家 GUI 操作，可以直接做，不需要材料。

## 6.7 选择研究

```json
{"type": "select_research", "technology": "automation"}
```

规则：

* 只能选择 force 可研究的 tech。
* 不直接把科技设成 researched，除非它是 0-cost bootstrap tech，或者 Factorio 原生选择后自然完成。
* 有 science pack 的研究必须靠 lab 消耗 science pack 自然推进。

这能避免 candidate 再次靠 “我发现科技状态” 消耗十几轮，却没真正推进任务。

## 6.8 等待

```json
{"type": "wait_ticks", "ticks": 3600}
```

```json
{
  "type": "wait_until",
  "condition": {"type": "item_count", "item": "automation-science-pack", "gte": 10},
  "max_ticks": 7200
}
```

这是必须有的动作。最近 audit 失败的根因之一就是世界没有推进，最终 `game_tick=0`、`red_science_pack=0`。

同时，`factorio_server` capability 必须保证服务器不因 no players 而暂停。实测
Factorio headless 即使写入 `auto_pause=false`，运行时仍可能保持
`game.tick_paused=true`，所以 setup 阶段需要通过 RCON 执行
`/silent-command game.tick_paused = false`，再读取两次 `game.tick` 确认世界
确实推进；只有这个检查通过后才应发出 `factorio.ready`。这个约束属于
server capability，不应让 worker 自己猜测或补救。

使用长期运行的普通 Pasloe/Trenni 服务做 smoke 或演化验证时，还要把
Pasloe 历史事件当作测试输入的一部分。旧的 observation/analyzer 事件会计入
bundle observation threshold，可能在验证任务完成后自动触发 optimizer /
implementer 链路，污染“这次启动是否干净”的判断。需要干净窗口时，先用
`./scripts/deploy-quadlet.sh --clear-pasloe` 重启普通服务，或改用隔离的
`scripts/smoke-factorio.sh`。

---

# 7. Plugin 目录设计

建议 factorio-bundle 里新增：

```text
factorio-bundle/
  mods/
    yoitsu_actor/
      info.json
      control.lua
      yoitsu/
        codec.lua
        dispatch.lua
        actors.lua
        scheduler.lua
        read.lua
        validate.lua
        inventory.lua
        placement.lua
        movement.lua
        crafting.lua
        mining.lua
        production.lua
        audit.lua
        plugins/
          bootstrap.lua
          burner_line.lua
          science_line.lua

  tools/
    factorio_script.py

  prompts/
    worker.md

  contexts/
    actor_api.py
    factorio_primitives.py
```

`factorio_server` capability setup 做这些事：

1. 拷贝/打包 `mods/yoitsu_actor` 到 Factorio sidecar mod directory。
2. 启动 Factorio headless。
3. 等 RCON ready。
4. 调 `/yoitsu {"name":"system.ping"}` 验证插件加载。
5. 调 `/yoitsu {"name":"actor.ensure", ...}` 初始化 actor。
6. 返回 `factorio.ready` / `actor.ready` 类事件。

当前 bundle 已经把 Factorio server 放在 capability 里，worker/auditor 拿 `factorio_server`，implementer 拿 `git`，这个 role-capability 边界应该保留。

---

# 8. 插件接口协议

请求：

```json
{
  "v": 1,
  "request_id": "uuid",
  "script": "actor.submit",
  "actor_id": "worker",
  "args": {},
  "options": {
    "max_response_bytes": 20000,
    "dry_run": false
  }
}
```

响应：

```json
{
  "v": 1,
  "request_id": "uuid",
  "ok": true,
  "tick": 12345,
  "result": {},
  "warnings": [],
  "events": []
}
```

错误：

```json
{
  "ok": false,
  "kind": "precondition_failed",
  "error": {
    "code": "missing_inventory",
    "message": "actor has 0 burner-mining-drill",
    "details": {
      "required": {"burner-mining-drill": 1},
      "available": 0
    }
  }
}
```

错误类型建议固定：

```text
argument_error
unknown_script
precondition_failed
blocked
timeout
runtime_error
```

这可以直接映射到当前 `agent.tool.result.data.kind`，避免新增核心事件契约。当前事件体系已经要求 tool result 有稳定 `kind`。

---

# 9. 插件系统：动作 primitive 和 domain plugin 分开

你提到“可能还需要一种游戏插件的设计”，我建议分两级。

## 9.1 Core actor plugin

核心只提供物理规则：

```text
movement
inventory
placement
mining
crafting
entity_interaction
wait
query
```

这些永远不包含 “建红瓶生产线” 这种业务目标。

## 9.2 Domain plugin

domain plugin 提供可复用流程，但仍然调用 ActorAction：

```text
plugins.bootstrap.find_start_area
plugins.bootstrap.plan_burner_mining_pair
plugins.bootstrap.build_wooden_chest_smoke
plugins.science.plan_minimal_red_science
plugins.science.build_minimal_red_science
plugins.production.wait_for_output
```

例如：

```json
{
  "script": "plugin.science.build_minimal_red_science",
  "args": {
    "target": {"item": "automation-science-pack", "count": 10},
    "style": "burner_bootstrap"
  }
}
```

这个 plugin 不直接 `create_entity`，而是生成：

```text
move_to
craft
place_entity
insert_item
set_recipe
wait_until
```

这样你既可以给 agent 高层脚本，又保留玩家式约束。

---

# 10. Worker prompt 应该变成“强流程 prompt”

worker 不应该再探索 Factorio 怎么运行。新的 worker prompt 应该像这样：

```text
你只能使用 factorio_script。

你可以自由读取世界状态，但所有写入必须通过 actor.submit。

禁止：
- raw RCON
- /c Lua
- require(...)
- 直接创建实体
- 直接修改 force/technology/inventory
- 假设实体能执行玩家动作

默认流程：
1. read.actor_state
2. read.world_summary
3. read.recipes / read.technologies
4. actor.submit 一个短 action batch
5. actor.wait 到 batch 完成
6. read.production 或 read.audit_metrics
7. 根据结果继续
```

对于 `bootstrap-base`，prompt 不该让模型自由规划 500 red science。应该给固定骨架：

```text
目标：在固定 bootstrap save 中生产 automation science。

必须按顺序：
1. 确认 actor、背包、科技状态。
2. 如果需要，select_research 零成本 bootstrap tech。
3. 使用 plugin.science.plan_minimal_red_science 生成计划。
4. 提交计划。
5. wait_until automation-science-pack >= N 或 max_ticks 到达。
6. 读取 audit_metrics。
```

最近 long run 里 12 个 worker 已经能跑通大部分基础设施，但 audit 仍然是语义失败，说明接下来不该继续让 worker 自由探索，而是要收紧成“动作受限 + 流程强引导”。

---

# 11. Audit case 也要重排阶梯

当前 `bootstrap-smoke` 已经过了：至少放一个 wooden chest，`must_complete=true`。

`bootstrap-base` 直接要求 500 red science 太大。建议改成四级：

```text
bootstrap-smoke
  要求：放置 1 个 wooden chest
  目的：验证 save/artifact/plugin/action plumbing

bootstrap-burner-line
  要求：产出 >= 10 iron-plate
  目的：验证 mining + fuel + wait_until

bootstrap-craft-line
  要求：产出 >= 1 assembling-machine-1 或关键中间件
  目的：验证 craft + inventory + recipe

bootstrap-science-small
  要求：产出 >= 5 automation-science-pack
  目的：验证完整红瓶链路

bootstrap-base
  要求：产出 >= 500 automation-science-pack
  目的：长期目标，不作为近期 promotion gate
```

这样每次 audit 才有可解释差异，否则 baseline/candidate 都是 0，无法判断谁变好。最近报告中 baseline 和 candidate 在 `bootstrap-base` 都是 `game_tick=0`、`red_science_pack=0`，audit 区分度为 0。

---

# 12. 约束强度：三种模式

我建议插件支持三种模式，但 worker 默认只用第二种。

## Mode A：strict_player

用于有人类玩家在线或测试 GUI 行为时。

* 依赖真实 `LuaPlayer`。
* 使用 cursor、`build_from_cursor`、`begin_crafting`、`mine_entity`。
* 最接近真实玩家。
* 缺点：headless/RCON 下不稳定。

## Mode B：relaxed_physical

默认模式。

* actor 是插件维护的逻辑玩家。
* 可有 character entity 作位置载体。
* 写动作必须：

  * 花时间移动
  * 检查距离
  * 检查背包
  * 检查碰撞
  * 扣物品
  * 等待生产
* 放置时可“直接从背包放置”，不强制建模手上 cursor。
* 不允许凭空造物，不允许瞬移收益，不允许跳过生产时间。

这是你想要的“不是违反物理规律太狠，可以适当放宽”。

## Mode C：scenario_setup

只给 audit setup / fixture 用。

* 可以创建初始资源、初始箱子、初始物品。
* 禁止 worker 使用。
* 所有使用必须标记在 audit report 或 task_env_ref 中。

---

# 13. 关键实现细节

## 13.1 Entity reference

不要让 agent 记 LuaObject。统一返回 EntityRef：

```json
{
  "entity_id": "unit:123456",
  "unit_number": 123456,
  "name": "burner-mining-drill",
  "type": "mining-drill",
  "force": "player",
  "surface": "nauvis",
  "position": {"x": 12, "y": 5}
}
```

没有 unit_number 的资源可以用：

```text
resource:<name>:<surface>:<x>:<y>
```

每次写动作执行前重新 resolve，防止实体已消失。

## 13.2 Inventory authority

优先使用 character inventory；如果没有 character，就使用插件 virtual inventory。

但无论哪种，API 表现一致：

```json
"inventory": {
  "iron-plate": 12,
  "coal": 5,
  "burner-mining-drill": 1
}
```

写动作永远通过 inventory service 扣减/增加。

## 13.3 Reservation

actor.submit 时先做 reservation：

```lua
reserved_items[item] += count
```

这样 batch 内不会出现：

```text
place drill A uses the only drill
place drill B also thinks it has the same drill
```

## 13.4 Dry run

每个 write script 支持：

```json
{"dry_run": true}
```

返回：

```json
{
  "ok": true,
  "would_cost": {"ticks": 480, "items": {"coal": 5}},
  "would_fail_at": null
}
```

这能让 agent 规划，但不能修改世界。

## 13.5 Action batch 不要太大

每个 batch 限制：

```text
max_actions: 50
max_ticks: 18000
max_entities_created: 100
max_inventory_mutations: 200
```

超限就要求 agent 拆批。

---

# 14. 对现有 factorio-bundle 的具体改造

## 删除/降级

```text
tools/factorio_rcon.py
```

不要给 worker 暴露 raw RCON。保留在内部调试或 capability health check。

## 新增

```text
tools/factorio_script.py
mods/yoitsu_actor/**
contexts/actor_api.py
prompts/worker.md 强约束改写
audit/bootstrap-burner-line/**
audit/bootstrap-science-small/**
```

## 修改 factorio_server capability

setup：

```text
1. 准备 save
2. 安装 yoitsu_actor mod
3. 启动 Factorio sidecar
4. 等 RCON ready
5. /yoitsu system.ping
6. /yoitsu actor.ensure
7. emit ready
```

finalize：

```text
1. /yoitsu read.audit_metrics
2. 保存 final save
3. 上传 final_save_ref
4. 停 sidecar
```

## 修改 role

worker tools：

```python
tools=["factorio_script"]
context_sections=["actor_api", "task_environment", "script_catalog"]
```

auditor tools：

```python
tools=["factorio_script"]
```

optimizer/implementer 不拿 Factorio sidecar。

---

# 15. “一步到位”的最小接口清单

第一版就把接口定完整，但实现可以分批。

```text
system.ping
system.version
system.capabilities

actor.ensure
actor.state
actor.submit
actor.status
actor.wait
actor.cancel
actor.reset

read.world_summary
read.entities
read.entity
read.resources
read.inventory
read.recipes
read.technologies
read.production
read.audit_metrics

action.move_to
action.place_entity
action.mine_entity
action.craft
action.insert_item
action.remove_item
action.set_recipe
action.select_research
action.wait_ticks
action.wait_until

plugin.bootstrap.place_wooden_chest
plugin.bootstrap.build_burner_iron_line
plugin.science.plan_red_science_small
plugin.science.build_red_science_small
```

注意：`action.*` 不一定直接暴露给 agent 调；它们可以作为 `actor.submit` 的 action type。`plugin.*` 是脚本，可以生成并提交 action plan。

---

# 16. 一个完整调用示例

agent 第一步：

```json
{
  "name": "read.world_summary",
  "args": {"radius": 64}
}
```

返回：

```json
{
  "actor": {
    "position": {"x": 0, "y": 0},
    "inventory": {
      "wood": 8,
      "stone-furnace": 1,
      "burner-mining-drill": 1,
      "coal": 10
    }
  },
  "resources": {
    "iron-ore": [{"position": {"x": 12, "y": 4}, "amount": 1000}],
    "coal": [{"position": {"x": -8, "y": 3}, "amount": 800}]
  }
}
```

agent 第二步：

```json
{
  "name": "plugin.bootstrap.build_burner_iron_line",
  "args": {
    "iron_patch": {"x": 12, "y": 4},
    "fuel_item": "coal",
    "target_plates": 10
  }
}
```

plugin 生成 action plan：

```json
{
  "actions": [
    {"type": "move_to", "position": {"x": 12, "y": 4}},
    {"type": "place_entity", "item": "burner-mining-drill", "position": {"x": 12, "y": 4}, "direction": "east"},
    {"type": "insert_item", "target": {"last_created": 1}, "item": "coal", "count": 5},
    {"type": "place_entity", "item": "stone-furnace", "position": {"x": 14, "y": 4}},
    {"type": "insert_item", "target": {"last_created": 1}, "item": "coal", "count": 5},
    {"type": "wait_until", "condition": {"type": "inventory_or_entity_output", "item": "iron-plate", "gte": 10}, "max_ticks": 7200}
  ]
}
```

agent 第三步：

```json
{
  "name": "actor.wait",
  "args": {"action_batch_id": "batch-123", "max_ticks": 7200}
}
```

---

# 17. 这会如何解决当前最头疼的问题

| 当前问题                        | 新设计里的解决                                               |
| --------------------------- | ----------------------------------------------------- |
| player/entity 混淆            | actor 是独立概念；player 和 character 都只是可选后端                |
| 玩家能做但实体不能做                  | actor runtime 实现玩家式动作，不要求普通 entity 执行玩家 API           |
| raw RCON Lua 易错             | worker 不再看到 raw RCON                                  |
| 多行 `/c` 失败                  | 所有 Lua 固化在 mod/control.lua，不走多行 RCON                  |
| `require` bundle scripts 失败 | mod 内 require 自己的 Lua 文件；RCON 只调用 command/interface   |
| 背包约束缺失                      | 所有写动作先检查/预留/扣背包                                       |
| 世界不推进                       | `wait_ticks`/`wait_until` + server no-player pause 修复 |
| audit 全是 0                  | 分级 audit + actor action log，能看到失败在哪一层                 |
| agent 花太多轮探索环境              | read scripts 和 domain plugin 直接给语义信息                  |

---

# 18. 我会定的最终原则

**读世界可以像上帝，写世界必须像玩家。**

具体就是：

```text
Read:
  可以扫地图、查实体、查配方、查科技、查统计。

Write:
  只能通过 actor action queue。
  必须有位置。
  必须有时间成本。
  必须有背包物品。
  必须有距离限制。
  必须尊重碰撞和实体能力。
  可以适度简化 cursor / hand。
```

这套设计比“让 agent 直接写 Lua”稳得多，也比“完全模拟真实玩家输入”更实际。它会把 factorio-bundle 从一个开放 RCON 沙盒，收缩成一个可审计、可演化、可比较的任务宇宙。

[1]: https://lua-api.factorio.com/1.1.110/classes/LuaPlayer.html "LuaPlayer - Runtime Docs | Factorio"
[2]: https://lua-api.factorio.com/1.1.110/classes/LuaControl.html "LuaControl - Runtime Docs | Factorio"
[3]: https://lua-api.factorio.com/1.1.110/classes/LuaRemote.html "LuaRemote - Runtime Docs | Factorio"
[4]: https://lua-api.factorio.com/1.1.110/classes/LuaSurface.html "LuaSurface - Runtime Docs | Factorio"
[5]: https://lua-api.factorio.com/1.1.110/ "API Docs | Factorio"

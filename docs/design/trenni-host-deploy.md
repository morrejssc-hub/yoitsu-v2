# Trenni 宿主机部署手册

**状态**: Active
**替代**: `deploy/quadlet/yoitsu-v2-trenni.container`（已 deprecated）
**原因**: Trenni 部署在容器内时，管理 Job Pod 需要挂载宿主机 `podman.sock`（Podman-in-Podman），在 rootless 环境下会导致 SELinux 阻断、UID 映射不可靠、fuse-overlayfs 退化等问题。直接在宿主机运行消除了这一根因。

---

## 前提条件

| 项目 | 说明 |
|------|------|
| Python 3.11+ | 宿主机上需要有 Python |
| uv | 包管理器，用于安装 Trenni |
| Podman (rootless) | 宿主机上需要 Podman，提供用户级 socket |
| Pasloe 服务 | Trenni 依赖 Pasloe，确保其已在运行 |

---

## 1. 启用 Podman 用户 Socket

```bash
systemctl --user enable --now podman.socket
# 验证 socket 存在
ls -la /run/user/$(id -u)/podman/podman.sock
```

---

## 2. 安装 Trenni

```bash
# 创建专用 venv
uv venv ~/.local/share/yoitsu-v2/venv

# 安装 (在 yoitsu-v2 仓库根目录下执行)
uv pip install --python ~/.local/share/yoitsu-v2/venv/bin/python \
    ./contracts \
    ./trenni

# 验证
~/.local/share/yoitsu-v2/venv/bin/trenni --help 2>&1 | head -5 || true
```

---

## 3. 配置环境变量

```bash
mkdir -p ~/.config/yoitsu-v2

# 从模板复制
cp deploy/systemd/trenni.env.example ~/.config/yoitsu-v2/trenni.env

# 编辑填入真实值
$EDITOR ~/.config/yoitsu-v2/trenni.env
```

关键配置项：

```bash
# Pasloe 地址
TRENNI_PASLOE_URL=http://127.0.0.1:8080

# Pasloe source push keys。Trenni 启动时只读取这些 key，不注册 source。
PASLOE_PUSH_KEY_TRENNI=psk_...
PASLOE_PUSH_KEY_COORDINATOR=psk_...
PASLOE_PUSH_KEY_RUNNER=psk_...

# 用户级 Podman socket（无需 --remote 或 socket mount）
TRENNI_PODMAN_SOCKET=/run/user/1000/podman/podman.sock

# Job Pod 使用的镜像（需预先 build 到本地）
TRENNI_COORDINATOR_IMAGE=localhost/yoitsu-v2-coordinator:dev
TRENNI_AGENT_IMAGE=localhost/yoitsu-v2-runner:dev

# LLM / Git 凭据
OPENAI_API_KEY=sk-...
GIT_TOKEN=ghp_...
```

> [!NOTE]
> `TRENNI_PODMAN_SOCKET` 为空时，`PodmanCliRuntime` 直接调用本地 `podman` 命令（无 `--remote`）。若 Podman socket UID 与当前用户匹配（同一 user session），留空也可以正常工作。

### 3.1 预注册 Pasloe 内部 sources

Trenni 运行时不持有 `PASLOE_SOURCE_REGISTRATION_KEY`。首次部署或需要轮转 key 时，由运维侧用 Pasloe registration key 预注册内部 sources，把返回的 push key 写入 `~/.config/yoitsu-v2/trenni.env`：

```bash
PASLOE_URL=http://127.0.0.1:8080
REGISTRATION_KEY="$(sed -n 's/^PASLOE_SOURCE_REGISTRATION_KEY=//p' \
  ~/.config/containers/systemd/yoitsu-v2/pasloe.env | tail -n 1)"

curl -fsS -X POST "$PASLOE_URL/sources" \
  -H "Authorization: Bearer $REGISTRATION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"source_id":"trenni","metadata":{"component":"trenni"},"allowed_event_types":[],"allowed_type_prefixes":["trenni.","supervisor.","orchestrator."]}'

curl -fsS -X POST "$PASLOE_URL/sources" \
  -H "Authorization: Bearer $REGISTRATION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"source_id":"coordinator","metadata":{"component":"coordinator"},"allowed_event_types":[],"allowed_type_prefixes":["coordinator."]}'

curl -fsS -X POST "$PASLOE_URL/sources" \
  -H "Authorization: Bearer $REGISTRATION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"source_id":"runner","metadata":{"component":"runner"},"allowed_event_types":[],"allowed_type_prefixes":["agent."]}'
```

每个响应只会返回一次明文 `push_key`。写入 `PASLOE_PUSH_KEY_TRENNI`、`PASLOE_PUSH_KEY_COORDINATOR`、`PASLOE_PUSH_KEY_RUNNER` 后，确保 `trenni.env` 不包含 `PASLOE_SOURCE_REGISTRATION_KEY`。再次注册同一 source 会轮转 key，旧 key 会失效。

启动时 Trenni 的顺序是：读取 push keys → 写 `trenni.control_plane.started`；恢复 checkpoint（没有 checkpoint 就视为全新空状态）；写本次 checkpoint；再写 `trenni.control_plane.inited` 并进入 tick loop。

---

## 4. 安装并启动 systemd User Service

```bash
# 安装 service 文件
mkdir -p ~/.config/systemd/user
cp deploy/systemd/yoitsu-v2-trenni.service ~/.config/systemd/user/

# 重载 systemd
systemctl --user daemon-reload

# 启动（一次性）
systemctl --user start yoitsu-v2-trenni

# 开机自动启动
systemctl --user enable yoitsu-v2-trenni

# 查看状态
systemctl --user status yoitsu-v2-trenni

# 查看日志
journalctl --user -u yoitsu-v2-trenni -f
```

---

## 5. 验证

```bash
# Container API 健康检查
curl http://127.0.0.1:9090/health
# 预期: {"status":"ok"}

# 提交一个冒烟测试
# (替换为实际的 bundle URL 和 Pasloe 地址)
curl -X POST http://127.0.0.1:8080/api/trigger \
  -H 'Content-Type: application/json' \
  -d '{"goal":"test","bundle_url":"git@github.com:org/bundle.git","role":"worker"}'

# 观察 Trenni 日志和 Podman Pod 创建
journalctl --user -u yoitsu-v2-trenni -f &
watch podman pod ls
```

---

## 6. 镜像构建

Job Pod 的容器镜像仍然用 Podman 构建，但 Trenni 自身不再需要 Dockerfile：

```bash
# Coordinator 镜像
podman build -t localhost/yoitsu-v2-coordinator:dev -f coordinator/Dockerfile .

# Runner (Agent) 镜像
podman build -t localhost/yoitsu-v2-runner:dev -f runner/Dockerfile .
```

Trenni 镜像（`trenni/Dockerfile`）已废弃，但暂时保留供参考。

---

## 7. 与旧容器部署的区别

| 项目 | 旧容器部署 | 新宿主机部署 |
|------|-----------|-------------|
| Trenni 运行方式 | `podman container`（quadlet） | systemd user service |
| Podman 访问 | socket mount + `--remote` | 直接调用本地 podman |
| SELinux 设置 | `--security-opt label=disable` 必须 | 无需特殊设置 |
| userns 配置 | `--userns keep-id` | 无需 |
| fuse-overlayfs | 退化到 vfs | 正常运行 |
| 配置文件位置 | `~/.config/containers/systemd/yoitsu-v2/` | `~/.config/yoitsu-v2/` |

---

## 8. 回滚

如需临时回退到容器部署：

```bash
systemctl --user stop yoitsu-v2-trenni
systemctl --user disable yoitsu-v2-trenni

# 重新启用 quadlet（注意：quadlet 版本已标记 deprecated，仅应急使用）
cp deploy/quadlet/yoitsu-v2-trenni.container ~/.config/containers/systemd/yoitsu-v2/
systemctl --user daemon-reload
systemctl --user start yoitsu-v2-trenni
```

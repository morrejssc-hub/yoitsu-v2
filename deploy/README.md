# Deploy — Deployment Files

本目录包含部署相关的 service 文件和 env 模板。

- `systemd/` — Trenni 宿主机部署（当前推荐）。见 `../docs/design/trenni-host-deploy.md`
- `quadlet/` — Pasloe + PostgreSQL quadlet 单元（仍可用）

> 旧版 Trenni quadlet 配置已废弃，不再推荐使用。

## 快速部署 Pasloe + PostgreSQL

```bash
# 1. 构建 Pasloe 镜像（从仓库根目录）
podman build -f pasloe/Dockerfile -t localhost/yoitsu-v2-pasloe:dev .

# 2. 安装 env 文件和 quadlet 单元
mkdir -p ~/.config/containers/systemd/yoitsu-v2
cp deploy/quadlet/*.env.example ~/.config/containers/systemd/yoitsu-v2/
cp deploy/quadlet/*.{container,pod,volume} ~/.config/containers/systemd/yoitsu-v2/
systemctl --user daemon-reload

# 3. 启动
systemctl --user start yoitsu-v2.pod

# 4. 验证
curl http://127.0.0.1:8080/health
```

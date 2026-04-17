# Deploy — Podman Quadlet

Rootless Podman quadlet units for yoitsu-v2. Runs PostgreSQL + Pasloe as a pod under systemd user session.

## Setup

### 1. Build the Pasloe image

From the repo root:

```bash
podman build -f pasloe/Dockerfile -t localhost/yoitsu-v2-pasloe:dev .
```

### 2. Install env files

```bash
mkdir -p ~/.config/containers/systemd/yoitsu-v2

cp deploy/quadlet/postgres.env.example ~/.config/containers/systemd/yoitsu-v2/postgres.env
cp deploy/quadlet/pasloe.env.example   ~/.config/containers/systemd/yoitsu-v2/pasloe.env

# Edit passwords if needed
$EDITOR ~/.config/containers/systemd/yoitsu-v2/postgres.env
```

### 3. Install quadlet units

```bash
cp deploy/quadlet/*.container ~/.config/containers/systemd/yoitsu-v2/
cp deploy/quadlet/*.pod       ~/.config/containers/systemd/yoitsu-v2/
cp deploy/quadlet/*.volume    ~/.config/containers/systemd/yoitsu-v2/

systemctl --user daemon-reload
```

### 4. Start

```bash
systemctl --user start yoitsu-v2.pod
```

Check status:

```bash
systemctl --user status yoitsu-v2-postgres.service
systemctl --user status yoitsu-v2-pasloe.service
curl http://127.0.0.1:8080/health
```

### 5. Run the runner

Copy the example runner env file and edit as needed:

```bash
cp deploy/quadlet/runner.env.example .env
$EDITOR .env   # set OPENAI_API_KEY, RUNNER_LLM_API_BASE, RUNNER_PASLOE_URL, etc.
```

Then run a job (`.env` is loaded automatically from the working directory):

```bash
uv run python -m runner \
  --bundle ./smoke-bundle \
  --role worker \
  --goal "your goal here"
```

Or pass config explicitly without `.env`:

```bash
OPENAI_BASE_URL=https://api.openai.com/v1 \
OPENAI_API_KEY=sk-... \
uv run python -m runner --bundle ./smoke-bundle --role worker --goal "..."
```

## Stop

```bash
systemctl --user stop yoitsu-v2.pod
```

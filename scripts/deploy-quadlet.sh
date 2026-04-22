#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
config_dir="${HOME}/.config/containers/systemd/yoitsu-v2"
app_config_dir="${HOME}/.config/yoitsu-v2"
legacy_config_dir="${HOME}/.config/containers/systemd/yoitsu"
clear_pasloe=0
trenni_port=""

usage() {
  cat <<'EOF'
Usage: ./scripts/deploy-quadlet.sh [--clear-pasloe]

Installs the yoitsu-v2 stack in a hybrid architecture:
- Pasloe & Postgres: Podman Quadlets
- Trenni: Host-native systemd user service (to avoid Podman-in-Podman issues)

Uses 'uv' for Trenni installation and local venv setup.
EOF
}

log() {
  printf '==> %s\n' "$*" >&2
}

read_env_value() {
  local file="$1"
  local key="$2"

  if [[ ! -f "$file" ]]; then
    return 1
  fi

  sed -n "s/^${key}=//p" "$file" | tail -n 1
}

append_env_if_present() {
  local file="$1"
  local key="$2"
  local value="${3:-}"

  if [[ -n "$value" ]]; then
    printf '%s=%s\n' "$key" "$value" >>"$file"
  fi
}

upsert_env_line() {
  local file="$1"
  local key="$2"
  local value="$3"

  if grep -q "^${key}=" "$file" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$file"
  else
    printf '%s=%s\n' "$key" "$value" >>"$file"
  fi
}

ensure_env_line() {
  local file="$1"
  local key="$2"
  local value="$3"

  if ! grep -q "^${key}=" "$file" 2>/dev/null; then
    printf '%s=%s\n' "$key" "$value" >>"$file"
  fi
}

install_quadlet_units() {
  log "Installing yoitsu-v2 Quadlet units (excluding Trenni) into ${config_dir}"
  mkdir -p "$config_dir"
  # Copy remaining quadlet definitions (Pasloe, Postgres, Pod, Volumes)
  find "$repo_root/deploy/quadlet" -maxdepth 1 -type f \
    \( -name "*.pod" -o -name "*.volume" -o -name "*.container" \) \
    -exec cp {} "$config_dir/" \;
}

install_host_units() {
  local systemd_user_dir="${HOME}/.config/systemd/user"
  log "Installing Trenni host systemd service into ${systemd_user_dir}"
  mkdir -p "$systemd_user_dir"
  cp "$repo_root"/deploy/systemd/yoitsu-v2-trenni.service "$systemd_user_dir"/
}

ensure_trenni_venv() {
  local venv_dir="${HOME}/.local/share/yoitsu-v2/venv"
  if [[ -d "$venv_dir" ]]; then
    log "Trenni venv already exists at ${venv_dir}"
    return 0
  fi

  log "Creating Trenni venv and installing packages using 'uv'..."
  if ! command -v uv &>/dev/null; then
    log "Error: 'uv' not found in PATH. Please install it first."
    exit 1
  fi

  mkdir -p "$(dirname "$venv_dir")"
  uv venv "$venv_dir"
  uv pip install --python "$venv_dir/bin/python" \
    "$repo_root/contracts" \
    "$repo_root/trenni"
}

ensure_podman_socket_dropin() {
  local dropin_dir="${HOME}/.config/systemd/user/podman.socket.d"
  local dropin="${dropin_dir}/socket-permissions.conf"

  if [[ -f "$dropin" ]]; then
    return 0
  fi

  log "Creating podman.socket drop-in for world-readable socket (SELinux workaround)"
  mkdir -p "$dropin_dir"
  cat >"$dropin" <<'EOF'
[Socket]
SocketMode=0666
EOF
}

restart_podman_socket() {
  log "Restarting podman.socket to apply socket-permissions drop-in"
  systemctl --user stop podman.socket >/dev/null 2>&1 || true
  systemctl --user daemon-reload
  systemctl --user start podman.socket
}

ensure_postgres_env() {
  local dst="${config_dir}/postgres.env"

  if [[ ! -f "$dst" ]]; then
    log "Seeding postgres.env"
    cp "$repo_root"/deploy/quadlet/postgres.env.example "$dst"
  fi
}

ensure_pasloe_env() {
  local dst="${config_dir}/pasloe.env"

  if [[ ! -f "$dst" ]]; then
    log "Seeding pasloe.env"
    cp "$repo_root"/deploy/quadlet/pasloe.env.example "$dst"
  fi
}

port_available() {
  local port="$1"
  python3 - "$port" <<'PY'
import socket
import sys

sock = socket.socket()
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    sock.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
else:
    sock.close()
    sys.exit(0)
PY
}

pick_trenni_port() {
  local candidate
  log "Checking port availability for Trenni API..."

  for candidate in 9090 8100 9100; do
    if port_available "$candidate"; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done

  printf 'Could not find a free local port for Trenni\n' >&2
  exit 1
}

ensure_trenni_env() {
  local port="$1"
  local dst_dir="${app_config_dir}"
  local dst="${dst_dir}/trenni.env"
  local legacy_env="${legacy_config_dir}/trenni.env"
  local git_token=""

  mkdir -p "$dst_dir"

  if [[ ! -f "$dst" ]]; then
    log "Seeding ${dst}"
    : >"$dst"
  fi

  ensure_env_line "$dst" "TRENNI_PASLOE_URL" "http://127.0.0.1:8080"
  upsert_env_line "$dst" "TRENNI_PODMAN_SOCKET" "/run/user/$(id -u)/podman/podman.sock"
  ensure_env_line "$dst" "TRENNI_COORDINATOR_IMAGE" "localhost/yoitsu-v2-coordinator:dev"
  ensure_env_line "$dst" "TRENNI_AGENT_IMAGE" "localhost/yoitsu-v2-runner:dev"
  upsert_env_line "$dst" "TRENNI_API_PORT" "$port"
  ensure_env_line "$dst" "TRENNI_POLL_INTERVAL_SECONDS" "2.0"
  ensure_env_line "$dst" "TRENNI_SUPERVISOR_BACKFILL_SECONDS" "30.0"

  local openai_api_key
  local openai_base_url
  local runner_llm_model

  openai_api_key="$(read_env_value "$legacy_env" "OPENAI_API_KEY" || true)"
  openai_base_url="$(read_env_value "$legacy_env" "OPENAI_BASE_URL" || true)"
  runner_llm_model="$(read_env_value "$legacy_env" "RUNNER_LLM_MODEL" || true)"

  if [[ -n "$openai_api_key" ]]; then
    upsert_env_line "$dst" "OPENAI_API_KEY" "$openai_api_key"
  fi
  if [[ -n "$openai_base_url" ]]; then
    upsert_env_line "$dst" "OPENAI_BASE_URL" "$openai_base_url"
  fi
  if [[ -n "$runner_llm_model" ]]; then
    upsert_env_line "$dst" "RUNNER_LLM_MODEL" "$runner_llm_model"
  fi

  git_token="$(read_env_value "$legacy_env" "GIT_TOKEN" || true)"
  if [[ -z "$git_token" ]]; then
    git_token="$(read_env_value "$legacy_env" "GITHUB_TOKEN" || true)"
  fi
  if [[ -n "$git_token" ]]; then
    upsert_env_line "$dst" "GIT_TOKEN" "$git_token"
  fi
}

stop_existing_units() {
  log "Stopping existing yoitsu-v2 services (including old containers)"
  systemctl --user stop \
    yoitsu-v2-trenni.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pod.service >/dev/null 2>&1 || true
}

remove_manual_runtime() {
  log "Removing manual yoitsu-v2 containers and pods if present"
  podman rm -f -v yoitsu-v2-trenni yoitsu-v2-pasloe yoitsu-v2-postgres pasloe-postgres >/dev/null 2>&1 || true
  podman pod rm -f yoitsu-v2 >/dev/null 2>&1 || true
}

clear_pasloe_state() {
  if [[ "$clear_pasloe" -ne 1 ]]; then
    return 0
  fi

  log "Removing yoitsu-v2-postgres-data volume"
  podman volume rm -f yoitsu-v2-postgres-data >/dev/null 2>&1 || true
}

reload_systemd() {
  log "Reloading user systemd units"
  systemctl --user daemon-reload
  systemctl --user reset-failed \
    podman.socket \
    yoitsu-v2-pod.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-trenni.service >/dev/null 2>&1 || true
}

start_stack() {
  log "Starting yoitsu-v2 pod units and native Trenni service"
  systemctl --user start yoitsu-v2-pod.service yoitsu-v2-trenni.service
}

wait_for_http() {
  local name="$1"
  local url="$2"
  local timeout_seconds="$3"
  local deadline=$((SECONDS + timeout_seconds))
  local body=""

  while true; do
    body="$(curl -fsS "$url" 2>/dev/null || true)"
    if [[ "$body" == *'"status":"ok"'* ]]; then
      return 0
    fi
    if (( SECONDS >= deadline )); then
      printf 'Timed out waiting for %s at %s\n' "$name" "$url" >&2
      return 1
    fi
    sleep 2
  done
}

show_status() {
  log "Service status (Hybrid: Podman + Native)"
  systemctl --user --no-pager --full status \
    yoitsu-v2-pod.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-trenni.service
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --clear-pasloe)
      clear_pasloe=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown argument: %s\n\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

install_quadlet_units
install_host_units
ensure_trenni_venv
ensure_podman_socket_dropin
ensure_postgres_env
ensure_pasloe_env
stop_existing_units
remove_manual_runtime
restart_podman_socket
trenni_port="$(pick_trenni_port)"
log "Using Trenni API port ${trenni_port}"
ensure_trenni_env "$trenni_port"
reload_systemd
clear_pasloe_state
start_stack
wait_for_http "Pasloe" "http://127.0.0.1:8080/health" 120
wait_for_http "Trenni" "http://127.0.0.1:${trenni_port}/health" 120
show_status

#!/usr/bin/env bash
set -euo pipefail

script_path="${BASH_SOURCE[0]:-$0}"
repo_root="$(cd "$(dirname "$script_path")/.." && pwd)"
config_dir="${HOME}/.config/containers/systemd/yoitsu-v2"
app_config_dir="${HOME}/.config/yoitsu-v2"
legacy_config_dir="${HOME}/.config/containers/systemd/yoitsu"
clear_pasloe=0
rebuild_images=0
trenni_port=""

usage() {
  cat <<'EOF'
Usage: ./scripts/deploy-quadlet.sh [--clear-pasloe] [--rebuild-images] [--reset]

Installs the yoitsu-v2 stack in a hybrid architecture:
- Pasloe & Postgres: Podman Quadlets
- Trenni: Host-native systemd user service (to avoid Podman-in-Podman issues)

The script is intentionally a full local redeploy helper: it stops old
yoitsu/yoitsu-v2 services, removes project-scoped runtime containers/pods that
may hold ports, then starts a fresh stack.

Options:
  --clear-pasloe    Remove the yoitsu-v2 Postgres volume before startup.
  --rebuild-images  Rebuild dev container images before startup.
  --reset           Equivalent to --clear-pasloe --rebuild-images.

Uses 'uv' for Trenni installation and local venv setup. If repo .env exists,
selected runtime settings such as S3 credentials are copied into Trenni's host
EnvironmentFile so Coordinator pods inherit them.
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

read_first_env_value() {
  local key="$1"
  shift
  local file
  local value

  for file in "$@"; do
    value="$(read_env_value "$file" "$key" || true)"
    if [[ -n "$value" ]]; then
      printf '%s\n' "$value"
      return 0
    fi
  done

  return 1
}

upsert_env_line() {
  local file="$1"
  local key="$2"
  local value="$3"
  local tmp

  tmp="$(mktemp)"
  if [[ -f "$file" ]]; then
    awk -v key="$key" -v value="$value" '
      BEGIN { written = 0 }
      $0 ~ "^" key "=" {
        print key "=" value
        written = 1
        next
      }
      { print }
      END {
        if (!written) {
          print key "=" value
        }
      }
    ' "$file" >"$tmp"
  else
    printf '%s=%s\n' "$key" "$value" >"$tmp"
  fi
  mv "$tmp" "$file"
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
  if ! command -v uv &>/dev/null; then
    log "Error: 'uv' not found in PATH. Please install it first."
    exit 1
  fi

  if [[ ! -d "$venv_dir" ]]; then
    log "Creating Trenni venv using 'uv'..."
    mkdir -p "$(dirname "$venv_dir")"
    uv venv "$venv_dir"
  fi

  log "Syncing Trenni venv packages from current checkout"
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

  ensure_env_line "$dst" "PASLOE_SOURCE_REGISTRATION_KEY" "change-me-registration-key"
  ensure_env_line "$dst" "PASLOE_SOURCE_KEY_SECRET" "change-me-source-key-secret"
  ensure_env_line "$dst" "PASLOE_BOOTSTRAP_PUSH_KEY" "change-me-internal-push-key"
}

ensure_ingress_env() {
  local dst="${config_dir}/ingress.env"
  local local_env="${repo_root}/.env"
  local value

  if [[ ! -f "$dst" ]]; then
    log "Seeding ingress.env"
    cp "$repo_root"/deploy/quadlet/ingress.env.example "$dst"
  fi

  ensure_env_line "$dst" "PASLOE_URL" "http://127.0.0.1:8080"

  value="$(read_first_env_value \
    "PASLOE_SOURCE_REGISTRATION_KEY" "$dst" "$local_env" "${config_dir}/pasloe.env" || true)"
  if [[ -n "$value" ]]; then
    upsert_env_line "$dst" "PASLOE_SOURCE_REGISTRATION_KEY" "$value"
  fi

  value="$(read_first_env_value "GITHUB_WEBHOOK_SECRET" "$dst" "$local_env" || true)"
  if [[ -n "$value" ]]; then
    upsert_env_line "$dst" "GITHUB_WEBHOOK_SECRET" "$value"
  fi

  value="$(read_first_env_value "GITHUB_WEBHOOK_ALLOWED_REPO" "$dst" "$local_env" || true)"
  if [[ -n "$value" ]]; then
    upsert_env_line "$dst" "GITHUB_WEBHOOK_ALLOWED_REPO" "$value"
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
  local preferred
  local seen=" "
  log "Checking port availability for Trenni API..."

  preferred="$(read_first_env_value "TRENNI_API_PORT" \
    "$repo_root/.env" "${app_config_dir}/trenni.env" || true)"

  for candidate in ${preferred:-} 9100 8100 9090; do
    if [[ " ${seen} " == *" ${candidate} "* ]]; then
      continue
    fi
    seen="${seen}${candidate} "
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
  local local_env="${repo_root}/.env"
  local legacy_env="${legacy_config_dir}/trenni.env"
  local git_token=""

  mkdir -p "$dst_dir"

  if [[ ! -f "$dst" ]]; then
    log "Seeding ${dst}"
    : >"$dst"
  fi

  ensure_env_line "$dst" "TRENNI_PASLOE_URL" "http://127.0.0.1:8080"
  ensure_env_line "$dst" "PASLOE_SOURCE_ID" "yoitsu-internal"
  upsert_env_line "$dst" "TRENNI_PODMAN_SOCKET" "/run/user/$(id -u)/podman/podman.sock"
  ensure_env_line "$dst" "TRENNI_COORDINATOR_IMAGE" "localhost/yoitsu-v2-coordinator:dev"
  ensure_env_line "$dst" "TRENNI_AGENT_IMAGE" "localhost/yoitsu-v2-runner:dev"
  upsert_env_line "$dst" "TRENNI_API_PORT" "$port"
  ensure_env_line "$dst" "TRENNI_POLL_INTERVAL_SECONDS" "2.0"
  ensure_env_line "$dst" "TRENNI_SUPERVISOR_BACKFILL_SECONDS" "30.0"

  local openai_api_key
  local runner_llm_base
  local runner_llm_model

  openai_api_key="$(read_first_env_value "OPENAI_API_KEY" "$local_env" "$legacy_env" || true)"
  runner_llm_base="$(read_first_env_value "RUNNER_LLM_API_BASE" "$local_env" "$legacy_env" || true)"
  if [[ -z "$runner_llm_base" ]]; then
    runner_llm_base="$(read_first_env_value "OPENAI_BASE_URL" "$local_env" "$legacy_env" || true)"
  fi
  runner_llm_model="$(read_first_env_value "RUNNER_LLM_MODEL" "$local_env" "$legacy_env" || true)"

  if [[ -n "$openai_api_key" ]]; then
    upsert_env_line "$dst" "OPENAI_API_KEY" "$openai_api_key"
  fi
  if [[ -n "$runner_llm_base" ]]; then
    upsert_env_line "$dst" "TRENNI_RUNNER_LLM_BASE" "$runner_llm_base"
  fi
  if [[ -n "$runner_llm_model" ]]; then
    upsert_env_line "$dst" "TRENNI_RUNNER_LLM_MODEL" "$runner_llm_model"
  fi

  git_token="$(read_first_env_value "GIT_TOKEN" "$local_env" "$legacy_env" || true)"
  if [[ -z "$git_token" ]]; then
    git_token="$(read_first_env_value "GITHUB_TOKEN" "$local_env" "$legacy_env" || true)"
  fi
  if [[ -n "$git_token" ]]; then
    upsert_env_line "$dst" "GIT_TOKEN" "$git_token"
  fi

  local key
  local value
  for key in S3_ENDPOINT S3_ACCESS_KEY S3_SECRET_KEY S3_BUCKET S3_REGION; do
    value="$(read_first_env_value "$key" "$local_env" "$legacy_env" || true)"
    if [[ -n "$value" ]]; then
      upsert_env_line "$dst" "$key" "$value"
    fi
  done

  value="$(read_first_env_value \
    "PASLOE_PUSH_KEY" "$dst" "$local_env" "$legacy_env" "${config_dir}/pasloe.env" || true)"
  if [[ -z "$value" ]]; then
    value="$(read_first_env_value "PASLOE_BOOTSTRAP_PUSH_KEY" "${config_dir}/pasloe.env" || true)"
  fi
  if [[ -n "$value" ]]; then
    upsert_env_line "$dst" "PASLOE_PUSH_KEY" "$value"
  else
    ensure_env_line "$dst" "PASLOE_PUSH_KEY" "change-me-internal-push-key"
  fi
}

sync_repo_env() {
  local port="$1"
  local local_env="${repo_root}/.env"

  if [[ ! -f "$local_env" ]]; then
    return 0
  fi

  log "Updating repo .env local service URLs"
  upsert_env_line "$local_env" "PASLOE_URL" "http://127.0.0.1:8080"
  upsert_env_line "$local_env" "TRENNI_URL" "http://127.0.0.1:${port}"
  upsert_env_line "$local_env" "TRENNI_PASLOE_URL" "http://127.0.0.1:8080"
}

stop_existing_units() {
  log "Stopping existing yoitsu/yoitsu-v2 services"
  systemctl --user stop \
    yoitsu-trenni.service \
    yoitsu-pasloe.service \
    yoitsu-postgres.service \
    yoitsu-pod.service \
    yoitsu-v2-ingress.service \
    yoitsu-v2-trenni.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pod.service >/dev/null 2>&1 || true
}

remove_project_runtime() {
  local name

  log "Removing project containers and pods if present"
  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    podman rm -f -v "$name" >/dev/null 2>&1 || true
  done < <(
    podman ps --all --format '{{.Names}}' 2>/dev/null \
      | grep -E '^(yoitsu|yoitsu-v2)(-|$)|^pasloe-postgres$' || true
  )

  while IFS= read -r name; do
    [[ -n "$name" ]] || continue
    podman pod rm -f "$name" >/dev/null 2>&1 || true
  done < <(
    podman pod ps --all --format '{{.Name}}' 2>/dev/null \
      | grep -E '^(yoitsu|yoitsu-v2)(-|$)' || true
  )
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
    yoitsu-pod.service \
    yoitsu-postgres.service \
    yoitsu-pasloe.service \
    yoitsu-trenni.service \
    yoitsu-v2-pod.service \
    yoitsu-v2-ingress.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-trenni.service >/dev/null 2>&1 || true
}

build_images_if_requested() {
  if [[ "$rebuild_images" -ne 1 ]]; then
    return 0
  fi

  log "Rebuilding dev container images"
  "$repo_root/scripts/build-images.sh" dev
}

start_stack() {
  log "Starting yoitsu-v2 pod units, Pasloe stack, and ingress"
  systemctl --user start \
    yoitsu-v2-pod.service \
    yoitsu-v2-postgres.service \
    yoitsu-v2-pasloe.service \
    yoitsu-v2-ingress.service
}

start_trenni_service() {
  log "Starting native Trenni service"
  systemctl --user start \
    yoitsu-v2-trenni.service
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

main() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --clear-pasloe)
        clear_pasloe=1
        shift
        ;;
      --rebuild-images)
        rebuild_images=1
        shift
        ;;
      --reset)
        clear_pasloe=1
        rebuild_images=1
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
  ensure_ingress_env
  stop_existing_units
  remove_project_runtime
  build_images_if_requested
  restart_podman_socket
  trenni_port="$(pick_trenni_port)"
  log "Using Trenni API port ${trenni_port}"
  ensure_trenni_env "$trenni_port"
  sync_repo_env "$trenni_port"
  reload_systemd
  clear_pasloe_state
  start_stack
  wait_for_http "Pasloe" "http://127.0.0.1:8080/health" 120
  wait_for_http "Ingress" "http://127.0.0.1:8090/health" 120
  start_trenni_service
  wait_for_http "Trenni" "http://127.0.0.1:${trenni_port}/health" 120
  show_status
}

if [[ "${YOITSU_DEPLOY_SKIP_MAIN:-0}" != "1" ]]; then
  main "$@"
fi

#!/usr/bin/env bash
# Factorio bundle smoke test.
# Runs an isolated JSONL-backed Pasloe + Trenni pair so smoke events do not
# leak into the long-running development stack.

set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== Yoitsu-v2 Factorio Smoke Test ==="

# Load .env for GIT_TOKEN and LLM credentials.
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

SKIP_BUILD="${SKIP_BUILD:-}"
CLEANUP="${CLEANUP:-1}"
CLEANUP_PODS="${CLEANUP_PODS:-1}"
SERVICE_ONLY="${SERVICE_ONLY:-0}"
PASLOE_PG_USER="${PASLOE_PG_USER:-yoitsu}"
PASLOE_PG_PASSWORD="${PASLOE_PG_PASSWORD:-yoitsu}"
PASLOE_PG_HOST="127.0.0.1"
PASLOE_PG_PORT=""
SMOKE_POSTGRES_IMAGE="${SMOKE_POSTGRES_IMAGE:-docker.io/library/postgres:17}"
SMOKE_POSTGRES_CONTAINER="${SMOKE_POSTGRES_CONTAINER:-yoitsu-smoke-postgres-$$}"
SMOKE_POSTGRES_PORT="${SMOKE_POSTGRES_PORT:-}"
BUNDLE_URL="${BUNDLE_URL:-https://github.com/morrejssc-hub/factorio-bundle.git}"
WORKSPACE_REPO="${WORKSPACE_REPO:-$BUNDLE_URL}"
SMOKE_DB="${SMOKE_DB:-pasloe_smoke_$(date +%s)_$$}"
SMOKE_PASLOE_MODE="${SMOKE_PASLOE_MODE:-jsonl}"
SMOKE_EVENT_LOG="${SMOKE_EVENT_LOG:-/tmp/yoitsu-factorio-smoke-${SMOKE_DB}.jsonl}"

PASLOE_PID=""
PASLOE_LOG=""
PASLOE_URL=""
TRENNI_PID=""
TRENNI_LOG=""
TRENNI_URL=""
POD_SNAPSHOT="$(mktemp)"
POD_SNAPSHOT_READY=0

log() {
    printf '>>> %s\n' "$*"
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

pick_port() {
    local start="$1"
    local port
    for port in $(seq "$start" "$((start + 100))"); do
        if port_available "$port"; then
            printf '%s\n' "$port"
            return 0
        fi
    done
    printf 'No free local port found from %s\n' "$start" >&2
    return 1
}

wait_for_health() {
    local name="$1"
    local url="$2"
    local log_file="$3"
    local deadline=$((SECONDS + 60))

    while true; do
        if curl -fsS "$url" >/dev/null 2>&1; then
            return 0
        fi
        if (( SECONDS >= deadline )); then
            printf '%s failed to become healthy at %s\n' "$name" "$url" >&2
            if [ -n "$log_file" ] && [ -f "$log_file" ]; then
                printf -- '--- %s log ---\n' "$name" >&2
                tail -200 "$log_file" >&2 || true
            fi
            return 1
        fi
        sleep 1
    done
}

snapshot_pods() {
    podman pod ls --format '{{.Name}}' > "$POD_SNAPSHOT" 2>/dev/null || true
    POD_SNAPSHOT_READY=1
}

smoke_postgres_ready() {
    podman exec "$SMOKE_POSTGRES_CONTAINER" pg_isready \
        -U "$PASLOE_PG_USER" \
        -d "$SMOKE_DB" >/dev/null 2>&1
}

start_postgres() {
    SMOKE_POSTGRES_PORT="${SMOKE_POSTGRES_PORT:-$(pick_port 15432)}"
    PASLOE_PG_PORT="$SMOKE_POSTGRES_PORT"

    log "Starting Postgres on 127.0.0.1:$SMOKE_POSTGRES_PORT (db=$SMOKE_DB)"
    podman rm -f "$SMOKE_POSTGRES_CONTAINER" >/dev/null 2>&1 || true
    podman run -d --rm \
        --name "$SMOKE_POSTGRES_CONTAINER" \
        -e POSTGRES_USER="$PASLOE_PG_USER" \
        -e POSTGRES_PASSWORD="$PASLOE_PG_PASSWORD" \
        -e POSTGRES_DB="$SMOKE_DB" \
        -p "127.0.0.1:${SMOKE_POSTGRES_PORT}:5432" \
        "$SMOKE_POSTGRES_IMAGE" >/dev/null

    local deadline=$((SECONDS + 90))
    while ! smoke_postgres_ready; do
        if (( SECONDS >= deadline )); then
            echo "Postgres failed to become ready." >&2
            podman logs "$SMOKE_POSTGRES_CONTAINER" >&2 || true
            return 1
        fi
        sleep 1
    done
}

stop_postgres() {
    if podman ps --format '{{.Names}}' | grep -qx "$SMOKE_POSTGRES_CONTAINER"; then
        log "Stopping Postgres container: $SMOKE_POSTGRES_CONTAINER"
        podman rm -f "$SMOKE_POSTGRES_CONTAINER" >/dev/null 2>&1 || true
    fi
}

start_services() {
    echo "=== Starting smoke services ==="
    snapshot_pods

    local pasloe_port
    local trenni_port
    pasloe_port="${SMOKE_PASLOE_PORT:-$(pick_port 18080)}"
    trenni_port="${SMOKE_TRENNI_PORT:-$(pick_port 19091)}"
    PASLOE_URL="http://127.0.0.1:${pasloe_port}"
    TRENNI_URL="http://127.0.0.1:${trenni_port}"

    PASLOE_LOG="$(mktemp)"
    if [ "$SMOKE_PASLOE_MODE" = "jsonl" ]; then
        log "Starting JSONL Pasloe on $PASLOE_URL (events=$SMOKE_EVENT_LOG)"
        mkdir -p "$(dirname "$SMOKE_EVENT_LOG")"
        touch "$SMOKE_EVENT_LOG"
        uv run python scripts/pasloe-jsonl.py \
            --host 127.0.0.1 \
            --port "$pasloe_port" \
            --path "$SMOKE_EVENT_LOG" \
            > "$PASLOE_LOG" 2>&1 &
        PASLOE_PID=$!
    elif [ "$SMOKE_PASLOE_MODE" = "postgres" ]; then
        start_postgres

        log "Starting Pasloe on $PASLOE_URL (db=$SMOKE_DB)"
        PASLOE_PG_USER="$PASLOE_PG_USER" \
        PASLOE_PG_PASSWORD="$PASLOE_PG_PASSWORD" \
        PASLOE_PG_HOST="$PASLOE_PG_HOST" \
        PASLOE_PG_PORT="$PASLOE_PG_PORT" \
        PASLOE_PG_DB="$SMOKE_DB" \
            uv run uvicorn pasloe.app:app --host 127.0.0.1 --port "$pasloe_port" \
            > "$PASLOE_LOG" 2>&1 &
        PASLOE_PID=$!
    else
        echo "Unsupported SMOKE_PASLOE_MODE: $SMOKE_PASLOE_MODE" >&2
        return 1
    fi
    wait_for_health "Pasloe" "${PASLOE_URL}/health" "$PASLOE_LOG"

    log "Starting Trenni on $TRENNI_URL"
    TRENNI_LOG="$(mktemp)"
    TRENNI_PASLOE_URL="$PASLOE_URL" \
    TRENNI_API_HOST=127.0.0.1 \
    TRENNI_API_PORT="$trenni_port" \
    TRENNI_COORDINATOR_IMAGE=localhost/yoitsu-v2-coordinator:dev \
    TRENNI_AGENT_IMAGE=localhost/yoitsu-v2-runner:dev \
    TRENNI_RUNNER_LLM_MODEL="${RUNNER_LLM_MODEL:-qwen-plus}" \
    TRENNI_RUNNER_LLM_BASE="${OPENAI_BASE_URL:-}" \
    TRENNI_CHECKPOINT_ENABLED=false \
        uv run python -m trenni.main > "$TRENNI_LOG" 2>&1 &
    TRENNI_PID=$!
    wait_for_health "Trenni" "${TRENNI_URL}/health" "$TRENNI_LOG"
}

smoke_job_pods() {
    if [ -z "$PASLOE_URL" ]; then
        return 0
    fi

    ./scripts/yoitsu --pasloe-url "$PASLOE_URL" jobs --limit 200 2>/dev/null \
        | awk 'NR > 2 && $1 ~ /^[0-9a-f-]+$/ {print "yoitsu-" substr($1, 1, 12)}' \
        | sort -u
}

cleanup_pods() {
    if [ "$CLEANUP_PODS" != "1" ]; then
        return 0
    fi

    local pods=()
    local pod
    while IFS= read -r pod; do
        [ -n "$pod" ] && pods+=("$pod")
    done < <(smoke_job_pods)

    if [ "${#pods[@]}" -eq 0 ] && [ "$POD_SNAPSHOT_READY" = "1" ] && [ -f "$POD_SNAPSHOT" ]; then
        while IFS= read -r pod; do
            if [[ "$pod" == yoitsu-* ]] && [ "$pod" != "yoitsu-v2" ] && ! grep -qxF "$pod" "$POD_SNAPSHOT"; then
                pods+=("$pod")
            fi
        done < <(podman pod ls --format '{{.Name}}' 2>/dev/null || true)
    fi

    if [ "${#pods[@]}" -gt 0 ]; then
        log "Removing smoke job pods: ${pods[*]}"
        podman pod rm -f "${pods[@]}" >/dev/null 2>&1 || true
    fi
}

delete_services() {
    echo "=== Deleting smoke services ==="

    if [ -n "$TRENNI_PID" ]; then
        log "Stopping Trenni (PID: $TRENNI_PID)"
        kill "$TRENNI_PID" >/dev/null 2>&1 || true
        wait "$TRENNI_PID" >/dev/null 2>&1 || true
        TRENNI_PID=""
    fi

    cleanup_pods

    if [ -n "$PASLOE_PID" ]; then
        log "Stopping Pasloe (PID: $PASLOE_PID)"
        kill "$PASLOE_PID" >/dev/null 2>&1 || true
        wait "$PASLOE_PID" >/dev/null 2>&1 || true
        PASLOE_PID=""
    fi

    if [ "$SMOKE_PASLOE_MODE" = "postgres" ]; then
        stop_postgres
    elif [ "$SMOKE_PASLOE_MODE" = "jsonl" ]; then
        log "Smoke event log preserved: $SMOKE_EVENT_LOG"
    fi
    rm -f "$POD_SNAPSHOT"
}

on_exit() {
    local code=$?
    set +e
    if [ "$CLEANUP" = "1" ]; then
        delete_services
    fi
    exit "$code"
}

trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ -z "$SKIP_BUILD" ]; then
    log "Building images"
    ./scripts/build-images.sh dev
fi

echo ">>> Bundle remote: $BUNDLE_URL"
echo ">>> Target remote: $WORKSPACE_REPO"
echo ">>> Pasloe mode: $SMOKE_PASLOE_MODE"
if [ "$SMOKE_PASLOE_MODE" = "jsonl" ]; then
    echo ">>> Smoke event log: $SMOKE_EVENT_LOG"
fi

start_services

if [ "$SERVICE_ONLY" = "1" ]; then
    echo "=== Smoke service-only check complete ==="
    exit 0
fi

echo ">>> Submitting factorio-bundle test job..."
TASK_ID="factorio-smoke-$(date +%s)"
GOAL="请完成以下三个任务以持续测试系统：1. 使用 scripts/query_game_state.lua 获取当前游戏状态的详尽概览（实体总数、资源矿点分布等）；2. 根据上一步观察到的结果，尝试编写并执行一段简短的 Lua 代码在玩家附近放置一个木箱（wooden-chest）并确认；3. 将你的完整步骤、遇到的问题以及观察结果总结记录在中英文双语的 SUMMARY.md 文件中。"

./scripts/yoitsu --pasloe-url "$PASLOE_URL" submit \
    --bundle-url "$BUNDLE_URL" \
    --workspace-repo "$WORKSPACE_REPO" \
    --goal "$GOAL" \
    --role worker \
    --task-id "$TASK_ID"

echo ">>> Job submitted: $TASK_ID"
echo ">>> Monitor with: ./scripts/yoitsu --pasloe-url $PASLOE_URL status --task-id $TASK_ID"

echo ">>> Waiting for job completion..."
FINISHED=0
for i in {1..120}; do
    STATUS=$(./scripts/yoitsu --pasloe-url "$PASLOE_URL" status --task-id "$TASK_ID" 2>/dev/null || echo "status unknown")
    if echo "$STATUS" | grep -qE "completed|failed|pending"; then
        echo "Job finished after ${i} polls"
        FINISHED=1
        break
    fi
    echo "  [$i] waiting..."
    sleep 5
done

echo "=== Final job status ==="
./scripts/yoitsu --pasloe-url "$PASLOE_URL" status --task-id "$TASK_ID"

if [ "$FINISHED" != "1" ]; then
    echo "Smoke test timed out waiting for task $TASK_ID" >&2
    exit 1
fi

echo "=== Smoke test complete ==="

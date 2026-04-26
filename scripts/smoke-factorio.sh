#!/usr/bin/env bash
# Factorio bundle smoke test.
# Runs an isolated JSONL-backed Pasloe + Trenni pair so smoke events do not
# leak into the long-running development stack.
# This script is the preferred clean-start smoke path. It does not need
# deploy-quadlet.sh --clear-pasloe because it creates an isolated Pasloe event
# store by default; shared-service smoke scripts should clear Pasloe explicitly
# when testing observation-trigger behavior.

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
WORKSPACE_REPO="${WORKSPACE_REPO:-}"
SMOKE_BUNDLE_REF="${SMOKE_BUNDLE_REF:-}"
SMOKE_DB="${SMOKE_DB:-pasloe_smoke_$(date +%s)_$$}"
SMOKE_PASLOE_MODE="${SMOKE_PASLOE_MODE:-jsonl}"
SMOKE_EVENT_LOG="${SMOKE_EVENT_LOG:-/tmp/yoitsu-factorio-smoke-${SMOKE_DB}.jsonl}"
SMOKE_PASLOE_SOURCE_REGISTRATION_KEY="${SMOKE_PASLOE_SOURCE_REGISTRATION_KEY:-smoke-registration-key}"
SMOKE_PASLOE_SOURCE_KEY_SECRET="${SMOKE_PASLOE_SOURCE_KEY_SECRET:-smoke-source-key-secret}"
SMOKE_ROLE="${SMOKE_ROLE:-worker}"
SMOKE_TASK_ID="${SMOKE_TASK_ID:-}"
SMOKE_EXIT_ROLE="${SMOKE_EXIT_ROLE:-}"
SMOKE_GOAL="${SMOKE_GOAL:-}"
SMOKE_GOAL_FILE="${SMOKE_GOAL_FILE:-}"

PASLOE_PID=""
PASLOE_LOG=""
PASLOE_URL=""
TRENNI_PID=""
TRENNI_LOG=""
TRENNI_URL=""
POD_SNAPSHOT="$(mktemp)"
POD_SNAPSHOT_READY=0

usage() {
    cat <<'EOF'
Usage: scripts/smoke-factorio.sh [options]

Options:
  --role NAME            Role to submit (default: SMOKE_ROLE or worker)
  --task-id ID           Task id to submit (default: factorio-smoke-<time>)
  --task TEXT            Task/goal text to submit
  --task-file PATH       Read task/goal text from file
  --goal TEXT            Alias for --task
  --goal-file PATH       Alias for --task-file
  --exit-role NAME       Default exit role for the task
  --bundle-url URL       Bundle repository URL
  --bundle-ref REF       Bundle git ref to test
  --workspace-repo URL   Workspace repository URL (default: bundle URL)
  --pasloe-mode MODE     jsonl or postgres
  --event-log PATH       JSONL event log path
  --service-only         Start services, health-check, then exit
  --skip-build           Skip image rebuild
  --no-cleanup           Leave smoke services running
  -h, --help             Show this help

Environment aliases are also supported:
  SMOKE_ROLE, SMOKE_TASK_ID, SMOKE_GOAL, SMOKE_GOAL_FILE, SMOKE_EXIT_ROLE,
  SMOKE_BUNDLE_REF
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --role)
            SMOKE_ROLE="$2"
            shift 2
            ;;
        --task-id)
            SMOKE_TASK_ID="$2"
            shift 2
            ;;
        --task|--goal)
            SMOKE_GOAL="$2"
            shift 2
            ;;
        --task-file|--goal-file)
            SMOKE_GOAL_FILE="$2"
            shift 2
            ;;
        --exit-role|--default-exit-role)
            SMOKE_EXIT_ROLE="$2"
            shift 2
            ;;
        --bundle-url)
            BUNDLE_URL="$2"
            shift 2
            ;;
        --bundle-ref)
            SMOKE_BUNDLE_REF="$2"
            shift 2
            ;;
        --workspace-repo)
            WORKSPACE_REPO="$2"
            shift 2
            ;;
        --pasloe-mode)
            SMOKE_PASLOE_MODE="$2"
            shift 2
            ;;
        --event-log)
            SMOKE_EVENT_LOG="$2"
            shift 2
            ;;
        --service-only)
            SERVICE_ONLY=1
            shift
            ;;
        --skip-build)
            SKIP_BUILD=1
            shift
            ;;
        --no-cleanup)
            CLEANUP=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [ -z "$WORKSPACE_REPO" ]; then
    WORKSPACE_REPO="$BUNDLE_URL"
fi

log() {
    printf '>>> %s\n' "$*"
}

default_goal() {
    local role="$1"
    local task_id="$2"
    if [ "$role" = "implementer" ]; then
        cat <<EOF
PROPOSAL:
FILE: smoke-runs/${task_id}.md
CHANGE: Create this file with a short smoke marker containing task_id=${task_id}, role=${role}, and the current UTC time.
REASON: Verify the implementer role can make a real workspace commit for the git PR and auto-merge pipeline.
EOF
        return 0
    fi

    if [ "$role" = "worker" ]; then
        printf '%s\n' "请完成以下三个任务以持续测试系统：1. 使用 scripts/query_game_state.lua 获取当前游戏状态的详尽概览（实体总数、资源矿点分布等）；2. 根据上一步观察到的结果，尝试编写并执行一段简短的 Lua 代码在玩家附近放置一个木箱（wooden-chest）并确认；3. 将你的完整步骤、遇到的问题以及观察结果总结记录在中英文双语的 SUMMARY.md 文件中。"
        return 0
    fi

    printf 'Run a smoke task for role %s and report the result.\n' "$role"
}

resolve_goal() {
    local role="$1"
    local task_id="$2"
    if [ -n "$SMOKE_GOAL_FILE" ]; then
        if [ ! -f "$SMOKE_GOAL_FILE" ]; then
            echo "Task file not found: $SMOKE_GOAL_FILE" >&2
            return 1
        fi
        cat "$SMOKE_GOAL_FILE"
        return 0
    fi
    if [ -n "$SMOKE_GOAL" ]; then
        printf '%s\n' "$SMOKE_GOAL"
        return 0
    fi
    default_goal "$role" "$task_id"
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

wait_for_event_type() {
    local event_type="$1"
    local deadline=$((SECONDS + 30))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if python3 - "$PASLOE_URL" "$event_type" <<'PY'
import json
import sys
from urllib.parse import urlencode
from urllib.request import urlopen

base_url, event_type = sys.argv[1], sys.argv[2]
query = urlencode({"type": event_type, "limit": 1})
with urlopen(f"{base_url.rstrip('/')}/events?{query}", timeout=5) as response:
    body = json.loads(response.read())
sys.exit(0 if body.get("items") else 1)
PY
        then
            return 0
        fi
        sleep 1
    done
    echo "Timed out waiting for Pasloe event: $event_type" >&2
    if [ -n "$TRENNI_LOG" ] && [ -f "$TRENNI_LOG" ]; then
        echo "--- Trenni log ---" >&2
        cat "$TRENNI_LOG" >&2
    fi
    return 1
}

register_smoke_submit_source() {
    if [ "$SMOKE_PASLOE_MODE" != "postgres" ]; then
        return 0
    fi
    PASLOE_PUSH_KEY="$(
        python3 - "$PASLOE_URL" "$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" <<'PY'
import json
import sys
from urllib.request import Request, urlopen

base_url, registration_key = sys.argv[1], sys.argv[2]
payload = json.dumps({
    "source_id": "yoitsu-script",
    "metadata": {"component": "yoitsu-script", "mode": "smoke"},
    "allowed_type_prefixes": ["trigger."],
}).encode()
request = Request(
    f"{base_url.rstrip('/')}/sources",
    data=payload,
    headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {registration_key}",
    },
    method="POST",
)
with urlopen(request, timeout=15) as response:
    print(json.loads(response.read())["push_key"])
PY
    )"
    export PASLOE_PUSH_KEY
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
            --host 0.0.0.0 \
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
        PASLOE_SOURCE_REGISTRATION_KEY="$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" \
        PASLOE_SOURCE_KEY_SECRET="$SMOKE_PASLOE_SOURCE_KEY_SECRET" \
            uv run uvicorn pasloe.app:app --host 0.0.0.0 --port "$pasloe_port" \
            > "$PASLOE_LOG" 2>&1 &
        PASLOE_PID=$!
    else
        echo "Unsupported SMOKE_PASLOE_MODE: $SMOKE_PASLOE_MODE" >&2
        return 1
    fi
    wait_for_health "Pasloe" "${PASLOE_URL}/health" "$PASLOE_LOG"
    register_smoke_submit_source

    log "Starting Trenni on $TRENNI_URL"
    TRENNI_LOG="$(mktemp)"
    TRENNI_PASLOE_URL="$PASLOE_URL" \
    TRENNI_API_HOST=0.0.0.0 \
    TRENNI_API_PORT="$trenni_port" \
    TRENNI_COORDINATOR_IMAGE=localhost/yoitsu-v2-coordinator:dev \
    TRENNI_AGENT_IMAGE=localhost/yoitsu-v2-runner:dev \
    TRENNI_RUNNER_LLM_MODEL="${RUNNER_LLM_MODEL:-qwen-plus}" \
    TRENNI_RUNNER_LLM_BASE="${OPENAI_BASE_URL:-}" \
    TRENNI_CHECKPOINT_ENABLED=false \
    PASLOE_SOURCE_REGISTRATION_KEY="$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" \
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
if [ -n "$SMOKE_BUNDLE_REF" ]; then
    echo ">>> Bundle ref: $SMOKE_BUNDLE_REF"
fi
echo ">>> Target remote: $WORKSPACE_REPO"
echo ">>> Role: $SMOKE_ROLE"
if [ -n "$SMOKE_EXIT_ROLE" ]; then
    echo ">>> Exit role: $SMOKE_EXIT_ROLE"
fi
echo ">>> Pasloe mode: $SMOKE_PASLOE_MODE"
if [ "$SMOKE_PASLOE_MODE" = "jsonl" ]; then
    echo ">>> Smoke event log: $SMOKE_EVENT_LOG"
fi
echo ">>> Clean-start note: this smoke uses isolated Pasloe state; normal-service tests should use CLEAR_PASLOE=1 or deploy-quadlet.sh --clear-pasloe when historical events would affect observation thresholds."

start_services

if [ "$SERVICE_ONLY" = "1" ]; then
    wait_for_event_type "trenni.control_plane.inited"
    echo "=== Smoke service-only check complete ==="
    exit 0
fi

echo ">>> Submitting factorio-bundle test job..."
TASK_ID="${SMOKE_TASK_ID:-factorio-smoke-$(date +%s)}"
GOAL="$(resolve_goal "$SMOKE_ROLE" "$TASK_ID")"
submit_args=(
    --pasloe-url "$PASLOE_URL"
    submit
    --bundle-url "$BUNDLE_URL" \
    --workspace-repo "$WORKSPACE_REPO" \
    --goal "$GOAL" \
    --role "$SMOKE_ROLE" \
    --task-id "$TASK_ID"
)
if [ -n "$SMOKE_BUNDLE_REF" ]; then
    submit_args+=(--bundle-ref "$SMOKE_BUNDLE_REF")
fi
if [ -n "$SMOKE_EXIT_ROLE" ]; then
    submit_args+=(--default-exit-role "$SMOKE_EXIT_ROLE")
fi

./scripts/yoitsu "${submit_args[@]}"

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
FINAL_STATUS="$(./scripts/yoitsu --pasloe-url "$PASLOE_URL" status --task-id "$TASK_ID")"
printf '%s\n' "$FINAL_STATUS"

if [ "$FINISHED" != "1" ]; then
    echo "Smoke test timed out waiting for task $TASK_ID" >&2
    exit 1
fi

if echo "$FINAL_STATUS" | grep -qE "terminal=failed|state  : (failed|pending)"; then
    echo "Smoke test reached a semantic failure state for task $TASK_ID" >&2
    exit 1
fi

if ! echo "$FINAL_STATUS" | grep -qE "terminal=completed|state  : completed"; then
    echo "Smoke test did not report a completed terminal state for task $TASK_ID" >&2
    exit 1
fi

echo "=== Smoke test complete ==="

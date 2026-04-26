#!/bin/bash
# Factorio bundle long-running evolution smoke test
# Goal: accumulate observations → optimizer spawns → implementer pushes to bundle repo
#       → verify HEAD SHA changed → verify subsequent worker uses evolved bundle
#
# Thresholds (from bundle.yaml): accumulate=5 observations, cooldown_minutes=10
# Each worker emits ~2 observations (tool_repetition + goal_outcome analyzers),
# so WORKER_COUNT=3 (default) should reach the threshold.
#
# Set CLEAR_PASLOE=1 for a clean normal-service run. This matters here because
# historical observation/analyzer events can satisfy the same threshold and
# spawn optimizer/implementer jobs unrelated to this smoke window.

set -e
cd "$(dirname "$0")/.."

echo "=== Yoitsu-v2 Factorio Evolution Smoke Test ==="

if [ -f .env ]; then
    set -a; source .env; set +a
fi

SKIP_BUILD="${SKIP_BUILD:-}"
CLEAR_PASLOE="${CLEAR_PASLOE:-0}"
CLEANUP="${CLEANUP:-1}"
WORKER_COUNT="${WORKER_COUNT:-3}"
EVOLUTION_WAIT_SECONDS="${EVOLUTION_WAIT_SECONDS:-900}"   # 15 min
JOB_POLL_SECONDS="${JOB_POLL_SECONDS:-600}"               # per-worker timeout
SMOKE_PASLOE_SOURCE_REGISTRATION_KEY="${SMOKE_PASLOE_SOURCE_REGISTRATION_KEY:-smoke-registration-key}"
SMOKE_PASLOE_SOURCE_KEY_SECRET="${SMOKE_PASLOE_SOURCE_KEY_SECRET:-smoke-source-key-secret}"

if [ -z "$SKIP_BUILD" ]; then
    echo ">>> Building images..."
    ./scripts/build-images.sh dev
fi

if [ "$CLEAR_PASLOE" = "1" ]; then
    echo ">>> Clearing normal Pasloe history before evolution smoke..."
    ./scripts/deploy-quadlet.sh --clear-pasloe
fi

BUNDLE_URL="${BUNDLE_URL:-https://github.com/morrejssc-hub/factorio-bundle.git}"
WORKSPACE_REPO="${WORKSPACE_REPO:-$BUNDLE_URL}"

echo ">>> Bundle remote: $BUNDLE_URL"
echo ">>> Target remote: $WORKSPACE_REPO"
echo ">>> Worker count: $WORKER_COUNT"

fetch_head_sha() {
    git ls-remote "$1" HEAD 2>/dev/null | awk 'NR==1 {print $1}'
}

wait_for_job() {
    local task_id="$1"
    local timeout="$2"
    local elapsed=0
    while [ "$elapsed" -lt "$timeout" ]; do
        STATUS=$(./scripts/yoitsu status --task-id "$task_id" 2>/dev/null || echo "unknown")
        if echo "$STATUS" | grep -qE "complete|failed"; then
            echo "  job $task_id finished after ${elapsed}s"
            return 0
        fi
        sleep 5
        elapsed=$((elapsed + 5))
    done
    echo "  job $task_id TIMEOUT after ${timeout}s"
    return 1
}

# --- Start Pasloe -----------------------------------------------------------
echo ">>> Checking Pasloe..."
if ! curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
    PASLOE_LOG=$(mktemp)
    (cd pasloe && \
        PASLOE_SOURCE_REGISTRATION_KEY="$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" \
        PASLOE_SOURCE_KEY_SECRET="$SMOKE_PASLOE_SOURCE_KEY_SECRET" \
        uv run uvicorn pasloe.app:app --host 127.0.0.1 --port 8080) > "$PASLOE_LOG" 2>&1 &
    PASLOE_PID=$!
    echo "Pasloe PID: $PASLOE_PID (log: $PASLOE_LOG)"
    for i in {1..30}; do
        curl -s http://127.0.0.1:8080/health > /dev/null 2>&1 && { echo "Pasloe ready after ${i}s"; break; }
        sleep 1
    done
    if ! curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
        echo "Pasloe failed to start. Log:"; cat "$PASLOE_LOG"; exit 1
    fi
else
    echo "Pasloe already running"
    PASLOE_PID=""
fi

PASLOE_PUSH_KEY="$(
    python3 - "http://127.0.0.1:8080" "$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" <<'PY'
import json
import sys
from urllib.request import Request, urlopen

base_url, registration_key = sys.argv[1], sys.argv[2]
payload = json.dumps({
    "source_id": "yoitsu-script",
    "metadata": {"component": "yoitsu-script", "mode": "evolution-smoke"},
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

# --- Start Trenni -----------------------------------------------------------
echo ">>> Checking Trenni..."
TRENNI_URL="${TRENNI_URL:-http://127.0.0.1:9091}"
if ! curl -s "${TRENNI_URL}/health" > /dev/null 2>&1; then
    TRENNI_LOG=$(mktemp)
    TRENNI_PASLOE_URL=http://127.0.0.1:8080 \
    TRENNI_API_PORT=9091 \
    TRENNI_COORDINATOR_IMAGE=localhost/yoitsu-v2-coordinator:dev \
    TRENNI_AGENT_IMAGE=localhost/yoitsu-v2-runner:dev \
    PASLOE_SOURCE_REGISTRATION_KEY="$SMOKE_PASLOE_SOURCE_REGISTRATION_KEY" \
    uv run python -m trenni.main > "$TRENNI_LOG" 2>&1 &
    TRENNI_PID=$!
    echo "Trenni PID: $TRENNI_PID (log: $TRENNI_LOG)"
    for i in {1..30}; do
        curl -s "${TRENNI_URL}/health" > /dev/null 2>&1 && { echo "Trenni ready after ${i}s"; break; }
        sleep 1
    done
    if ! curl -s "${TRENNI_URL}/health" > /dev/null 2>&1; then
        echo "Trenni failed to start. Log:"; cat "$TRENNI_LOG"; exit 1
    fi
else
    echo "Trenni already running"
    TRENNI_PID=""
    TRENNI_LOG=""
fi

# --- Capture initial bundle SHA --------------------------------------------
INITIAL_SHA=$(fetch_head_sha "$BUNDLE_URL")
if [ -z "$INITIAL_SHA" ]; then
    echo "FAILURE: could not fetch initial bundle HEAD"; exit 1
fi
echo ">>> Initial bundle HEAD: $INITIAL_SHA"

# --- Step 1: accumulate observations via worker jobs -----------------------
echo ""
echo "=== Step 1: Running $WORKER_COUNT worker jobs to accumulate observations ==="
GOAL="请完成以下三个任务以持续测试系统：1. 使用 scripts/query_game_state.lua 获取当前游戏状态的详尽概览（实体总数、资源矿点分布等）；2. 根据上一步观察到的结果，尝试编写并执行一段简短的 Lua 代码在玩家附近放置一个木箱（wooden-chest）并确认；3. 将你的完整步骤、遇到的问题以及观察结果总结记录在中英文双语的 SUMMARY.md 文件中。"

for i in $(seq 1 "$WORKER_COUNT"); do
    TASK_ID="evolve-worker-$i-$(date +%s)"
    echo ">>> [$i/$WORKER_COUNT] submitting $TASK_ID"
    ./scripts/yoitsu submit \
        --bundle-url "$BUNDLE_URL" \
        --workspace-repo "$WORKSPACE_REPO" \
        --goal "$GOAL" \
        --role worker \
        --task-id "$TASK_ID"
    wait_for_job "$TASK_ID" "$JOB_POLL_SECONDS" || true
done

# --- Step 2: wait for bundle evolution -------------------------------------
echo ""
echo "=== Step 2: Waiting up to ${EVOLUTION_WAIT_SECONDS}s for optimizer+implementer ==="
EVOLVED_SHA="$INITIAL_SHA"
elapsed=0
while [ "$elapsed" -lt "$EVOLUTION_WAIT_SECONDS" ]; do
    CURRENT_SHA=$(fetch_head_sha "$BUNDLE_URL")
    if [ -n "$CURRENT_SHA" ] && [ "$CURRENT_SHA" != "$INITIAL_SHA" ]; then
        EVOLVED_SHA="$CURRENT_SHA"
        echo ">>> Bundle evolved after ${elapsed}s: $INITIAL_SHA → $EVOLVED_SHA"
        break
    fi
    sleep 15
    elapsed=$((elapsed + 15))
done

if [ "$EVOLVED_SHA" = "$INITIAL_SHA" ]; then
    echo "FAILURE: bundle HEAD did not change within ${EVOLUTION_WAIT_SECONDS}s"
    echo "--- Recent Trenni optimizer/implementer log lines ---"
    if [ -n "${TRENNI_LOG:-}" ] && [ -f "$TRENNI_LOG" ]; then
        grep -E "Spawned Review|optimizer|implementer|observation_threshold" "$TRENNI_LOG" | tail -20 || true
    fi
    exit 1
fi

# --- Step 3: verify evolved bundle content ---------------------------------
echo ""
echo "=== Step 3: Inspecting evolved bundle ==="
CHECK_DIR=$(mktemp -d)
if git clone --depth 1 "$BUNDLE_URL" "$CHECK_DIR/bundle" >/dev/null 2>&1; then
    echo ">>> Files changed vs initial commit:"
    (cd "$CHECK_DIR/bundle" && git log --oneline -5)
    if ls "$CHECK_DIR/bundle"/scripts/*.lua >/dev/null 2>&1; then
        echo ">>> Lua scripts present:"
        ls "$CHECK_DIR/bundle"/scripts/*.lua
    fi
else
    echo "WARN: could not clone evolved bundle for inspection"
fi

# --- Step 4: verify subsequent worker uses evolved bundle ------------------
echo ""
echo "=== Step 4: Submitting verify worker on evolved bundle ==="
VERIFY_TASK="evolve-verify-$(date +%s)"
./scripts/yoitsu submit \
    --bundle-url "$BUNDLE_URL" \
    --workspace-repo "$WORKSPACE_REPO" \
    --goal "使用 scripts 目录中的 Lua 脚本统计工厂实体数量并汇报研究进度" \
    --role worker \
    --task-id "$VERIFY_TASK"
wait_for_job "$VERIFY_TASK" "$JOB_POLL_SECONDS" || true

echo ""
echo "=== Final status: $VERIFY_TASK ==="
./scripts/yoitsu status --task-id "$VERIFY_TASK" || true

# --- Cleanup ---------------------------------------------------------------
rm -rf "$CHECK_DIR"
if [ "$CLEANUP" = "1" ]; then
    [ -n "$PASLOE_PID" ] && { echo ">>> Stopping Pasloe ($PASLOE_PID)"; kill "$PASLOE_PID" 2>/dev/null || true; }
    [ -n "$TRENNI_PID" ] && { echo ">>> Stopping Trenni ($TRENNI_PID)"; kill "$TRENNI_PID" 2>/dev/null || true; }
fi

echo "=== Evolution smoke test complete ==="
echo "Initial SHA: $INITIAL_SHA"
echo "Evolved SHA: $EVOLVED_SHA"

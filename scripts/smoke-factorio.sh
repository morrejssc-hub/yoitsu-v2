#!/bin/bash
# Factorio bundle smoke test
# Tests the full yoitsu-v2 stack with factorio-bundle via Trenni/Coordinator

set -e
cd "$(dirname "$0")/.."

echo "=== Yoitsu-v2 Factorio Smoke Test ==="

# Load .env for GIT_TOKEN and LLM credentials
if [ -f .env ]; then
    set -a; source .env; set +a
fi

# Parse args
SKIP_BUILD="${SKIP_BUILD:-}"
CLEANUP="${CLEANUP:-1}"

# Build images if not skipped
if [ -z "$SKIP_BUILD" ]; then
    echo ">>> Building images..."
    ./scripts/build-images.sh dev
fi

# GitHub HTTPS URLs (GIT_TOKEN injected into coordinator env by supervisor)
BUNDLE_URL="https://github.com/morrejssc-hub/factorio-bundle.git"
WORKSPACE_REPO="https://github.com/morrejssc-hub/factorio-bundle.git"

echo ">>> Bundle remote: $BUNDLE_URL"
echo ">>> Target remote: $WORKSPACE_REPO"

# Start Pasloe (if not running)
echo ">>> Checking Pasloe..."
if ! curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
    echo "Pasloe not running, starting via uv..."
    PASLOE_LOG=$(mktemp)
    (cd pasloe && uv run uvicorn pasloe.app:app --host 127.0.0.1 --port 8080) > "$PASLOE_LOG" 2>&1 &
    PASLOE_PID=$!
    echo "Pasloe PID: $PASLOE_PID (log: $PASLOE_LOG)"

    for i in {1..30}; do
        if curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
            echo "Pasloe ready after ${i}s"
            break
        fi
        sleep 1
    done
    if ! curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
        echo "Pasloe failed to start. Log:"
        cat "$PASLOE_LOG"
        exit 1
    fi
else
    echo "Pasloe already running"
    PASLOE_PID=""
fi

# Start Trenni (if not running)
echo ">>> Checking Trenni..."
TRENNI_URL="${TRENNI_URL:-http://127.0.0.1:9091}"
if ! curl -s "${TRENNI_URL}/health" > /dev/null 2>&1; then
    echo "Trenni not running, starting via uv..."
    TRENNI_LOG=$(mktemp)
    TRENNI_PASLOE_URL=http://127.0.0.1:8080 \
    TRENNI_API_PORT=9091 \
    TRENNI_COORDINATOR_IMAGE=localhost/yoitsu-v2-coordinator:dev \
    TRENNI_AGENT_IMAGE=localhost/yoitsu-v2-runner:dev \
    uv run python -m trenni.main > "$TRENNI_LOG" 2>&1 &
    TRENNI_PID=$!
    echo "Trenni PID: $TRENNI_PID (log: $TRENNI_LOG)"

    for i in {1..30}; do
        if curl -s "${TRENNI_URL}/health" > /dev/null 2>&1; then
            echo "Trenni ready after ${i}s"
            break
        fi
        sleep 1
    done
    if ! curl -s "${TRENNI_URL}/health" > /dev/null 2>&1; then
        echo "Trenni failed to start. Log:"
        cat "$TRENNI_LOG"
        exit 1
    fi
else
    echo "Trenni already running"
    TRENNI_PID=""
fi

# Submit test job
echo ">>> Submitting factorio-bundle test job..."
TASK_ID="factorio-smoke-$(date +%s)"
GOAL="请完成以下三个任务以持续测试系统：1. 使用 scripts/query_game_state.lua 获取当前游戏状态的详尽概览（实体总数、资源矿点分布等）；2. 根据上一步观察到的结果，尝试编写并执行一段简短的 Lua 代码在玩家附近放置一个木箱（wooden-chest）并确认；3. 将你的完整步骤、遇到的问题以及观察结果总结记录在中英文双语的 SUMMARY.md 文件中。"

./scripts/yoitsu submit \
    --bundle-url "$BUNDLE_URL" \
    --workspace-repo "$WORKSPACE_REPO" \
    --goal "$GOAL" \
    --role worker \
    --task-id "$TASK_ID"

echo ">>> Job submitted: $TASK_ID"
echo ">>> Monitor with: ./scripts/yoitsu status --task-id $TASK_ID"

# Wait for job completion
echo ">>> Waiting for job completion..."
for i in {1..120}; do
    STATUS=$(./scripts/yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "status unknown")
    if echo "$STATUS" | grep -qE "complete|failed"; then
        echo "Job finished after ${i} polls"
        break
    fi
    echo "  [$i] waiting..."
    sleep 5
done

# Show final status
echo "=== Final job status ==="
./scripts/yoitsu status --task-id "$TASK_ID"

# Cleanup
if [ "$CLEANUP" = "1" ]; then
    if [ -n "$PASLOE_PID" ]; then
        echo ">>> Stopping Pasloe (PID: $PASLOE_PID)..."
        kill "$PASLOE_PID" 2>/dev/null || true
    fi
    if [ -n "$TRENNI_PID" ]; then
        echo ">>> Stopping Trenni (PID: $TRENNI_PID)..."
        kill "$TRENNI_PID" 2>/dev/null || true
    fi
fi

echo "=== Smoke test complete ==="

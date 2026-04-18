#!/bin/bash
# Factorio bundle smoke test
# Tests the full yoitsu-v2 stack with factorio-bundle via Trenni/Coordinator

set -e
cd "$(dirname "$0")/.."

echo "=== Yoitsu-v2 Factorio Smoke Test ==="

# Parse args
SKIP_BUILD="${SKIP_BUILD:-}"
CLEANUP="${CLEANUP:-1}"

# Build images if not skipped
if [ -z "$SKIP_BUILD" ]; then
    echo ">>> Building images..."
    ./scripts/build-images.sh dev
fi

# Create temporary git remotes for the bundle and target repos.
WORKDIR=$(mktemp -d)
SRC_DIR="$WORKDIR/factorio-bundle-src"
BUNDLE_URL="$WORKDIR/factorio-bundle.git"
TARGET_REPO="$WORKDIR/factorio-target.git"

echo ">>> Creating temporary bundle copy..."
cp -r factorio-bundle "$SRC_DIR"
cd "$SRC_DIR"

# Ensure the copied bundle is a usable repo snapshot, whether the source was a
# plain directory or an existing standalone repo.
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git init -b main
fi
git config user.email "agent@yoitsu.local"
git config user.name "Yoitsu"
git add -A
if git rev-parse --verify HEAD >/dev/null 2>&1; then
    if [ -n "$(git status --short)" ]; then
        git commit -m "Snapshot factorio-bundle for smoke test"
    fi
else
    git commit -m "Initial factorio-bundle"
fi
git clone --bare "$SRC_DIR" "$BUNDLE_URL"
git clone --bare "$SRC_DIR" "$TARGET_REPO"

cd /var/shared/project/yoitsu-v2

echo ">>> Bundle remote ready at: $BUNDLE_URL"
echo ">>> Target remote ready at: $TARGET_REPO"

# Start Pasloe (if not running)
echo ">>> Checking Pasloe..."
if ! curl -s http://127.0.0.1:8080/health > /dev/null 2>&1; then
    echo "Pasloe not running, starting via uv..."
    PASLOE_LOG=$(mktemp)
    uv run uvicorn pasloe.app:app --host 127.0.0.1 --port 8080 > "$PASLOE_LOG" 2>&1 &
    PASLOE_PID=$!
    echo "Pasloe PID: $PASLOE_PID (log: $PASLOE_LOG)"

    # Wait for Pasloe to be ready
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

    # Wait for Trenni to be ready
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
GOAL="查询 Factorio 服务器当前游戏 tick 数"

uv run yoitsu submit \
    --bundle-url "$BUNDLE_URL" \
    --target-repo "$TARGET_REPO" \
    --goal "$GOAL" \
    --role worker \
    --task-id "$TASK_ID"

echo ">>> Job submitted: $TASK_ID"
echo ">>> Monitor with: uv run yoitsu status --task-id $TASK_ID"

# Wait for job completion
echo ">>> Waiting for job completion..."
for i in {1..120}; do
    STATUS=$(uv run yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "status unknown")
    if echo "$STATUS" | grep -qE "complete|failed"; then
        echo "Job finished after ${i} polls"
        break
    fi
    echo "  [$i] waiting..."
    sleep 5
done

# Show final status
echo "=== Final job status ==="
uv run yoitsu status --task-id "$TASK_ID"

# Cleanup
if [ "$CLEANUP" = "1" ]; then
    rm -rf "$WORKDIR"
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

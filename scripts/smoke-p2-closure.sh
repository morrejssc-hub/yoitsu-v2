#!/bin/bash
# Phase 2 closure smoke test - accumulate observations and trigger evolution loop

set -e
cd "$(dirname "$0")/.."

# Load .env
if [ -f .env ]; then
    set -a; source .env; set +a
fi

BUNDLE_URL="${BUNDLE_URL:-https://github.com/morrejssc-hub/factorio-bundle.git}"
TARGET_REPO="${TARGET_REPO:-https://github.com/morrejssc-hub/factorio-bundle.git}"

echo "=== Phase 2 Closure Smoke Test ==="
echo "Goal: Accumulate 5 observations → optimizer → implementer → bundle commit"
echo ""

# Run 3 worker jobs to accumulate observations (each produces 2)
for i in 1 2 3; do
    echo ">>> Run $i: Submitting worker job..."
    TASK_ID="factorio-p2-$i-$(date +%s)"
    GOAL="查询 Factorio 服务器当前游戏 tick 数"

    uv run yoitsu submit \
        --bundle-url "$BUNDLE_URL" \
        --target-repo "$TARGET_REPO" \
        --goal "$GOAL" \
        --role worker \
        --task-id "$TASK_ID"

    echo ">>> Waiting for job $i to complete..."
    for j in {1..60}; do
        STATUS=$(uv run yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "unknown")
        if echo "$STATUS" | grep -qE "completed|failed"; then
            echo "Job $i finished"
            break
        fi
        sleep 5
    done

    echo ""
done

echo "=== Checking observation accumulation ==="
rtk proxy curl -s "http://127.0.0.1:8080/observations?bundle=$BUNDLE_URL" 2>/dev/null | \
    python3 -c "import sys,json; d=json.load(sys.stdin); print(f'Observations count: {len(d.get(\"items\", []))}')"

echo ""
echo "=== Waiting for optimizer to spawn (cooldown=10min) ==="
echo "Check Trenni logs for 'Spawned Review Task'..."
cat /tmp/trenni.log | grep -E "Spawned Review|optimizer|observation_threshold" | tail -5

echo ""
echo "=== Phase 2 closure test complete ==="
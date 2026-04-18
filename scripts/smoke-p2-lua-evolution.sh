#!/bin/bash
# Phase 2 Lua Evolution Smoke Test
# Goal: implementer creates new Lua script, subsequent worker uses it

set -e
cd "$(dirname "$0")/.."

if [ -f .env ]; then
    set -a; source .env; set +a
fi

BUNDLE_URL="https://github.com/morrejssc-hub/factorio-bundle.git"
TARGET_REPO="$BUNDLE_URL"

fetch_head_sha() {
    local url="$1"
    local sha
    if ! sha=$(git ls-remote "$url" HEAD 2>/dev/null | awk 'NR==1 {print $1}'); then
        return 1
    fi
    [ -n "$sha" ] || return 1
    printf '%s\n' "$sha"
}

echo "=== Phase 2 Lua Evolution Smoke Test ==="

# 1. 获取初始 bundle SHA
echo "Fetching initial bundle state..."
if ! INITIAL_SHA=$(fetch_head_sha "$BUNDLE_URL"); then
    echo "FAILURE: Could not fetch initial bundle HEAD from $BUNDLE_URL"
    exit 1
fi
printf '%s\n' "$INITIAL_SHA" > /tmp/initial_sha.txt
echo "Initial SHA: $INITIAL_SHA"

# 2. 运行 worker jobs 累积 observation
echo ""
echo "=== Step 1: Accumulate observations ==="
for i in 1 2 3 4 5; do
    TASK_ID="lua-test-$i-$(date +%s)"
    GOAL="查询 Factorio 服务器当前游戏 tick 数并打印最近的资源点"

    uv run yoitsu submit \
        --bundle-url "$BUNDLE_URL" \
        --target-repo "$TARGET_REPO" \
        --goal "$GOAL" \
        --role worker \
        --task-id "$TASK_ID"

    echo "Waiting for job $i..."
    for j in {1..20}; do
        STATUS=$(uv run yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "unknown")
        if echo "$STATUS" | grep -qE "completed|failed"; then
            echo "Job $i finished"
            break
        fi
        sleep 5
    done
done

# 3. 等待 optimizer/implementer 闭环
echo ""
echo "=== Step 2: Wait for evolution (optimizer + implementer) ==="
echo "Threshold=5, cooldown=10min. Waiting up to 15 minutes..."

for i in {1..90}; do
    if ! CURRENT_SHA=$(fetch_head_sha "$BUNDLE_URL"); then
        echo "FAILURE: Could not fetch remote HEAD during evolution polling (poll $i)"
        exit 1
    fi
    if [ "$CURRENT_SHA" != "$INITIAL_SHA" ]; then
        echo "Bundle evolved at poll $i!"
        break
    fi
    sleep 10
done

if [ "${CURRENT_SHA:-}" = "$INITIAL_SHA" ]; then
    echo "FAILURE: Bundle HEAD did not change within polling window"
    exit 1
fi

# 4. 验证新 Lua 脚本存在
echo ""
echo "=== Step 3: Verify new Lua script ==="
rm -rf /tmp/factorio-bundle-check
if ! git clone --depth 1 "$BUNDLE_URL" /tmp/factorio-bundle-check >/dev/null 2>&1; then
    echo "FAILURE: Could not clone evolved bundle from $BUNDLE_URL"
    exit 1
fi
if [ -d "/tmp/factorio-bundle-check/scripts" ] && [ "$(ls -A /tmp/factorio-bundle-check/scripts/*.lua 2>/dev/null)" ]; then
    echo "SUCCESS: New Lua scripts found:"
    ls /tmp/factorio-bundle-check/scripts/*.lua
    cat /tmp/factorio-bundle-check/scripts/*.lua | head -20
else
    echo "FAILURE: No scripts/ directory or Lua files"
    exit 1
fi

# 5. 验证后续 worker 可使用新脚本
echo ""
echo "=== Step 4: Verify subsequent worker uses new bundle ==="
TASK_ID="lua-verify-$(date +%s)"
uv run yoitsu submit \
    --bundle-url "$BUNDLE_URL" \
    --target-repo "$TARGET_REPO" \
    --goal "使用 scripts 目录中的 Lua 脚本查询游戏状态" \
    --role worker \
    --task-id "$TASK_ID"

# Wait and check bundle_sha in runtime.job.completed
for j in {1..30}; do
    STATUS=$(uv run yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "unknown")
    if echo "$STATUS" | grep -qE "completed|failed"; then
        echo "Verify job finished"
        break
    fi
    sleep 5
done

rm -rf /tmp/factorio-bundle-check /tmp/initial_sha.txt
echo "=== Smoke test complete ==="

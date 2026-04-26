#!/bin/bash
# Simple Factorio bundle smoke test - directly run via runner CLI
# Bypasses Trenni/Pasloe stack, suitable for local testing
#
# Set CLEAR_PASLOE=1 when using the normal Pasloe service and you need a clean
# event history. Historical observation/analyzer events can trigger follow-up
# optimizer/implementer jobs after this smoke completes.

set -e
cd "$(dirname "$0")/.."

echo "=== Yoitsu-v2 Factorio Direct Smoke Test ==="

CLEAR_PASLOE="${CLEAR_PASLOE:-0}"
PASLOE_URL="${PASLOE_URL:-http://127.0.0.1:8080}"

if [ "$CLEAR_PASLOE" = "1" ]; then
    echo ">>> Clearing normal Pasloe history before direct smoke..."
    ./scripts/deploy-quadlet.sh --clear-pasloe
fi

# Create a writable copy of factorio-bundle
WORKDIR=$(mktemp -d)
cp -r factorio-bundle "$WORKDIR/factorio-bundle"
cd "$WORKDIR/factorio-bundle"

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

BUNDLE_PATH="$WORKDIR/factorio-bundle"

echo ">>> Bundle ready at: $BUNDLE_PATH"

# Test goal - query Factorio server tick
GOAL="查询 Factorio 服务器当前游戏 tick 数并打印结果"

echo ">>> Running job..."
echo "    bundle: $BUNDLE_PATH"
echo "    role  : worker"
echo "    goal  : $GOAL"

# Run directly with runner CLI
cd /var/shared/project/yoitsu-v2
uv run python -m runner \
    --bundle "$BUNDLE_PATH" \
    --role worker \
    --goal "$GOAL" \
    --pasloe-url "$PASLOE_URL" \
    --job-id "factorio-smoke-direct-$(date +%s)"

echo "=== Direct smoke test complete ==="

# Cleanup
rm -rf "$WORKDIR"

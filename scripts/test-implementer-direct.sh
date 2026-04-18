#!/bin/bash
# Test implementer directly - skip optimizer chain
# Goal: Create a simple Lua script and commit to bundle
# Note: implementer modifies target, so target must point to bundle repo

set -e
cd "$(dirname "$0")/.."

if [ -f .env ]; then
    set -a; source .env; set +a
fi

BUNDLE_URL="https://github.com/morrejssc-hub/factorio-bundle.git"
TARGET_REPO="$BUNDLE_URL"  # implementer modifies target, which must be bundle

echo "=== Direct Implementer Test ==="
echo "Goal: Create scripts/query_tick.lua in bundle"
echo "Bundle: $BUNDLE_URL"
echo "Target: $TARGET_REPO (same as bundle for implementer)"
echo ""

TASK_ID="impl-test-$(date +%s)"
GOAL='PROPOSAL: Add Lua script for querying Factorio game tick

FILE: scripts/query_tick.lua
CHANGE: Create new file with Lua code:
/c game.tick_paused_value or game.tick
Returns the current game tick number.

REASON: Worker jobs repeatedly call factorio_rcon to query tick; a dedicated script abstracts this.'

echo "Submitting implementer job..."
uv run yoitsu submit \
    --bundle-url "$BUNDLE_URL" \
    --target-repo "$TARGET_REPO" \
    --goal "$GOAL" \
    --role implementer \
    --task-id "$TASK_ID"

echo "Job submitted: $TASK_ID"
echo ""
echo "Waiting for completion (up to 10 min)..."

for i in {1..60}; do
    STATUS=$(uv run yoitsu status --task-id "$TASK_ID" 2>/dev/null || echo "unknown")
    if echo "$STATUS" | grep -qE "completed|failed"; then
        echo "Job finished after ${i} polls"
        echo ""
        echo "=== Final status ==="
        uv run yoitsu status --task-id "$TASK_ID"
        break
    fi
    echo "  [$i] waiting..."
    sleep 10
done

echo ""
echo "=== Verify bundle state ==="
git ls-remote "$BUNDLE_URL" HEAD | awk '{print "Current HEAD: " $1}'
git clone --depth 3 "$BUNDLE_URL" /tmp/impl-check 2>/dev/null || true
if [ -f "/tmp/impl-check/scripts/query_tick.lua" ]; then
    echo "SUCCESS: Lua script created!"
    echo ""
    echo "Content:"
    cat /tmp/impl-check/scripts/query_tick.lua
    echo ""
    echo "Recent commits:"
    git -C /tmp/impl-check log --oneline -3
else
    echo "No scripts/query_tick.lua found"
    echo "Bundle structure:"
    ls -la /tmp/impl-check/ 2>/dev/null || echo "Clone failed"
fi
rm -rf /tmp/impl-check 2>/dev/null || true
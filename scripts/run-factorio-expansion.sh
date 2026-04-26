#!/bin/bash
# Submit a series of worker tasks to expand the factorio-bundle script library.
# Submits one task per minute, up to TASK_COUNT total, then tails events.
#
# Usage: bash scripts/run-factorio-expansion.sh
# Set CLEAR_PASLOE=1 before shared-service expansion/smoke runs that need a
# clean observation window. Old Pasloe events can otherwise trigger unrelated
# optimizer/implementer chains while this run is still being interpreted.

set -e
cd "$(dirname "$0")/.."

if [ -f .env ]; then
    set -a; source .env; set +a
fi

BUNDLE_URL="${BUNDLE_URL:-https://github.com/morrejssc-hub/factorio-bundle.git}"
TRENNI_URL="${TRENNI_URL:-http://127.0.0.1:9091}"
PASLOE_URL="${PASLOE_URL:-http://127.0.0.1:8080}"
INTERVAL_SECONDS="${INTERVAL_SECONDS:-60}"
TASK_COUNT="${TASK_COUNT:-6}"
CLEAR_PASLOE="${CLEAR_PASLOE:-0}"

if [ "$CLEAR_PASLOE" = "1" ]; then
    echo ">>> Clearing normal Pasloe history before expansion run..."
    ./scripts/deploy-quadlet.sh --clear-pasloe
fi

GOALS=(
    "为 Factorio 服务端编写 scripts/query_power.lua：查询所有电力网络的发电量、消耗量、储能量（蓄电池百分比），按电网 ID 分组输出，支持 rcon 调用"
    "为 Factorio 服务端编写 scripts/query_research.lua：详细列出当前研究中的技术名称与进度百分比、已研究技术总数、以及下一步可立即研究的技术列表（前 10 条），支持 rcon 调用"
    "为 Factorio 服务端编写 scripts/query_trains.lua：统计地图上所有列车的数量、运行状态（自动/手动/停靠）、每个车站当前停靠的列车，以及各列车当前货物，支持 rcon 调用"
    "为 Factorio 服务端编写 scripts/query_pollution.lua：查询地图污染总量、当前进化因子（evolution factor）、各表面的污染分布热点，以及虫子巢穴数量与位置摘要，支持 rcon 调用"
    "为 Factorio 服务端编写 scripts/query_logistics.lua：查询后勤机器人总数、当前执行任务数、等待任务数，以及各后勤网络的机器人充电状态和物流存储箱内容摘要，支持 rcon 调用"
    "为 Factorio 服务端编写 scripts/query_fluids.lua：查询各流体管道/存储罐的流体类型和当前储量，以及石油裂解链（原油→重油→轻油→石油气）各阶段的产出速率，支持 rcon 调用"
)

echo "=== Factorio Bundle Expansion Run ==="
echo "Bundle: $BUNDLE_URL"
echo "Tasks:  $TASK_COUNT (one per ${INTERVAL_SECONDS}s)"
echo ""

SESSION_ID="expand-$(date +%s)"
TASK_IDS=()

for i in $(seq 0 $(( TASK_COUNT - 1 ))); do
    GOAL="${GOALS[$i]}"
    TASK_ID="${SESSION_ID}-task-$((i+1))"

    echo ">>> [$(( i+1 ))/$TASK_COUNT] Submitting: ${GOAL:0:60}…"
    ./scripts/yoitsu --pasloe-url "$PASLOE_URL" submit \
        --bundle-url "$BUNDLE_URL" \
        --workspace-repo "$BUNDLE_URL" \
        --goal "$GOAL" \
        --role worker \
        --task-id "$TASK_ID"
    TASK_IDS+=("$TASK_ID")

    if [ $i -lt $(( TASK_COUNT - 1 )) ]; then
        echo "    (waiting ${INTERVAL_SECONDS}s before next submission…)"
        sleep "$INTERVAL_SECONDS"
    fi
done

echo ""
echo "=== All $TASK_COUNT tasks submitted ==="
echo "Task IDs:"
for tid in "${TASK_IDS[@]}"; do
    echo "  $tid"
done
echo ""
echo ">>> Tailing events (Ctrl-C to stop monitoring)…"
./scripts/yoitsu --pasloe-url "$PASLOE_URL" tail \
    --since now \
    --type-prefix "orchestrator.task"

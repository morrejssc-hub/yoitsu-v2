#!/bin/bash
# Build all yoitsu-v2 container images
# Run from repo root: ./scripts/build-images.sh

set -e
cd "$(dirname "$0")/.."

IMAGE_TAG="${1:-dev}"
PUSH="${2:-}"

cleanup_old_images() {
    echo "=== Cleaning dangling images left by rebuilds ==="
    podman image prune -f
}

echo "=== Building yoitsu-v2 images (tag: ${IMAGE_TAG}) ==="

# Pasloe - event store API
echo ">>> Building pasloe..."
podman build -f pasloe/Dockerfile -t localhost/yoitsu-v2-pasloe:${IMAGE_TAG} .

# Trenni - scheduler + container API
# DEPRECATED: Trenni now runs natively on the host to avoid Podman-in-Podman issues.
# See docs/trenni-host-deploy.md for host installation instructions.
# echo ">>> Building trenni..."
# podman build -f trenni/Dockerfile -t localhost/yoitsu-v2-trenni:${IMAGE_TAG} .

# Coordinator - Agent pod lifecycle manager
echo ">>> Building coordinator..."
podman build -f coordinator/Dockerfile -t localhost/yoitsu-v2-coordinator:${IMAGE_TAG} .

# Runner - Agent pipeline executor
echo ">>> Building runner..."
podman build -f runner/Dockerfile -t localhost/yoitsu-v2-runner:${IMAGE_TAG} .

# Ingress - GitHub webhook receiver
echo ">>> Building ingress..."
podman build -f ingress/Dockerfile -t localhost/yoitsu-v2-ingress:${IMAGE_TAG} .

cleanup_old_images

echo "=== Build complete ==="
podman images | grep yoitsu-v2

if [ -n "$PUSH" ]; then
    echo "=== Pushing images ==="
    for img in pasloe coordinator runner ingress; do
        podman push localhost/yoitsu-v2-${img}:${IMAGE_TAG} ${PUSH}/yoitsu-v2-${img}:${IMAGE_TAG}
    done
fi

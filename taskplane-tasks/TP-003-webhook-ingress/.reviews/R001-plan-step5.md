# Plan Review — TP-003 Step 5

## Findings

1. **Medium: the plan does not specify how the ingress port becomes externally reachable**
   - The prompt says the new quadlet should “listen on port 8090”, but the existing quadlet layout has two distinct patterns:
     - `yoitsu-v2-pasloe.container` runs inside `yoitsu-v2.pod`, and the published port is defined on `deploy/quadlet/yoitsu-v2.pod`.
     - `yoitsu-v2-trenni.container` runs outside the pod and publishes its own port directly.
   - Step 5 only names a new `yoitsu-v2-ingress.container` file and does **not** include `yoitsu-v2.pod` in scope, so the implementation cannot rely on pod-level `PublishPort=8090:8090` unless the plan is expanded.
   - Without an explicit networking choice, it is easy to produce a quadlet that starts but is not actually reachable by the Cloudflare tunnel.
   - The plan should explicitly say one of:
     - ingress is a standalone container with `PublishPort=8090:8090`, or
     - ingress joins the pod **and** Step 5 also updates `yoitsu-v2.pod` to publish 8090.

2. **Medium: the plan assumes a deployable ingress image, but Step 5 does not account for image build support**
   - Existing deployable services all have a Dockerfile and corresponding image build path. Right now the repository has `pasloe/Dockerfile`, `trenni/Dockerfile`, `coordinator/Dockerfile`, and `runner/Dockerfile`, but there is no `ingress/Dockerfile`.
   - `deploy/quadlet/*.container` files also consistently point at local images such as `localhost/yoitsu-v2-pasloe:dev` and `localhost/yoitsu-v2-trenni:dev`, while `scripts/build-images.sh` only builds `pasloe`, `trenni`, `coordinator`, and `runner`.
   - A new quadlet referencing `localhost/yoitsu-v2-ingress:dev` will not be runnable unless the image can actually be built.
   - Even if the implementation chooses to defer the Dockerfile/build-script update to a later step, the plan should say so explicitly; otherwise Step 5 looks complete on paper while remaining non-deployable in practice.

3. **Low: the plan should state whether ingress gets a health check, because the app currently has no `/health` endpoint**
   - `deploy/quadlet/yoitsu-v2-pasloe.container` uses `HealthCmd=curl -sf http://127.0.0.1:8080/health`, which is a natural template to copy.
   - However, `ingress/src/ingress/app.py` currently exposes only `POST /github/webhook`; there is no `/health` route.
   - If Step 5 is implemented by analogy with Pasloe, the resulting health check will fail immediately.
   - The plan should explicitly say either “omit health checks for now” or “add a simple ingress health endpoint before wiring `HealthCmd`”.

## Overall

**Approve with minor clarifications.**

The Step 5 scope is small, but it is underspecified in the two places that matter for a deployment unit: network exposure and image availability. Tightening those points in the plan would make the quadlet implementation straightforward and avoid a “service exists but cannot be reached/run” outcome.

# Plan Review — TP-003 Step 2

## Findings

1. **High: emitting `trigger.external.received` in Step 2 will collide with Trenni’s current trigger path before Step 4 exists**
   - The Step 2 plan says ingress should map GitHub webhooks to `trigger.external.received` and forward them to Pasloe.
   - Today, Trenni already treats every `trigger.external.received` as a task-creation trigger: `trenni.state.apply()` creates a `TaskState`, and `Orchestrator._dispatch()` routes the event to `_handle_trigger()`.
   - The proposed webhook payloads only mention fields like `kind`, `pr_url`, and `head_sha`; they do **not** include the trigger fields (`goal`, `bundle_url`, `role`, etc.) that `_handle_trigger()` expects.
   - So this step is not safe to land independently: live webhook events would likely be mis-consumed as malformed task triggers, creating junk tasks/jobs with empty fields.
   - The plan needs an explicit compatibility story: either land the Trenni consumer change atomically with this step, use a distinct ingress event type until Step 4, or teach Trenni now to distinguish PR notifications from real external triggers.

2. **High: two GitHub mappings are too under-specified to implement safely against real webhook payloads**
   - For `check_suite.completed`, GitHub does not guarantee a single PR URL. The payload uses a `pull_requests` array, and it may be empty depending on how the suite ran. The plan says `kind=ci_failed` with `pr_url`, but does not define how to choose one PR or what to do when no PR association exists.
   - For `pull_request.synchronize`, relying on `mergeable=false` is also weak as written. In webhook payloads, `pull_request.mergeable` is often absent or `null` at delivery time and may require a follow-up GitHub API read if mergeability is truly needed.
   - Without explicit extraction and fallback rules, the implementation will be guesswork and later routing behavior will be inconsistent.
   - The plan should specify the exact fields to inspect, whether outbound GitHub API lookups are allowed, and whether ingress should log/drop events that cannot be resolved to one PR URL.

3. **Medium: the Pasloe forwarding contract is incomplete for a step whose main work is “map and forward”**
   - Step 2 says only “Forward mapped events to Pasloe `POST /events`.”
   - Pasloe append requests require `source_id`, `type`, and `data`. The status checklist mentions “Use a fixed ingress source ID and synchronous Pasloe error handling,” but the plan text does not define the actual `source_id` or the HTTP behavior on Pasloe failure.
   - That matters because the ingress endpoint currently returns `202 Accepted`; if forwarding is synchronous and Pasloe is unavailable, returning success would silently drop webhook information.
   - The plan should explicitly say which `source_id` ingress emits under, whether source registration is needed, and whether Pasloe failures should surface as 5xx so GitHub can retry.

## Overall

**Do not approve Step 2 as written yet.** The main blocker is event-type compatibility: `trigger.external.received` already has a live meaning in Trenni, so introducing a second incompatible payload shape in Step 2 is unsafe. After that is fixed, the plan should pin down the ambiguous GitHub field-mapping rules and the exact Pasloe forwarding behavior.

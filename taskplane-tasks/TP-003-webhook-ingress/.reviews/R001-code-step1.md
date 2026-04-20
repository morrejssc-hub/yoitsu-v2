# Code Review — TP-003 Step 1

## Findings

1. **High: the 1 MB body limit is enforced only after the full request body has already been buffered**
   - In `ingress/src/ingress/app.py`, `github_webhook()` does `body = await request.body()` before `_enforce_body_limit(request, body)` runs.
   - That means the server has already read the entire payload into memory before the limit check happens. For clients that omit or lie about `Content-Length` (for example chunked uploads), the advertised “1 MB body limit” does not actually protect the service from oversized request buffering.
   - This is especially important here because the prompt calls the body cap out as a request safeguard, not just a post-read validation rule.
   - Suggested fix: reject oversized requests before/during body consumption, e.g. by streaming from `request.stream()` with an early cutoff, or by adding middleware that enforces a hard cap while the body is being read.

## Overall

I would not approve Step 1 as complete yet. The package scaffolding is fine, but the payload-size safeguard is not actually effective in the case that matters most, so the security requirement for this step is only partially implemented.

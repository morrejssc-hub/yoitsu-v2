# Plan Review — TP-001 Step 4

## Findings

1. **High: the plan does not explicitly say where the PR URL will be sourced from inside `main.py`**
   - In `coordinator/src/coordinator/main.py`, `_build_published_refs()` currently only receives `bundle_sha` and `git_ref`.
   - The new PR metadata is not part of `AgentResult`; it only exists in the capability finalize events returned by `run_capability_finalize(...)`.
   - Because `coordinator.job.completed` is emitted immediately after finalize, Step 4 should be explicit that the coordinator must capture the returned finalize events in `_stage_finalize()`, extract the PR URL from the `git.pr_opened` event, and then pass that into `published_refs` when emitting `coordinator.job.completed`.
   - If the plan leaves this as just “update `_build_published_refs()` or the finalize flow,” it is too vague: changing `_build_published_refs()` alone cannot work with the current call signature.

2. **Medium: the plan should define the exact `published_refs` entry shape for the PR**
   - `contracts/src/yoitsu_contracts/events.py` defines `published_refs` as `list[dict[str, str]]`, so only string values belong there.
   - That means Step 4 should append something like `{"name": "pull_request", "uri": <pr_url>}` and not try to stuff `pr_number` into the same structure unless it is stringified and there is a clear consumer for it.
   - The plan currently says “include PR URL in `published_refs` when available,” but it should pin down the name/key convention so this does not become ad hoc.

3. **Medium: the plan should acknowledge the current `git.pr_opened` payload shape and make extraction robust**
   - The current git capability fixture emits the PR event as `type="coordinator.capability.completed"`, `data.name="git.pr_opened"`, with `pr_url` and `pr_number` at the top level of `data`.
   - That is different from the more common capability-event pattern where sub-semantics live under `data.details`.
   - Step 4 should therefore say exactly what it will parse. At minimum, it should handle the current shape (`event.data["pr_url"]` when `event.data["name"] == "git.pr_opened"`). If the implementation wants to be future-proof, it can also accept `details.pr_url` as a fallback.

4. **Medium: the step needs targeted tests, not just a later broad pytest run**
   - There is no existing coordinator test covering PR propagation into `published_refs`.
   - This step changes the terminal job metadata emitted by `_stage_finalize()`, so the plan should include at least:
     - a success-path test where finalize events include `git.pr_opened` and `coordinator.job.completed.published_refs` contains the PR URI,
     - a control test where there is no PR event and `published_refs` remains the existing bundle-sha / target-commit set.
   - Without that, the most important behavior of the step is unverified.

## Overall

The direction is correct, but I would **not approve Step 4 as currently stated**. It is still too underspecified about how `main.py` will actually obtain the PR URL, what exact `published_refs` shape will be emitted, and how the change will be regression-tested. Once the plan explicitly routes PR data from `run_capability_finalize(...)` into `coordinator.job.completed` and adds focused tests, this step should be ready.

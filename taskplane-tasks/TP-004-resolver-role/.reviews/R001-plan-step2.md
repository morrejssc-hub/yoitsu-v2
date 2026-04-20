# Plan Review — TP-004 Step 2

## Findings

1. **High: the plan asks the prompt to emit an event the agent cannot currently emit**
   - Step 2 says that if the resolver cannot stay within the mechanical-conflict constraints, it should emit `agent.resolution.abandoned` and exit.
   - In the current runner surface, agents can emit the standard job/LLM/tool events plus `agent.job.requested` through the built-in tools, but there is no generic “emit arbitrary event” tool available to a bundle role (`runner/tools.py`, `contracts/src/yoitsu_contracts/events.py`).
   - There is also no existing `agent.resolution.abandoned` event type in the shared event taxonomy.
   - As written, the prompt would instruct the model to do something that is not implementable from this repo’s current agent/tool contract.
   - The plan should change this to something the runner already supports (for example: exit with a clear terminal summary/status that later steps interpret), or explicitly add the required contract/tooling in a later scoped step.

2. **High: creating only `prompts/resolver.md` is insufficient because `resolver` is not loadable as a role yet**
   - The runner does not infer roles from prompt files; it loads `bundle/roles/<role>.py` and expects a `@role` function returning `JobSpec` (`runner/src/runner/context.py`).
   - `factorio-bundle/roles/` currently has `worker.py`, `optimizer.py`, and `implementer.py`, but no `resolver.py`.
   - That means even if Step 2 creates a strong prompt, any later job launched with `role=resolver` will fail role loading unless a matching role module is added.
   - The overall task prompt’s file scope also omits `factorio-bundle/roles/resolver.py`, so this looks like a real plan gap rather than a missing detail.
   - The plan should explicitly add a step/file for `roles/resolver.py` that points at `prompts/resolver.md` and exposes the intended tools.

3. **Medium: “exit when CI re-passed” is not an actionable prompt instruction with the currently planned tool surface**
   - Step 2 lists exit conditions including “CI re-passed”.
   - But the resolver prompt, as described, only has bash for git operations and the provided PR/failure context. There is no stated mechanism for observing CI status transitions from inside the job.
   - In this architecture, CI failure notifications arrive asynchronously via ingress webhooks and are handled by the orchestrator, not by a long-running agent polling for pass/fail.
   - So the prompt should not imply that the resolver can or should wait for CI to turn green unless the plan also adds a concrete status-check mechanism.
   - A safer prompt contract is: attempt rebase/resolution, push if appropriate, then exit; later webhook events determine whether another resolver run is needed.

## Overall

**Do not approve Step 2 yet.** The prompt concept is directionally right, but the plan currently assumes capabilities that do not exist in the runner contract, and it misses the role module needed to make `resolver` runnable at all. Tighten the step so the prompt only relies on actually available tools/events, and add the missing `factorio-bundle/roles/resolver.py` integration point.

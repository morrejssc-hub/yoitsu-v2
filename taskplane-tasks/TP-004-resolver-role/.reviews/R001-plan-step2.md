# Plan Review — TP-004 Step 2

## Findings

1. **High: the step still needs to remove the non-existent `agent.resolution.abandoned` action from the prompt contract**
   - The task prompt for Step 2 says the resolver should emit `agent.resolution.abandoned` when conflict resolution would require edits outside the conflict markers.
   - That is not something the current runner/bundle surface can do. Bundle roles only get their declared tools, and the built-in tool set is just `bash` and `spawn_job` (`runner/src/runner/tools.py`). There is no generic “emit event” tool.
   - The shared event contract also does not define an `agent.resolution.abandoned` event (`contracts/src/yoitsu_contracts/events.py`).
   - `STATUS.md` does improve the plan by saying Step 2 should “define exit conditions and constraints using existing runner behavior only,” but it should call out explicitly how abandonment is represented so implementation does not drift back to the impossible event.
   - Recommend updating the Step 2 plan to require a normal agent termination with a clear summary/status message that later orchestration can interpret, rather than inventing a new agent event in the prompt.

2. **Medium: “CI re-passed” should not remain an exit condition for a bash-only resolver role**
   - The task prompt still lists “CI re-passed” as one of the resolver prompt’s exit conditions.
   - In the current architecture, CI outcomes arrive asynchronously through GitHub webhooks and are handled by Trenni. The runner does not have a built-in CI-status watcher, and the Step 2 scope only gives the resolver bash plus pre-supplied context.
   - That means the resolver can attempt rebase/resolution, push if appropriate, and then stop — but it cannot reliably wait for or detect a later CI success unless the plan adds a concrete polling/API mechanism, which it currently does not.
   - The safer Step 2 plan is: Stage A succeeds -> push and exit; Stage B succeeds -> push and exit; constraints exceeded -> terminate with an explicit abandoned summary. Any later CI pass/fail should be observed by webhook-driven orchestration, not by the prompt itself.

## Overall

`STATUS.md` has already fixed one major gap by adding `factorio-bundle/roles/resolver.py` to Step 2, so the plan is much closer. I would still **hold approval until the Step 2 plan explicitly rewrites the prompt contract around current runner capabilities**: no invented `agent.resolution.abandoned` event, and no implication that the resolver can wait for CI to turn green from inside the job.

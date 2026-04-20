# Review: Plan for Step 1

I found two plan-level gaps that should be resolved before implementation.

## Findings

### 1. `validate-bundle` is not currently actionable in the separate `factorio-bundle` repo
The prompt/status say the workflow should load `bundle.yaml` via `yoitsu_contracts.bundle.load_bundle_yaml()`, but the plan does not explain how that dependency will exist inside the GitHub Actions runner for the **separate** `factorio-bundle` repository. `yoitsu_contracts` lives in this repo's `contracts/` package, not in `factorio-bundle`, so a plain Python one-liner in the workflow will fail unless the workflow explicitly installs it from somewhere. The implementation plan should state the bootstrap strategy up front: e.g. `actions/setup-python`, then `pip install` a published `yoitsu-contracts` package, or install from a Git URL/subdirectory, or check out the source repo and install `contracts/` locally. Without that, one of the two required jobs is not actually implementable.

### 2. Lua validation toolchain/command needs to be specified, not left as “luacheck or luac -p”
For a workflow file, “install `luacheck` (or use `luac -p`)” is still too vague to review as a concrete plan. On `ubuntu-latest`, neither is guaranteed to be present by default, and the workflow needs a precise setup path and command shape. The plan should choose one approach and spell it out, including how files are enumerated. For example: install `lua5.4` and run `luac -p` against every `scripts/*.lua` file, or install `luacheck` via LuaRocks. This also avoids edge cases where a shell glob with no matches behaves unexpectedly and the job passes without checking anything.

## Verdict

Not ready yet. The plan is directionally correct, but it needs explicit dependency/bootstrap details for the Python bundle-schema check and a concrete Lua validation toolchain before implementation starts.

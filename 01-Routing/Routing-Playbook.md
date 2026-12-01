# Routing Playbook

How the parent picks a child, a model and an effort for a task. Safety rules: [[04-Playbooks/Hard-Invariants]]. Contract: [[AGENTS]].

1. Read the vault `AGENTS.md`, the hard invariants and the project rules. Decide the tier from what the change touches. Secrets, money, live data, permissions and similar consequential boundaries need explicit scope and the Critical gate (`R-REVIEW-01`, `R-LIVE-01`).
2. Use the matching active route in `Routes/`. Run the validator (see Commands) before launching. It resolves each route's logical `plan_role` through `config/providers.json`, checks the model cards and quota data, and returns an eligible `delegate_target` (role, provider id, model, options) or `decision-required`.
3. Quota comes only from `config/providers.json`: set `quota_used_pct` and `quota_updated_at` by hand from your provider's usage page. The default cutoff is 75% consumed (a provider can override it with `threshold_pct`); the cutoff only applies once you enter numbers, because an `unmetered_ready` provider with no data is treated as available. A `strict` provider with missing or stale data (older than `stale_quota_hours`) is ineligible; an `unmetered_ready` provider with no data counts as available. When a provider reports a hard limit, mark it with `--mark-exhausted` so it is skipped until it resets, then clear it.
4. Delegate only where scoped work has a clear return. Use [[04-Playbooks/Subagent-Brief-Template]], a single writer per file or state and disjoint child allowlists.
5. Record the executed model and family from run evidence, never the requested one. Use `unknown` when the runtime does not establish it. Run the acceptance checks and apply [[01-Routing/Recipes/recipe-cross-vendor-review]] to Critical changes.
6. The parent owns shared state, integration and logging. Record each meaningful run with `log_run.py`. Keep secrets out of all logs.

## Commands

Run from the vault root. `python` stands for whatever launches Python 3 on your machine:

    python 04-Playbooks/scripts/route_check.py --all --running-providers none
    python 04-Playbooks/scripts/route_check.py --task critical-review --author-family claude --running-providers none
    python 04-Playbooks/scripts/route_check.py --task standard-review --author-family claude --running-providers none
    python 04-Playbooks/scripts/route_check.py --quotas --running-providers none
    python 04-Playbooks/scripts/log_run.py --help

Quota-failover helpers:

    python 04-Playbooks/scripts/route_check.py --mark-exhausted claude --hours 24
    python 04-Playbooks/scripts/route_check.py --mark-exhausted claude --until 2030-01-01T00:00:00Z
    python 04-Playbooks/scripts/route_check.py --clear-exhausted claude

Pass `--running-providers` with the roles that already have a live session (or `none`). A provider configured with `"single_session": true` is skipped while one is running. Critical and Standard reviews require `--author-family` so a same-family reviewer cannot be routed by omission.

## Hybrid Git commit policy

Default to no auto-commit. Commit only when the owner asks or the repository `AGENTS.md` opts in. The parent owns integration by merge or cherry-pick. A child commits only in its isolated worktree when the brief and repository policy allow it. Never rewrite, squash or force history.

## Route and model cards

The routes, model cards and plan cards shipped here are **examples with placeholder model ids**. Edit them to match the providers and models you actually use. Cards you add start `untested` (see [[99-Templates/Template-Model]]) and are gated: `route_check.py` ignores them until a trial run passes and you set `status: "active"`. The shipped example cards are `active` only so the demo routes work; one example card, [[01-Routing/Models/example-gemini-preview-model]], stays `untested` to show the gate. Task classes are the slugs in `Routes/`; add a route note per task class you want routed. A critical route may set the optional `escalation_effort` (default: the route's `primary_effort`) for its escalation leg.

## Recipes

- [[01-Routing/Recipes/recipe-cross-vendor-review]]
- [[01-Routing/Recipes/recipe-fanout-audit]]
- [[01-Routing/Recipes/recipe-feature-build-pipeline]]

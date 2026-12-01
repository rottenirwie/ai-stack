# Concepts

The vocabulary used across ai-stack, and which file or script owns each idea.

## The control plane

The repo is a **control plane**: Markdown notes plus git, read by both people and agents. It holds the decisions that should outlive a single chat: which model does which kind of work, what the safety rules are, who owns which project right now, and what happened on past runs. The notes are the source of truth; the scripts only read them and (for run logs and exhaustion marks) write the few things they own.

`AGENTS.md` is the agent contract and is kept static (no dates, no status) so tools can cache it. Mutable state lives in `02-Memory/hot.md`. `CLAUDE.md` and `GEMINI.md` are one-line pointers to `AGENTS.md` for tools that look for those names; tools such as Codex that read `AGENTS.md` need no pointer.

## Parent and children

- The **parent** is the session you talk to (you, or your main agent). It plans, writes briefs, delegates, reviews returned work, integrates, updates shared records and logs runs.
- A **child** is a delegated worker that gets one self-contained brief. It reads only `04-Playbooks/child-rules.md`, the brief and the files the brief names, writes only inside its allowlist, and never touches shared records, `main` or live systems.

The split keeps big reads, builds and second opinions out of the parent's context and keeps one writer per file or state. Children are told this in `04-Playbooks/child-rules.md`; the brief fields are in `04-Playbooks/Subagent-Brief-Template.md`.

## Routes, models, plans, recipes, runs

| Note type | Folder | What it says | Who reads it |
| --- | --- | --- | --- |
| Route | `01-Routing/Routes/` | For one task class: primary and fallback `plan_role`, model and effort, plus tier and an optional `escalation_model` | `route_check.py` |
| Model card | `01-Routing/Models/` | One model: id, family, which effort option it takes, which task classes it may serve | `route_check.py` |
| Plan | `01-Routing/Plans/` | One logical role (`claude`, `codex`, `gemini`) and its quota policy, as prose | you |
| Recipe | `01-Routing/Recipes/` | A multi-step orchestration pattern (cross-vendor review, fan-out audit, feature pipeline) | you and your agents |
| Run | `01-Routing/Runs/` | One run log written by `log_run.py` | the Run Scorecard dashboard, your weekly review |

The shipped routes, model ids and plan notes are **examples**. Model ids are placeholders (`example-claude-model`), and nothing here ranks real models. Replace them with what you actually use.

A **task class** is the slug of a route note (`everyday-coding`, `small-build`, `standard-review`, `critical-review`, `deep-research`, `bulk-triage`). A **plan role** is the logical provider name used in routes; `config/providers.json` maps it to a physical `instance_id`, a model family and a quota policy. This indirection lets you swap the account or tool behind a role without touching every route.

### How a route is resolved

`route_check.py` takes a route, resolves each leg's `plan_role` through `config/providers.json`, checks the model card, and checks quota. It returns a delegate target (`plan_role`, `provider_id`, `model`, `options`; the JSON line under each route header, named `delegate_target` in `--json` output) for the primary leg if it is eligible, otherwise the fallback, otherwise `decision-required`. Eligibility depends on:

- **Quota.** A provider at or above its cutoff (default 75% consumed) is `hot` and skipped. A `strict` provider needs fresh quota numbers, so missing or stale data counts as unknown and is ineligible. An `unmetered_ready` provider with no data counts as available.
- **Exhaustion marks.** `exhausted_until` in the config, a recent rate-limit run note, or a hook breadcrumb marks a provider hot until it resets or the cooldown passes.
- **Failover.** `failover_to` names a seat to try only when a provider is genuinely exhausted (hot), never merely unknown.
- **Single session.** A provider with `"single_session": true` is skipped while it is listed in `--running-providers`.

Quota numbers are typed in by you; nothing is fetched from a provider. See [Customizing](customizing.md).

## Hard invariants and anchors

`04-Playbooks/Hard-Invariants.md` holds the safety rules every agent follows: claims, reviews, secrets, research, models, continuity, live surfaces. Each rule has a stable **anchor**, an HTML comment such as `<!-- R-REVIEW-01 -->` followed by a bold `**R-REVIEW-01.**` lead-in. `vault_lint.py --check-anchors` fails if any required anchor is missing, duplicated or empty, so a rule cannot be dropped by accident while the wording stays editable. The required list is `REQUIRED_ANCHORS` in `04-Playbooks/scripts/vault_schema.py`; [Customizing](customizing.md) says how to change it safely.

## Claims

A **claim** says who is currently working on a project, so two agents do not write the same thing. It lives only in the project hub's frontmatter (`03-Projects/<Project>/<Project>-Hub.md`): `owner_claim` (format `owner (provider, thread)`), `claimed` and `last_activity`. Set it before any shared write, never overwrite a live claim, update `last_activity` at each commit or significant action, and release it at handoff. A claim idle for 24 hours is stale, and only its owner releases it. The `Projects-Board.base` dashboard is a read view of the hubs, never the source of truth.

## Review tiers

Review follows what a change touches, not how big it is.

| Tier | Touches | Review |
| --- | --- | --- |
| Small | Contained edits with tests, no secrets, configs or critical surface | Its tests plus the parent's full read of the diff |
| Standard | Ordinary feature or fix work | One fresh-context reviewer from a different family than the author |
| Critical | Security, secrets, money or other live-value surfaces, permissions, races and data loss, rule changes, risky merges | Two `xhigh` reviewers from two different families, neither the author's, then one defend-or-retract round |

`route_check.py --task critical-review --author-family <family>` resolves the two reviewers and returns `decision-required` if it cannot find two eligible ones from different families. If exactly one reviewer is out of usage, it can offer a clearly labelled same-family stand-in that the parent must re-verify finding by finding. See `R-REVIEW-01` to `R-REVIEW-04` in the invariants and `01-Routing/Recipes/recipe-cross-vendor-review.md`.

Reviewers over-rate severity, so the parent re-grades each finding, and a disputed finding goes back to its reviewer once.

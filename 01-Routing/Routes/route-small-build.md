---
type: "route"
task_class: "small-build"
status: "active"
tier: "small"
primary_plan_role: "codex"
primary_model: "example-codex-model"
primary_effort: "medium"
primary_extra_options: ""
fallback_plan_role: "claude"
fallback_model: "example-claude-light-model"
fallback_effort: "medium"
fallback_extra_options: ""
escalation_model: ""
quota_cost_tier: "low"
write_policy: "single-writer"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/route"
---

# Route Small builds, tests or boilerplate

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

A bounded build, test or boilerplate change in an isolated worktree.

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task small-build --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Give an exact write allowlist. Secrets, configs and live surfaces are out of scope. Return the diff summary and test results.

## Notes

The parent reads the full diff, including assertion changes and scope creep, before integration (`R-REVIEW-04`).

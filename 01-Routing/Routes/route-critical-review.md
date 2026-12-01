---
type: "route"
task_class: "critical-review"
status: "active"
tier: "critical"
primary_plan_role: "claude"
primary_model: "example-claude-model"
primary_effort: "xhigh"
primary_extra_options: ""
fallback_plan_role: "codex"
fallback_model: "example-codex-frontier-model"
fallback_effort: "xhigh"
fallback_extra_options: ""
escalation_model: "example-gemini-model"
escalation_effort: "xhigh"
quota_cost_tier: "high"
write_policy: "read-only"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/route"
---

# Route Critical cross-family review

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

Mandatory two-family `xhigh` review for security, secrets, money or live-value surfaces, authority, async races, data loss, rule changes, or a risky merge (`R-REVIEW-01` in [[04-Playbooks/Hard-Invariants]]).

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task critical-review --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Read-only. Report correctness defects only, skip style; for each finding state the severity, failing path, evidence and a concrete fix.

## Notes

Pass `--task critical-review --author-family <claude|codex|gemini>`. The panel is the primary, fallback and escalation legs from three different families, minus the author's family; at least two must be eligible or the result is `decision-required`. Follow [[01-Routing/Recipes/recipe-cross-vendor-review]].

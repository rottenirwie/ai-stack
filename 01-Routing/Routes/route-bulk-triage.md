---
type: "route"
task_class: "bulk-triage"
status: "active"
tier: "light"
primary_plan_role: "gemini"
primary_model: "example-gemini-light-model"
primary_effort: "medium"
primary_extra_options: ""
fallback_plan_role: "claude"
fallback_model: "example-claude-light-model"
fallback_effort: "medium"
fallback_extra_options: ""
escalation_model: ""
quota_cost_tier: "low"
write_policy: "read-only"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/route"
---

# Route Bulk scanning and triage

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

Read-only inventory and prioritization across a defined corpus.

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task bulk-triage --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Give input boundaries. Return evidence paths, priorities and unknowns.

## Notes

Keep the corpus bounded and ask for a digest, never a dump.

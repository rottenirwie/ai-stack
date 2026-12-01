---
type: "route"
task_class: "everyday-coding"
status: "active"
tier: "standard"
primary_plan_role: "claude"
primary_model: "example-claude-model"
primary_effort: "high"
primary_extra_options: ""
fallback_plan_role: "gemini"
fallback_model: "example-gemini-model"
fallback_effort: "high"
fallback_extra_options: ""
escalation_model: ""
quota_cost_tier: "medium"
write_policy: "single-writer"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/route"
---

# Route Everyday coding and planning

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

Routine coding or a bounded implementation plan.

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task everyday-coding --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Return the changed paths or the plan, the checks you ran, and remaining unknowns.

## Notes

Everyday default. Use a heavier route for large refactors. Edit the roles and models to match your providers.

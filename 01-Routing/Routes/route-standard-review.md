---
type: "route"
task_class: "standard-review"
status: "active"
tier: "standard"
primary_plan_role: "gemini"
primary_model: "example-gemini-model"
primary_effort: "high"
primary_extra_options: ""
fallback_plan_role: "codex"
fallback_model: "example-codex-model"
fallback_effort: "high"
fallback_extra_options: ""
escalation_model: ""
quota_cost_tier: "medium"
write_policy: "read-only"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/route"
---

# Route Standard review

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

One fresh-context reviewer for Standard-tier changes (`R-REVIEW-04`). Anything that touches a Critical surface goes to [[01-Routing/Routes/route-critical-review]] instead.

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task standard-review --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Read-only. Report correctness defects only, skip style; for each, the failing path and evidence. The parent re-grades severity (`R-REVIEW-03`).

## Notes

Pass `--author-family <claude|codex|gemini>`; the flag is required so a same-family reviewer cannot be routed by omission. One reviewer, one round. Related: [[01-Routing/Recipes/recipe-cross-vendor-review]].

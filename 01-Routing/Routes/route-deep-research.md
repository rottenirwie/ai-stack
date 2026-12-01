---
type: "route"
task_class: "deep-research"
status: "active"
tier: "standard"
primary_plan_role: "gemini"
primary_model: "example-gemini-model"
primary_effort: "high"
primary_extra_options: ""
fallback_plan_role: "claude"
fallback_model: "example-claude-model"
fallback_effort: "medium"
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

# Route Deep research or repository audit

> EXAMPLE — edit to match the models you actually have. The model ids are placeholders; see [[01-Routing/Models/example-claude-model]].

## When to use

A scoped investigation that needs source triangulation.

## Primary / Fallback

Use the logical roles and the explicit model and effort above. Resolve the launch with `python 04-Playbooks/scripts/route_check.py --task deep-research --running-providers none` and follow [[01-Routing/Routing-Playbook]].

## Brief & output contract

Name exact inputs. Public sources require an explicit research grant (`R-RESEARCH-01`). Return source URLs, short quotes and verified repository anchors.

## Notes

Use [[01-Routing/Recipes/recipe-fanout-audit]] when the audit splits into independent slices.

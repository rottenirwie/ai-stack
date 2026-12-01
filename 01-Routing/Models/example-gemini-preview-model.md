---
type: "model"
status: "untested"
model_id: "example-gemini-preview-model"
display_name: "Example Gemini Preview Model"
plan_role: "gemini"
model_family: "gemini"
model_tier: "frontier"
effort_option: "thinking_level"
default_effort: "high"
quota_cost_tier: "high"
best_for: "Trial candidate: not routed until a trial passes"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/model"
---

# Model Example Gemini Preview Model

> EXAMPLE — edit to match the models you actually have. This card is deliberately `untested` to show the gate: `route_check.py` skips any card whose `status` is not `active`, and the Trial Watchlist view in [[00-Bases/Model-Lineup.base|Model Lineup]] lists it.

## Strengths

A stand-in for a new model you have not tried yet. Nothing here is a claim about quality.

## Effort Dial Guide

Unknown until trialled. Start with the card's `default_effort` and record what you observe.

## When NOT to Use

Always, until a trial run passes and you set `status: "active"`. Reference it from a route only after that. See [[01-Routing/Routing-Playbook]].

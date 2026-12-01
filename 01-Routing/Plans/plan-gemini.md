---
type: "plan"
status: "active"
plan_role: "gemini"
display_name: "Gemini"
model_family: "gemini"
quota_policy: "unmetered_ready"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/plan"
---

# Plan Gemini

> EXAMPLE — edit to match the models you actually have. A plan note describes one logical provider role; it carries no credentials.

The logical role `gemini` maps to `providers.gemini` in `config/providers.json` (copy `config/providers.example.json`). Set the real provider settings, `quota_used_pct` and `quota_updated_at` there, never here.

Quota policy `unmetered_ready` (matching `config/providers.example.json`): the role is eligible without quota data, but fresh `quota_used_pct` data and `exhausted_until` marks are still honoured, so the 75% cutoff applies once you enter numbers. Switch the provider to `strict` in your config if you want fresh data required before the role is eligible.

Follow [[01-Routing/Routing-Playbook]] for readiness and quota checks.

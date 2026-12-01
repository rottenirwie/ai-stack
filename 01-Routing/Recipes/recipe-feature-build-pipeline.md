---
type: "recipe"
status: "active"
recipe_id: "feature-build-pipeline"
tier: "standard"
quota_cost_tier: "medium"
write_policy: "single-writer"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/recipe"
---

# Feature build pipeline

1. Establish scope, ownership, acceptance and tier. Freeze the base and name a single writer per path, with disjoint allowlists for independent writers.
2. Run `python 04-Playbooks/scripts/route_check.py --all --running-providers none`. Use verified active models and the 75% default quota cutoff.
3. Implement within scope and run focused checks at the normal entry points. The parent reads every small-build diff in full and verifies the isolated worktree stayed within its allowlist.
4. Apply the review tier for the surfaces actually touched. For Critical changes use [[01-Routing/Recipes/recipe-cross-vendor-review]]; for Standard use [[01-Routing/Routes/route-standard-review]]. Recheck the exact result before integration.
5. Follow the commit policy in [[01-Routing/Routing-Playbook]]. The parent owns the integration commit, shared status and run log.

Route: [[01-Routing/Routes/route-everyday-coding]] · [[01-Routing/Routes/route-small-build]]

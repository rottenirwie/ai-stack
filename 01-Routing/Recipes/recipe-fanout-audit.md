---
type: "recipe"
status: "active"
recipe_id: "fanout-audit"
tier: "standard"
quota_cost_tier: "medium"
write_policy: "read-only"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/recipe"
---

# Fan-out audit

1. Freeze the input revision, scope and read-only boundaries. Assign independent slices and exact inputs. If any report files are shared, appoint one writer with disjoint paths for every child.
2. Run `python 04-Playbooks/scripts/route_check.py --all --running-providers none`. Use verified active models and the 75% default quota cutoff.
3. Ask each child for an evidence-backed finding, its impact, the source anchor and remaining uncertainty. Merge duplicate findings and confirm the decisive ones against the exact revision.
4. Apply [[01-Routing/Recipes/recipe-cross-vendor-review]] if the audit turns into a Critical change. The parent records and integrates the resulting changes under the commit policy in [[01-Routing/Routing-Playbook]].

Route: [[01-Routing/Routes/route-deep-research]]

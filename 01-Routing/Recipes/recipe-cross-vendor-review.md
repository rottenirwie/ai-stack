---
type: "recipe"
status: "active"
recipe_id: "cross-vendor-review"
tier: "critical"
quota_cost_tier: "high"
write_policy: "read-only"
confidence: "low"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "routing/recipe"
---

# Cross-vendor review

1. Set the tier from what the change touches. A Critical change needs two independent read-only reviews against the exact same revision and acceptance contract.
2. Select two distinct executed model families, each different from the author's family (or the labelled same-family `xhigh` emergency stand-in when one reviewer is out of usage and the parent re-verifies every finding against the source, per `R-REVIEW-01`). Verify the actual family from run evidence; a run whose executed family is unknown does not count. Check the active model cards and the 75% default quota cutoff.
   Resolve both reviewers with `python 04-Playbooks/scripts/route_check.py --task critical-review --author-family <claude|codex|gemini> --running-providers none` and launch exactly the returned `reviewers`.
3. Ask for correctness defects only. Each finding identifies the file and line at the reviewed revision, the failing path or reproduction, severity rationale, evidence and a proposed correction.
4. Run one defend-or-retract round. Share disputed findings and counter-evidence once. Each reviewer defends with evidence or retracts. The parent resolves what remains, records the evidence, and verifies fixes before integration. If eligible reviews are unavailable, report the missing gate instead of proceeding.

Routes: [[01-Routing/Routes/route-critical-review]] · Rules: [[04-Playbooks/Hard-Invariants]]

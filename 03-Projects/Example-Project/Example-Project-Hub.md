---
type: "project_hub"
project: "Example Project"
area: "Example"
status: "active"
machine: "example-machine"
repo_path: "/path/to/example-project"
canonical_handoff: ""
owner_claim: "Unclaimed"
claimed: ""
last_activity: ""
next_action: "Copy this hub for a real project, then replace every placeholder."
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "project/hub"
---

# Project: Example Project

An example hub. Copy [[99-Templates/Template-Project-Hub]] for each real project and delete this one when you no longer need the pattern.

## Goal
*(What done looks like, in one or two sentences.)*

## Current State & Claim
The claim lives only in this note's frontmatter (`R-CLAIM-01`): set `owner_claim` to `owner (provider, thread)` plus `claimed` and `last_activity` timestamps before any shared write, and release it at handoff. A claim idle for 24 hours is stale and only the owner releases it.

## Guardrails
- Name the project's own "never" list here (secret-bearing paths, live systems, deploy targets) and keep it in full (`R-LIVE-01`, `R-SECRET-01`).
- No auto-commit unless the owner asks or the project's `AGENTS.md` opts in.

## Key Links
- Repo: `repo_path` above · Rules: [[04-Playbooks/Hard-Invariants]] · Routing: [[01-Routing/Routing-Playbook]]

## Open Tasks
- *(task, owner, state)*

## Notes linking here
![[00-Bases/Project-Backlinks.base]]

---
type: "playbook"
status: "active"
topic: "global-pointer"
last_verified: 2026-12-01
verification: "unverified"
tags:
  - "playbook/pointer"
---

# Global Pointer

Paste this short text into your tool's global instruction file (the one every session loads) and replace `<vault>` with the path to this vault. Keep it under 2 KB: it is read on every session.

---

If you are a child task, read ONLY `<vault>/04-Playbooks/child-rules.md` and follow it with your brief. Stop here.

For parent tasks, read `<vault>/AGENTS.md` and `<vault>/04-Playbooks/Hard-Invariants.md` before acting. Follow the project `AGENTS.md` and the authorized task scope.

`python` stands for whatever launches Python 3 on your machine. Before delegating, run `python <vault>/04-Playbooks/scripts/route_check.py --all --running-providers none` and use the matching route. Log material runs with `python <vault>/04-Playbooks/scripts/log_run.py --help`. Enforce the 75% quota cutoff and use the executed model family for review and logging.

One writer per file or state, with disjoint allowlists. No auto-commit unless the owner asks or the repo opts in; never rewrite, squash or force history. Critical changes need two `xhigh` reviewers from families different from the author's, with one defend-or-retract round.

Keep credentials, tokens, API keys and auth files out of reads, output, logs and copies.

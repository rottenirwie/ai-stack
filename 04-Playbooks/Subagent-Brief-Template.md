# Subagent Brief Template

Give each child a self-contained brief. Start with this first line verbatim, using paths relative to the vault root (or the absolute vault path if the child runs elsewhere):

    You are a child task. Read 04-Playbooks/child-rules.md, then <repo>/AGENTS.md.

Then fill in the fields:

    Role: <implementer / reviewer / researcher>
    Parent and integration owner: <name>
    Outcome: <one checkable result>
    Source: <checkout or worktree path>, branch <name>, base SHA <sha>, head SHA <sha if reviewing>
    Inputs: <exact paths, revisions, evidence and decisions>
    Concurrent work: <other writers and the paths they own>
    Write allowlist: <exact files, or none: read-only>. Give parallel writers disjoint paths.
    Research access: <none / web search and public pages allowed>
    Tier, model and effort: <tier>, <resolved model>, <explicit effort option>
    Contract: <interfaces, units, invariants and behavior to preserve>
    Assumptions: <claim, source or revision, observed / inferred / untested>
    Acceptance: <requirement, check and expected result>
    Run: <smallest relevant commands>
    Budget: <stop condition>
    Return: <changed files or report, exact checks and results, caveats, integration step>
    Parent owns: <integration, shared status, run logging and any separately authorized live checks>

For inputs over 2,000 tokens, point to the exact file and section instead of pasting it. If a child cannot read your folder, give it the exact excerpt instead.

## By role

- **Critical reviewer:** correctness defects only. Give file and line at the reviewed revision, failing path or reproduction, evidence, severity rationale and proposed correction. Use the exact diff and the invariants. Join one defend-or-retract round ([[04-Playbooks/Hard-Invariants]], `R-REVIEW-03`).
- **Researcher:** each decisive claim needs an opened source URL, a short quote, a date and a status (confirmed, reported or unknown). Use file and revision anchors for repository claims. The parent spot-checks decisive evidence.
- **Worktree implementer:** specify the branch, line endings, indentation, the relevant tests and who owns commits. Include the intended commit first line only if the child is explicitly authorized to commit.
- **Small-build child:** small job only, isolated worktree, exact write allowlist. Exclude secrets, configs and live surfaces. The parent reads the full diff, including every assertion change.

Keep live systems, uploads, `main` and shared state out of the brief's write scope. The parent records the result once.

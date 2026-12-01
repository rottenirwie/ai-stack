# Skills Index

A place to record which agent skills you use and where they live. The parent owns skill setup; children use only what their brief names.

## Scope

- **Global skills:** keep the shared startup and routing skills lean and the same across projects. Prefer a few short skills over many overlapping ones.
- **Vault skills:** skills used only for vault work (for example note-editing helpers) belong in a git-ignored folder inside the vault, such as `.claude/skills` or `.agents/skills`.
- **Project skills:** skills for one codebase live with that project and are linked into its workspace.
- **On-demand skills:** keep rarely used specialist skills out of the always-discoverable list and load them when a task needs them.

## Skill description budget

Every always-discoverable skill adds its description to each session's prompt. Keep the combined descriptions short and specific, and check the active tool's skill list after any change, because installing a skill locally does not prove the tool can see it.

## Your skills

List them here, one line each: name, scope (global, vault, project or on-demand), where it is installed, and what it is for.

- *(none yet)*

See also [[04-Playbooks/Subagent-Brief-Template]] and [[04-Playbooks/child-rules]].

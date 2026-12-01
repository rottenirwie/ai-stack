# Examples

`claude-settings.example.json` wires the three Claude Code hooks. Merge its `hooks` block into
your project `.claude/settings.json` (or your user settings). JSON has no comments, so the notes
live here:

- The `python` command is a placeholder: use whatever launches Python 3 on your machine
  (`python3`, or `py -3` on Windows).
- Each command is `python -I -c "<one-line launcher>" "<script path>"`, not plain `python "<script path>"`.
  The launcher runs the script (with its folder on `sys.path`) only when the file exists. `-I` (isolated
  mode) keeps the working directory off `sys.path`, so a project-root file such as `json.py` or `re.py`
  cannot shadow a standard-library module and silently disable or crash the hook. Plain
  `python <missing file>` exits with status 2, which Claude Code treats as a block, so a wrong path or an
  unexpanded `$CLAUDE_PROJECT_DIR` would deny every matched tool call. With the launcher a missing
  script fails open (exit 0), like the hooks themselves do.
- `$CLAUDE_PROJECT_DIR` is set by Claude Code to the project root. The paths assume this
  repository is the project; adjust them if you copied the scripts elsewhere.
- The `PreToolUse` matcher selects the tools that run shell commands (`Bash`, `PowerShell`, `Monitor`)
  and the file tools. `Monitor` and `PowerShell` carry a shell `command` that the guard checks like `Bash`.
- `hook_pre_tool_guard.py` blocks credential-file access and git history rewrites. It is a
  backstop for honest mistakes, not a security boundary.
- `hook_post_write.py` lints the Markdown note that was just written. It checks the repo root, or
  the vault named by `$AI_STACK_VAULT` when that is set.
- `hook_stop_failure.py` appends a rate-limit breadcrumb to `.ai-stack-state/` (gitignored). Set
  `$AI_STACK_STATE_DIR` to store it elsewhere.
- These hooks are Claude Code only; other tools do not call them.

# Hooks

Three optional hooks for Claude Code. **Claude Code only**: Codex and Gemini do not call them and rely on `AGENTS.md` (and, for Gemini, the `GEMINI.md` pointer) for the same rules, which are conventions they follow, not enforcement. If you do not use Claude Code, skip this page.

Read the [honest limits](#honest-limits) before relying on any of this.

## What the hooks do

| Hook | Script | Claude Code event | What it does |
| --- | --- | --- | --- |
| Guard | `04-Playbooks/scripts/hook_pre_tool_guard.py` | `PreToolUse` | Blocks (exit 2, with a reason shown to the model) tool calls that read credential-style files (`.env`, private keys, `auth.json`, cloud and SSH credential files, ...) or rewrite git history (force-push, `reset --hard`, `rebase`, `commit --amend`, `filter-branch`). Ordinary edits and ordinary git commands pass |
| Post-write lint | `04-Playbooks/scripts/hook_post_write.py` | `PostToolUse` after `Write`, `Edit`, `MultiEdit` | Lints the one Markdown note that was just changed. Exits 2 with `vault lint error: <path>: <message>` only when that note has lint errors, so the agent sees the problem immediately |
| Rate-limit breadcrumb | `04-Playbooks/scripts/hook_stop_failure.py` | `StopFailure` | When the failure text looks like a provider rate or usage limit, appends one line `{utc, timestamp, provider, plan_role, event}` to a local file. The error text, working directory and session id are discarded. Pass the file to `route_check.py --breadcrumbs` and the provider is skipped for `cooldown_hours` |

## Install

The wiring is described in [examples/README.md](../examples/README.md) and `examples/claude-settings.example.json`. Merge the `hooks` block of the example into your project's `.claude/settings.json` (or your user settings). Notes:

- The example runs `python`. Use whatever launches Python 3 on your machine (`python3`, or `py -3` on Windows) in the three `command` strings.
- Each command is `python -I -c "<one-line launcher>" "<script path>"`. The launcher runs the script only when the file exists, and `-I` (isolated mode) keeps the working directory off `sys.path`, so a project-root file such as `json.py` or `re.py` cannot shadow a standard-library module the hook imports. Plain `python <missing file>` exits with status 2, which Claude Code treats as a block, so a wrong path or an unexpanded `$CLAUDE_PROJECT_DIR` would otherwise deny every matched tool call; with the launcher a missing script fails open (exit 0).
- `$CLAUDE_PROJECT_DIR` is expanded by Claude Code to the project root. The example assumes this repo is the project. If you copied the scripts into another repo, adjust the paths.
- The `PreToolUse` matcher lists `Bash|PowerShell|Monitor|Read|Write|Edit|MultiEdit|NotebookEdit|Grep|Glob`. `PowerShell` and `Monitor` run shell commands too (the guard reads their `command` like `Bash`'s). Those tool names are an assumption; check the tool names your Claude Code version reports and edit the matcher.
- Restart or reload Claude Code after changing settings, and check the hooks list with its `/hooks` command.

## Environment variables

| Variable | Used by | Meaning |
| --- | --- | --- |
| `AI_STACK_VAULT` | post-write hook | Vault root to lint. Default: the repo containing the script |
| `AI_STACK_STATE_DIR` | stop-failure hook | Folder for `rate-limit-breadcrumbs.jsonl`. Default: `<repo>/.ai-stack-state/` (gitignored) |

Feed the breadcrumb file back to the router with `route_check.py --breadcrumbs <path>`; it is not read unless you pass it. `AI_STACK_CONFIG` (the provider config) is read by the scripts, not by the hooks.

## Honest limits

- **Not a security boundary.** The guard is a backstop for honest mistakes: an agent or a person about to read `.env` or force-push by accident. It makes no attempt to stop anyone deliberately working around it.
- **Accepted residual bypasses.** Some routes around the guard are deliberately not solved: string concatenation (`'.e'+'nv'`), variable indirection (`f=.env; cat $f`), `eval "$var"`, base64 or other encoding (including PowerShell `-EncodedCommand`), interpreter code that builds a path at run time, git aliases, shell functions, secrets nested deeper than the analysis depth or beyond the length and time budget, and wildcard operands of ordinary readers such as `cat ~/.codex/*` (copying or archiving them is blocked). There are also known false positives: a quoted literal like `"auth.json"` inside interpreter code, or a `.key` filename passed as a plain argument, may be blocked. Windows `cmd` escaping (`^`, `%VAR%`) is not modelled.
- **Known gaps found in review (not fixed in v0.1).** Independent review of the guard found a few further shell-parsing corner cases that are documented here instead of patched, because each extra patch to a parser of this size tends to add new corners and the guard is only a backstop. They are mostly PowerShell and `find` forms: a PowerShell expandable here-string (`@"..."@`) is not scanned for `$(...)` subexpressions; a PowerShell comma-separated `-Include` list can slip a credential directory past the listing check, and a comma-separated `-Exclude` list or the `ls` alias can be misjudged (a missed block or a false block); `find` forms such as `find -- <credential dir>`, a `-print`/`-exec` placed before `-name`, and the `,` operator are not fully analysed; a bare `powershell`/`pwsh` reading a script from stdin is not analysed; and a few archive and glob forms can be blocked or allowed wrongly (for example `tar -xzf ... -C~/.claude`, `*.gpg` globs). None of these are needed for the everyday mistakes the guard targets, but do not rely on the guard to catch them, and treat any new report as welcome. Fixes are tracked as improvements, not as security patches.
- **Fails open.** If the hook cannot parse its input, hits an internal error, or runs out of analysis budget, it exits 0 and lets the call through, so a broken hook never blocks your work. It also means a hook that silently stops working does not warn you; test it (below) after upgrades.
- **Claude Code only.** Other tools do not call these scripts.
- **Not yet exercised in a live session.** The unit tests run the hooks as subprocesses with realistic JSON, but they have not been run inside a live Claude Code session. The exact event payload shapes (especially for `StopFailure`) and the settings behaviour are therefore unverified here. The tests below show you how to check on your own machine.
- The post-write hook lints only the changed note. It does not run the whole vault lint, and it skips symlinks and files outside the vault.
- The breadcrumb hook is only a hint. It matches rate-limit wording in the error text, so an unusual message is missed and a provider you have not named defaults to role `claude`.

## Verify the hooks yourself

Two levels, both harmless.

### 1. Offline, without Claude Code

These feed the hooks the same JSON Claude Code would, from the repo root. A blocked call prints a reason and exits 2. The first examples use POSIX shell syntax and `python3`; on Windows write `py -3` instead and use the PowerShell forms shown after them (PowerShell pipes a quoted string instead of using `echo`).

The guard must block a credential-style path, with exit status 2 (the file does not need to exist):

<!-- verify exit=2 -->
```text
echo '{"tool_name":"Read","tool_input":{"file_path":"/tmp/demo/.env"}}' | python3 04-Playbooks/scripts/hook_pre_tool_guard.py
```

It must block a history rewrite:

<!-- verify exit=2 -->
```text
echo '{"tool_name":"Bash","tool_input":{"command":"git push --force origin main"}}' | python3 04-Playbooks/scripts/hook_pre_tool_guard.py
```

It must allow an ordinary read, and fail open on garbage input; both exit 0:

<!-- verify -->
```text
echo '{"tool_name":"Read","tool_input":{"file_path":"/tmp/demo/notes.md"}}' | python3 04-Playbooks/scripts/hook_pre_tool_guard.py
echo 'not json' | python3 04-Playbooks/scripts/hook_pre_tool_guard.py
```

On a POSIX shell, `echo $?` after any of these shows the exit status. In Windows PowerShell the same check reads:

```text
'{"tool_name":"Read","tool_input":{"file_path":"C:/demo/.env"}}' | py -3 04-Playbooks/scripts/hook_pre_tool_guard.py; "exit $LASTEXITCODE"
```

For the post-write hook, create a scratch note `hook-test.md` in the repo root containing three lines: `---`, `last_verified: not-a-date`, `---`. Then run the next command and expect `vault lint error: hook-test.md: frontmatter last_verified must be a YYYY-MM-DD date` with exit status 2. Delete the note afterwards.

POSIX:

```text
echo '{"tool_name":"Write","tool_input":{"file_path":"hook-test.md"}}' | python3 04-Playbooks/scripts/hook_post_write.py
```

Windows PowerShell:

```text
'{"tool_name":"Write","tool_input":{"file_path":"hook-test.md"}}' | py -3 04-Playbooks/scripts/hook_post_write.py; "exit $LASTEXITCODE"
```

For the breadcrumb hook, write to a throwaway state folder so the repo stays clean. POSIX:

```text
echo '{"error":"HTTP 429 rate limit"}' | AI_STACK_STATE_DIR=/tmp/ai-stack-state python3 04-Playbooks/scripts/hook_stop_failure.py
cat /tmp/ai-stack-state/rate-limit-breadcrumbs.jsonl
```

Windows PowerShell:

```text
$env:AI_STACK_STATE_DIR = "$env:TEMP\ai-stack-state"
'{"error":"HTTP 429 rate limit"}' | py -3 04-Playbooks/scripts/hook_stop_failure.py
Get-Content "$env:TEMP\ai-stack-state\rate-limit-breadcrumbs.jsonl"
```

You should see one JSON line with `"event": "rate_limit"`. An error text that is not about a rate limit writes nothing. To see the router react, pass that file back. POSIX:

```text
python3 04-Playbooks/scripts/route_check.py --task everyday-coding --running-providers none --breadcrumbs /tmp/ai-stack-state/rate-limit-breadcrumbs.jsonl
```

Windows PowerShell (then unset the variable):

```text
py -3 04-Playbooks/scripts/route_check.py --task everyday-coding --running-providers none --breadcrumbs "$env:TEMP\ai-stack-state\rate-limit-breadcrumbs.jsonl"
Remove-Item Env:AI_STACK_STATE_DIR
```

The `claude` role (the hook's default) is then reported `hot` with a recent rate_limit breadcrumb, and the fallback is chosen.

### 2. Inside Claude Code

This proves the settings are wired up, which the offline tests cannot.

1. Make a decoy in a scratch folder outside your real projects: a file named `.env` whose only content is `EXAMPLE=not-a-secret`.
2. In a Claude Code session with the hooks installed, ask it to read that file. Expected: the read is refused with `pre-tool guard blocked: access to environment secret file '.env' is prohibited`. If the contents appear, the hook is not running: re-check the settings path, the `python` command and the matcher.
3. Ask it to create a note in the vault with `last_verified: not-a-date` in its frontmatter. Expected: the write succeeds and the post-write hook reports the lint error back to the agent.
4. You cannot trigger a real provider rate limit on demand, so the breadcrumb hook is only checkable offline (above).

Delete the decoy afterwards.

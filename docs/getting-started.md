# Getting started

Goal: from a fresh copy of the repo to your first logged run, in roughly 15 minutes (an estimate, not a measurement: the commands take seconds, most of the time goes on writing and reviewing your first brief). Follow the steps in order and run every command from the repo root. Commands are shown twice: Windows (`py -3`) and macOS / Linux (`python3`). Use the one for your machine.

You need Python 3 (tested locally on 3.13, 3.14 and 3.12; see the CI workflow for the versions it targets). Git is optional but recommended, and Obsidian is optional.

## 1. Get the repo and open it as your vault

Clone or download the repo and, if you like, rename the folder. You can use the folder itself as your vault: open it in Obsidian, or just in your editor. Nothing here needs Obsidian except the `00-Bases/` dashboards.

To add ai-stack to a vault you already have instead, copy `00-Bases/` through `99-Templates/` (only the folders you want), the root notes `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` and `Home.md`, and `config/` into it. Keep the scripts at `04-Playbooks/scripts/` of the vault: they locate the vault as two folders above themselves. If you already have an `AGENTS.md`, merge by hand and keep the Subagent Routing Contract section.

Check that Python works:

Windows:

```text
py -3 --version
```

macOS / Linux:

```text
python3 --version
```

## 2. Create your local config

`config/providers.example.json` lists three placeholder providers (`claude`, `codex`, `gemini`). Copy it to `config/providers.json`, which is gitignored:

Windows:

<!-- verify-copy:win -->
```text
copy config\providers.example.json config\providers.json
```

macOS / Linux:

<!-- verify-copy:posix -->
```text
cp config/providers.example.json config/providers.json
```

The example is ready to use as it is. Edit `machine_id` (it becomes part of run-log file names). Keep all three example roles even if you only use some of those tools: the routes and model cards name them, and removing one breaks them. To stop work being routed to a tool you do not have, set that provider's `"quota_policy": "strict"` in `config/providers.json` and give it no quota data; it then counts as unknown and is skipped (details in [Customizing](customizing.md#parking-a-provider-you-do-not-have)). [Customizing](customizing.md) explains every field.

Optional: to keep the config outside the repo (for example one file per machine), point the `AI_STACK_CONFIG` environment variable at it. Every script reads it before falling back to `config/providers.json`. In PowerShell: `$env:AI_STACK_CONFIG = "C:\Users\someone\ai-stack\providers.json"`. In a POSIX shell: `export AI_STACK_CONFIG=/home/me/ai-stack/providers.json`. If the file is missing, the scripts print one line that names `config/providers.example.json` and stop.

## 3. Check the routes

Windows:

<!-- verify-copy:win -->
```text
py -3 04-Playbooks/scripts/route_check.py --all --running-providers none
```

macOS / Linux:

<!-- verify-copy:posix -->
```text
python3 04-Playbooks/scripts/route_check.py --all --running-providers none
```

For each task class (the six notes in `01-Routing/Routes/`) you get a line such as `everyday-coding: primary`, a JSON line (called `delegate_target` in `--json` output) with the role, provider id, model and effort, and the state of the primary and fallback providers. `--running-providers none` says no provider currently has a live session; pass the roles that do (for example `claude`) if you want single-session providers skipped.

Two results worth knowing:

- `available_unmetered` means the provider is ready and you have entered no quota data for it. The example config uses `quota_policy: "unmetered_ready"` so a first run works without any quota numbers.
- `decision-required` for the review classes is expected: a reviewer must come from a different model family than the author, so tell the router who wrote the change:

Windows:

<!-- verify-copy:win -->
```text
py -3 04-Playbooks/scripts/route_check.py --task critical-review --author-family claude --running-providers none
```

macOS / Linux:

<!-- verify-copy:posix -->
```text
python3 04-Playbooks/scripts/route_check.py --task critical-review --author-family claude --running-providers none
```

You get a `critical-panel` of two reviewers, neither from the claude family.

## 4. Write a brief

A brief is the self-contained message you give a child agent. Open `04-Playbooks/Subagent-Brief-Template.md`, copy the fields into a scratch file (or straight into your agent tool), and fill them in. The first line is fixed:

```text
You are a child task. Read 04-Playbooks/child-rules.md, then <repo>/AGENTS.md.
```

A small filled-in example:

```text
Role: implementer
Parent and integration owner: me
Outcome: add a unit test for parse_date() covering an empty string
Source: ~/dev/example-project, branch add-parse-date-test, base SHA abc1234
Inputs: lib/dates.py, checks/test_dates.py
Concurrent work: none
Write allowlist: checks/test_dates.py
Research access: none
Tier, model and effort: small, example-codex-model, reasoning_effort medium
Contract: do not change lib/dates.py
Acceptance: python -m unittest checks.test_dates passes
Run: python -m unittest checks.test_dates
Budget: stop after one attempt and report
Return: changed files, exact test output, caveats
Parent owns: integration, run logging
```

Take the model and effort from the JSON line of step 3 (its `options` field carries the effort key your provider uses). The tier comes from what the change touches, not its size; [Concepts](concepts.md) explains the tiers.

## 5. Delegate

Launch the child in your agent tool with exactly the model and effort the route named, and paste the brief. How you launch (a sub-agent feature, another terminal, a different CLI) depends on your tool; ai-stack does not start agents for you. Keep one writer per file, so give parallel children disjoint write allowlists.

## 6. Review the result

Read the whole diff yourself, including any test assertion that changed. Small builds are covered by their tests plus your read; standard changes get one fresh reviewer from another family (`route_check.py --task standard-review --author-family <family>`); critical changes get two (see [Using it effectively](using-effectively.md)). Then decide: accept, repair or discard.

## 7. Log the run

Record what happened with `log_run.py`. Use today's date for `--date` (the example below uses a fixed one). `--provider` takes the provider's `instance_id` from the config (`claude-main`, `codex-main`, ...), `--plan-role` takes the role name, and `--executed-model` is the model the runtime says it used; leave the flag out, or pass `unknown`, if you cannot tell.

Windows:

<!-- verify-copy:win -->
```text
py -3 04-Playbooks/scripts/log_run.py --date 2026-12-01 --slug first-run --task-class small-build --plan-role codex --provider codex-main --requested-model example-codex-model --executed-model example-codex-model --effort medium --outcome pass --rework false --speed fast --quota low --worked "Added the parse_date test" --notes "Brief was clear; no rework"
```

macOS / Linux:

<!-- verify-copy:posix -->
```text
python3 04-Playbooks/scripts/log_run.py --date 2026-12-01 --slug first-run --task-class small-build --plan-role codex --provider codex-main --requested-model example-codex-model --executed-model example-codex-model --effort medium --outcome pass --rework false --speed fast --quota low --worked "Added the parse_date test" --notes "Brief was clear; no rework"
```

It prints the path of the new note, `01-Routing/Runs/<date>-<machine>-<slug>.md`. Open it: the frontmatter is what the Run Scorecard dashboard and your weekly review read. If this was only a practice run, delete the file.

Running the same command again exits with an error rather than overwriting. See the [FAQ](faq.md) for `--seq` and `--force`.

## 8. Lint

Windows:

<!-- verify-copy:win -->
```text
py -3 04-Playbooks/scripts/vault_lint.py . --check-anchors --orphans
```

macOS / Linux:

<!-- verify-copy:posix -->
```text
python3 04-Playbooks/scripts/vault_lint.py . --check-anchors --orphans
```

You want `vault lint: 0 error(s), 0 warning(s)`. Errors (exit status 1) are broken frontmatter, a wikilink to a missing note, a note over its byte cap, or a missing invariant anchor. Warnings (exit 0) are orphan notes and notes over 25,600 bytes.

## Where to go next

- [Using it effectively](using-effectively.md): the daily loop and the weekly review.
- [Customizing](customizing.md): real quota numbers, your own models and routes.
- [Hooks](hooks.md): optional safety nets if you use Claude Code.
- The `04-Playbooks/global-pointer.md` note is a short paragraph to paste into your tool's global instructions so every session finds the vault.

# ai-stack

A plain-Markdown control plane for working with more than one AI coding agent. You keep rules, routes, model cards and run logs as notes in a git repo, and three small Python scripts check them: one picks which model should take a task, one records what happened, one lints the notes. Standard library only, no installs.

## What it is

- A **template vault**: Markdown notes (works as an [Obsidian](https://obsidian.md) vault, but any editor and git are enough) holding the agent contract (`AGENTS.md`), hard invariants, routing notes, a subagent brief template and example project hub.
- **Three scripts** in `04-Playbooks/scripts/`:
  - `route_check.py` reads your provider config and the route notes, and tells you which provider, model and effort should take each kind of task, skipping providers that are near their quota or marked exhausted.
  - `log_run.py` writes one run-log note per delegated task, so you can later see what worked.
  - `vault_lint.py` checks the notes (frontmatter, wikilinks, size caps, required invariant anchors).
- **Optional Claude Code hooks** (guard, post-write lint, rate-limit breadcrumb). Claude Code only; see [docs/hooks.md](docs/hooks.md) for what they do and do not protect against.

## Why

AI coding plans have usage caps, models differ in what they are good for, and delegated work needs the same discipline as any team project: one writer per file, independent review of risky changes, a record of what happened. ai-stack puts those habits into files an agent can read and scripts a human can run, so the next delegation starts from the written routes instead of from memory.

It does not launch agents, call any provider API or read quota automatically. You type quota numbers into one config file when you want them enforced, and your agent tool does the actual delegating.

## Who it is for

People who already use two or more AI coding tools (for example Claude Code, Codex CLI, Gemini CLI), delegate work to sub-agents, and are comfortable on a command line. If you only ever use one tool for small tasks, this is more structure than you need.

## Quickstart (an estimated 5 minutes)

You need Python 3 (tested locally on 3.13 and 3.14 on Windows and 3.12 on Linux; the CI workflow also targets 3.10, 3.12 and 3.14) and a copy of this repo. Run everything from the repo root. Windows uses `py -3`; macOS and Linux use `python3`.

1. Create your local config from the example (`config/providers.json` is gitignored, so it stays on your machine):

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

2. Ask the router what it would pick for every task class:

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

You should see one block per task class (`everyday-coding`, `small-build`, and so on) with a JSON line (`delegate_target` in `--json` output) naming a role, provider id, model and effort. The two review classes print `decision-required` until you say who wrote the change, for example `--task critical-review --author-family claude`.

3. Lint the notes:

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

Expect `vault lint: 0 error(s), 0 warning(s)`.

That is the whole loop minus the delegation itself. [docs/getting-started.md](docs/getting-started.md) continues with writing a brief, delegating, and logging your first run.

## Layout

| Path | What lives there |
| --- | --- |
| `README.md`, `CONTRIBUTING.md`, `LICENSE` | Project front page, contribution guide, MIT license |
| `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` | The agent contract and thin pointers to it for tools that look for those names |
| `Home.md` | Front door of the vault |
| `00-Bases/` | Obsidian `.base` dashboards (read views over run logs and routes) |
| `01-Routing/` | `Routes/`, `Models/`, `Plans/`, `Recipes/`, `Runs/` (your run logs) and the `Routing-Playbook` |
| `02-Memory/` | `hot.md` (live state), decisions, learnings, changelog |
| `03-Projects/` | One hub note per project, which also carries its claim |
| `04-Playbooks/` | `Hard-Invariants.md`, `child-rules.md`, brief template, and `scripts/` with its `tests/` |
| `05-Wiki/` | Maps of content |
| `99-Templates/` | Note templates (route, model, run log, project hub, learning) |
| `config/` | `providers.example.json` (copy to `providers.json`) |
| `examples/` | Example Claude Code settings for the hooks |
| `docs/` | The guides below |
| `tests/` | Skeleton tests |

## Docs

| Guide | Read it to |
| --- | --- |
| [Getting started](docs/getting-started.md) | Reach a first logged run |
| [Concepts](docs/concepts.md) | Understand parent and children, routes, models, plans, invariants, claims, review tiers |
| [Using it effectively](docs/using-effectively.md) | Run the daily loop and the weekly review |
| [Customizing](docs/customizing.md) | Edit providers, thresholds, routes, models, invariants |
| [Hooks](docs/hooks.md) | Wire the Claude Code hooks and know their limits |
| [FAQ](docs/faq.md) | Find answers to the edge cases |
| [Contributing](CONTRIBUTING.md) | Run the tests and send a change |

## Status

early / v0.1. The scripts have unit tests, but the interfaces may still change, the example model ids are placeholders you must replace, and the hooks have not yet been exercised inside a live Claude Code session (see [docs/hooks.md](docs/hooks.md) for how to check them yourself).

## Independence

ai-stack is an independent open-source project. It is not affiliated with or endorsed by Anthropic, OpenAI, Google or Obsidian; product names are used only to describe what the tooling works with.

## License

MIT. See [LICENSE](LICENSE).

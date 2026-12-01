# Using it effectively

How to run ai-stack day to day without it becoming paperwork. Commands use `python3`; on Windows write `py -3` instead.

## The daily loop

Check the route, brief, delegate, review, log. Five steps, each short.

1. **Check the route.** Before delegating, ask the router. Pass the roles that already have a live session, or `none`:

<!-- verify -->
```text
python3 04-Playbooks/scripts/route_check.py --all --running-providers none
```

   Use the delegate target it returns (the JSON line under the route header, `delegate_target` with `--json`): that is the role, provider, model and effort to launch. If it prints `decision-required`, read the reason; do not guess a provider. If a provider just hit a hard limit, mark it so the router skips it (see [Customizing](customizing.md)).

2. **Brief.** One self-contained brief per child from `04-Playbooks/Subagent-Brief-Template.md`: one checkable outcome, the exact files it may write, the check that proves it, and a stop condition. Point at files instead of pasting big inputs. Name the model and the effort every time; an unnamed model inherits yours, which may be the wrong tier.

3. **Delegate.** Launch the child with the model and effort from step 1. Keep one writer per file and give parallel children disjoint write allowlists. Children never write shared records (hubs, memory, run logs, claims); you do.

4. **Review.** Read the full diff, including any changed or deleted test assertion. Pick the review by tier (below), re-grade reviewers' severity yourself, and send a disputed finding back once.

5. **Log.** Record the run with `log_run.py` (see [Getting started](getting-started.md#7-log-the-run)). Record the model the runtime actually executed, or `unknown` if it does not say, never the one you requested. Log failures and rework as well as passes: they are the useful part.

### Picking the review

| What the change touches | Review | Route check |
| --- | --- | --- |
| Contained edit with tests | Tests plus your own read of the diff | none |
| Ordinary feature or fix | One fresh reviewer from another family | `route_check.py --task standard-review --author-family <family>` |
| Secrets, money, live data, permissions, rules, risky merges | Two `xhigh` reviewers from two other families, one defend-or-retract round | `route_check.py --task critical-review --author-family <family>` |

The family is the one that wrote the change (`claude`, `codex`, `gemini`, or `other`). Use the executed family, not the one you intended.

## The weekly scorecard review

Run logs are only worth writing if you read them. Once a week:

1. Open the Run Scorecard (`00-Bases/Run-Scorecard.base`) in Obsidian. It lists recent runs and groups them by executed model. Without Obsidian, search `01-Routing/Runs/` for `outcome: "fail"` or `rework_needed: true`.
2. Look for patterns: a task class that keeps failing on one model, a model that needs rework most of the time, a route whose fallback does most of the work.
3. Change something small and write down why: a route's primary or effort in `01-Routing/Routes/`, a model card's guidance, a threshold. Put the reason in `02-Memory/decisions.md`, and anything you learned that a future run should know in `02-Memory/learnings.md`.
4. Promote or retire models: a card stays `untested` until a trial run passes and you approve it, then `active`.
5. Refresh `02-Memory/hot.md` and update the quota numbers in `config/providers.json` if you enforce them.

The scorecard is your own small sample on your own tasks. Treat it as a prompt to look, not as a ranking of models.

## Keeping notes under their byte caps

Some notes are read at the start of every session, so they are capped, and `vault_lint.py` fails when one grows past its cap:

| Note | Cap |
| --- | --- |
| `AGENTS.md` | 5,120 bytes |
| `04-Playbooks/child-rules.md` | 3,072 bytes |
| `02-Memory/learnings.md` | 4,096 bytes |
| `02-Memory/hot.md` | 2,048 bytes |
| `04-Playbooks/global-pointer.md` | 2,048 bytes |

Any other note over 25,600 bytes gets a warning. The habits that keep you under:

- Rewrite `hot.md` rather than appending to it. It is current state only.
- Move durable facts out: decisions to `decisions.md`, project facts to the hub, run details to run logs.
- Keep `AGENTS.md` static: no dates, no status.
- In `learnings.md`, merge or delete entries that stopped being true.

Check with:

<!-- verify -->
```text
python3 04-Playbooks/scripts/vault_lint.py . --check-anchors --orphans
```

## When to escalate

Escalate deliberately, and record it.

- **Raise the tier** when the change turns out to touch something critical (secrets, money, live data, permissions, a rule change), even if the edit is one line. `route_check.py --tier critical` raises the effective tier and never lowers it.
- **Raise the effort or switch model** after a failed attempt, once, with a better brief. If a second attempt on a stronger setting also fails, stop and rethink the task or take it over yourself rather than looping.
- **Use the fallback** when the primary is `hot` or unknown. The router does this for you; do not alternate by hand.
- **Ask the owner** whenever the router says `decision-required`, a design or money decision comes up, a brief's assumption proves false, or a child reports its scope is insufficient.
- **Stop and hand off** when you are close to a usage limit: finish what is in flight, refresh `hot.md` with the exact next action, release your claim, and mark the provider exhausted if it is.
- **Don't delegate** work you could finish faster than you could brief, or work with no clear return.

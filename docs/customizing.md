# Customizing

What to edit to make ai-stack match your providers, and how to change the rules without breaking the lint. Commands use `python3`; on Windows write `py -3`.

Two places hold configuration. `config/providers.json` (your copy of `config/providers.example.json`, gitignored) holds provider facts and quota numbers. The notes under `01-Routing/` hold routes and model cards. The scripts read both and cross-check them.

## `config/providers.json`

Top level:

| Field | Default | Meaning |
| --- | --- | --- |
| `schema_version` | `1` | Only `1` is accepted |
| `machine_id` | `local` | Goes into run-log file names and frontmatter; filename-safe |
| `default_threshold_pct` | `75` | Quota cutoff: a provider at or above this percent consumed is `hot` |
| `stale_quota_hours` | `6` | Quota numbers older than this are stale |
| `cooldown_hours` | `2` | How long a recent rate-limit run note or breadcrumb keeps a provider hot, and the default for `--mark-exhausted` |
| `providers` | none | One entry per logical role (`claude`, `codex`, ...) |

Unknown keys are kept and ignored, so you can leave yourself a `_comment`.

Each provider entry, keyed by role name (letters, digits, `-` and `_`):

| Field | Meaning |
| --- | --- |
| `family` | Required: `claude`, `codex`, `gemini` or `other`. Review independence is judged on this, so set it to the real model family |
| `instance_id` | The physical seat or account name used with `log_run.py --provider`. Defaults to the role name |
| `quota_policy` | `strict` or `unmetered_ready` (below). Default `strict` |
| `effort_key` | The option name your provider uses for effort, for example `effort`, `reasoning_effort`, `thinking_level`. It is copied into the `options` of each delegate target |
| `expected_models` | Model ids you expect on this provider, used by `route_check.py --quotas` for its per-model report |
| `threshold_pct` | Overrides `default_threshold_pct` for this provider (0 to 100) |
| `quota_used_pct` | Percent of quota consumed, typed by you (0 to 100) |
| `quota_updated_at` | When you read that number: an ISO-8601 timestamp with a timezone, for example `2030-01-01T12:00:00Z` |
| `exhausted_until` | Hard-limit mark: the provider is `hot` until this time. Set and cleared with the commands below |
| `failover_to` | Role to try instead when this provider is exhausted |
| `single_session` | `true` makes the provider ineligible while it is listed in `--running-providers` |
| `cooldown_hours` | Per-provider override of the top-level cooldown |

### `quota_policy`: `strict` versus `unmetered_ready`

- **`strict`** means "only route here when I can prove there is room". The provider is eligible only with `quota_used_pct` and `quota_updated_at` present, the data no older than `stale_quota_hours`, and the percentage below the cutoff. Missing, undated, future-dated or stale data makes it `unknown`, which is ineligible. Use it for plans with a hard cap you check regularly.
- **`unmetered_ready`** means "assume there is room unless told otherwise". With no data, or stale data, the provider is eligible (`available_unmetered`). Fresh data is still enforced, and exhaustion marks and recent rate-limit evidence still make it `hot`. The shipped example uses this so a first run works. Use it for plans you do not track.

To enforce a cutoff, add the two quota fields and refresh both whenever you check your provider's usage page. `quota_updated_at` must be the time you read the number, as a UTC timestamp, so set it to the current time. Print it with:

Windows:

```text
py -3 -c "from datetime import datetime,timezone;print(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))"
```

macOS / Linux:

```text
python3 -c "from datetime import datetime,timezone;print(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))"
```

Then paste the result into the entry. The placeholder below is deliberately not a valid time: if you forget to replace it, the router stops with a one-line error instead of quietly using a made-up value.

```json
"claude": {
  "family": "claude",
  "instance_id": "claude-main",
  "quota_policy": "strict",
  "threshold_pct": 75,
  "quota_used_pct": 40,
  "quota_updated_at": "REPLACE-WITH-CURRENT-UTC-TIME",
  "effort_key": "effort"
}
```

Quota data does not keep itself fresh. A `strict` provider whose data is stale or missing (older than `stale_quota_hours`, absent, or dated in the future) becomes `unknown` and is not routed to, so refresh the numbers at the start of each working session or switch the provider to `unmetered_ready`. Check the effect with:

<!-- verify -->
```text
python3 04-Playbooks/scripts/route_check.py --all --quotas --running-providers none
```

### Parking a provider you do not have

Keep all three example roles even if you only use one or two tools: the routes, model cards and plan notes all name them, and removing a role from the config makes every card that mentions it print an `unknown role or provider` line. To stop the router sending work to a provider you do not have, set that provider to `"quota_policy": "strict"` and enter no quota data. It is then `unknown` and never selected, and the router falls back along each route. If it is a review family, reviews report `decision-required` until two eligible reviewers from other families exist. That is the correct answer, not a fault.

### Thresholds

The cutoff is chosen in this order: `--threshold` on the command line, then the provider's `threshold_pct`, then `default_threshold_pct`. A used percentage at or above the cutoff is `hot`. A cutoff of 0 makes every provider with fresh quota data hot, which is useful only for testing; providers with no data are not affected.

### Failover and exhausted marks

`failover_to` names another role to use when a provider is `hot` (hit its cutoff, marked exhausted, or recently rate-limited). It is never followed for merely unknown or ineligible states, and nothing is remembered between runs. The route's model is reused on the target seat, so point `failover_to` at another seat of the same model family (for example a second account for the same plan), not at a different family. Chains are allowed; cycles and unknown targets are rejected when the config loads.

When a provider reports a hard limit, mark it so the router skips it until it resets, then clear it:

```text
python3 04-Playbooks/scripts/route_check.py --mark-exhausted claude --hours 24
python3 04-Playbooks/scripts/route_check.py --clear-exhausted claude
```

Instead of `--hours` you can give `--until` with a UTC ISO-8601 reset time that ends in `Z` or an offset (a time in the past has no effect).

These edit only `exhausted_until` in your config file (key order and unknown keys are kept; the file is re-indented). `--hours` defaults to `cooldown_hours`. They refuse to edit a file named `providers.example.json` unless you pass it with `--config`. Pass the role name or the `instance_id`.

## Adding a role, a model or a route

All three follow the same pattern: add the config or note, then run the router and the linter:

<!-- verify -->
```text
python3 04-Playbooks/scripts/route_check.py --all --running-providers none
python3 04-Playbooks/scripts/vault_lint.py . --check-anchors --orphans
```

**A role** (a new provider or seat): add an entry under `providers` in `config/providers.json`; copy `01-Routing/Plans/plan-claude.md` to `plan-<role>.md` and edit it; add a model card for it.

**A model**: copy `99-Templates/Template-Model.md` to `01-Routing/Models/<model-id>.md`. Set `model_id`, `plan_role` (an existing role), `model_family` (it must equal the provider's `family` for critical review), `effort_option` (the provider's `effort_key`), and optionally `allowed_task_classes` to restrict where it may be used. Only cards with `status: "active"` resolve. Keep a new model `untested` until a trial run passes and you approve it, then flip it to `active`.

**A route**: copy `99-Templates/Template-Route.md` to `01-Routing/Routes/route-<task-class>.md`. The slug in `task_class` is what you pass to `--task`. Fill the primary and fallback `plan_role`, model and effort; `tier` is `small`, `light`, `standard` or `critical`. A critical-review route needs legs (primary, fallback and `escalation_model`) that resolve to cards from different families, so at least two reviewers remain after excluding the author's family. Optional `escalation_effort` sets the escalation leg's effort.

Remove or edit the shipped example notes freely; they carry an EXAMPLE banner and placeholder model ids.

## Changing the hard invariants safely

`04-Playbooks/Hard-Invariants.md` is yours to edit. The wording can change; the machinery cannot be dropped silently:

1. Each rule keeps its anchor comment (`<!-- R-REVIEW-01 -->`) on its own line, and its bold `**R-REVIEW-01.**` lead-in directly after.
2. `vault_lint.py . --check-anchors` fails if a required anchor is missing, duplicated, empty or misplaced. It is driven by `REQUIRED_ANCHORS` in `04-Playbooks/scripts/vault_schema.py`.
3. To **add** a rule, add a new anchor and rule to the note, append its id to `REQUIRED_ANCHORS`, and run the full test suites. `tests/test_skeleton.py` and `04-Playbooks/scripts/tests/test_schema.py` pin the shipped list, so update their expectations in the same change and explain why.
4. To **remove or rename** a rule, do the reverse: take it out of `REQUIRED_ANCHORS`, update the same tests, and search the notes for references to its id first.
5. Treat any change to an invariant as a Critical change (`R-REVIEW-01`, `R-REVIEW-02`): get the two-family review before you merge it.

Two companion limits are in the same file: `AGENTS.md` and `child-rules.md` are byte-capped ([Using it effectively](using-effectively.md#keeping-notes-under-their-byte-caps)), so add detail to the invariants note or a playbook and keep those two short.

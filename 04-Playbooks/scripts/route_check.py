"""Select an eligible delegate from the active route notes and the provider config.

Quota and readiness come only from ``config/providers.json`` (manual ``quota_used_pct`` and
``quota_updated_at`` fields plus ``exhausted_until`` marks). Standard library only; relies on
Python 3.9+ like ``vault_schema``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from vault_schema import (
    EXAMPLE_CONFIG,
    FAMILIES,
    TASK_SLUG,
    default_config_path,
    is_bounded_number,
    is_task_class_list,
    load_config,
    parse_extra_options,
    parse_frontmatter,
    parse_utc_timestamp,
    resolve_role_or_provider,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNING_ENV_VAR = "AI_STACK_RUNNING_PROVIDERS"
# Families whose model cards can attest an independent reviewer ("other" cannot).
_ATTESTED = ("claude", "codex", "gemini")
_TIERS = ("small", "light", "standard", "critical")
_TIER_RANK = {"light": 0, "small": 1, "standard": 2, "critical": 3}
_AVAILABLE = {"available", "available_unmetered"}
_RATE_LIMIT = re.compile(
    r"\b(?:rate[\s_-]*limit(?:ed|ing)?|429|too many requests|out of quota|"
    r"quota[\s_-]+(?:exceeded|exhausted|limit|depleted|blocked)|"
    r"(?:exceeded|exhausted|depleted)[\s_-]+(?:the[\s_-]+)?quota)\b", re.I,
)


@dataclass
class VaultNotes:
    routes: dict = field(default_factory=dict)
    models: dict = field(default_factory=dict)
    runs: list = field(default_factory=list)
    errors: list = field(default_factory=list)


def load_vault_notes(vault: Path, config: dict) -> VaultNotes:
    """Load vault note frontmatter and index routes and models by their logical keys."""
    root = vault.expanduser()
    routing = root / "01-Routing"
    if not root.is_dir() or not (routing / "Routes").is_dir():
        raise ValueError(f"vault routing directory not found: {routing / 'Routes'}")
    notes = VaultNotes()
    for folder, note_type in (("Routes", "route"), ("Models", "model"), ("Runs", "run_log")):
        for path in sorted((routing / folder).glob("*.md")):
            try:
                fields, body, errors = parse_frontmatter(path.read_text(encoding="utf-8-sig"), str(path))
            except (OSError, UnicodeError) as exc:
                notes.errors.append(f"{path}: {exc}")
                continue
            if errors:
                notes.errors.extend(errors)
                continue
            if fields.get("type") != note_type:
                continue
            try:
                if note_type == "run_log":
                    notes.runs.append(fields | {"_body": body})
                elif note_type == "route" and fields.get("status") == "active":
                    task = fields.get("task_class")
                    if not isinstance(task, str) or not TASK_SLUG.fullmatch(task):
                        raise ValueError("active route requires a valid task_class")
                    if task in notes.routes:
                        raise ValueError(f"duplicate active route for {task!r}")
                    notes.routes[task] = fields
                elif note_type == "model":
                    role, _, _ = resolve_role_or_provider(config, fields.get("plan_role"))
                    slug = fields.get("model_id")
                    if not isinstance(slug, str) or not slug:
                        raise ValueError("model card requires a model_id")
                    if "allowed_task_classes" in fields and not is_task_class_list(fields["allowed_task_classes"]):
                        raise ValueError("allowed_task_classes must be a list of task classes")
                    if (role, slug) in notes.models:
                        raise ValueError(f"duplicate model card for {role!r} and {slug!r}")
                    notes.models[role, slug] = fields
            except ValueError as exc:
                notes.errors.append(f"{path}: {exc}")
    return notes


def _utc_timestamp(value) -> datetime | None:
    """Aware-UTC datetime for a valid timestamp string, else ``None``."""
    try:
        return parse_utc_timestamp(value)
    except ValueError:
        return None


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _belongs_to_provider(entry: dict, provider: dict, role: str | None) -> bool:
    # Physical IDs can refer to different accounts on different machines, so logical roles win.
    logical = entry.get("plan_role") or entry.get("role")
    if logical:
        return isinstance(logical, str) and role is not None and logical.casefold() == role.casefold()
    physical = entry.get("provider_id") or entry.get("provider")
    return isinstance(physical, str) and physical.casefold() == provider["instance_id"].casefold()


def _recent_limit_reason(
    provider: dict, role: str | None, runs, breadcrumbs, now: datetime, hours: float,
) -> str | None:
    latest_time = None
    latest = None
    for run in runs:
        if not _belongs_to_provider(run, provider, role):
            continue
        timestamp = _utc_timestamp(run.get("recorded_at") or run.get("timestamp") or run.get("date"))
        if timestamp is not None and timestamp <= now and (latest_time is None or timestamp >= latest_time):
            latest_time, latest = timestamp, run
    if latest and (now - latest_time).total_seconds() / 3600 <= hours and latest.get("outcome") == "fail":
        text = " ".join(str(latest.get(key, "")) for key in ("failure_reason", "error", "reason", "notes", "_body"))
        if _RATE_LIMIT.search(text):
            return "latest run hit a rate limit within the cooldown"
    for entry in breadcrumbs:
        kind = entry.get("event", entry.get("type", entry.get("error")))
        if not _belongs_to_provider(entry, provider, role) or kind != "rate_limit":
            continue
        timestamp = _utc_timestamp(entry.get("timestamp") or entry.get("at") or entry.get("utc"))
        if timestamp is not None and 0 <= (now - timestamp).total_seconds() / 3600 <= hours:
            return "recent rate_limit breadcrumb within the cooldown"
    return None


def _telemetry(provider: dict, now: datetime, stale_hours: float) -> tuple[str, float | None]:
    """Classify the provider's manual quota data as absent, malformed, future, stale or fresh."""
    used = provider.get("quota_used_pct")
    if used is None:
        return "absent", None
    if not is_bounded_number(used, 0, 100):
        return "malformed", None
    updated_raw = provider.get("quota_updated_at")
    if updated_raw is None:
        return "stale", used  # undated numbers cannot be trusted
    updated = _utc_timestamp(updated_raw)
    if updated is None:
        return "malformed", None
    if updated > now:
        return "future", used
    if (now - updated).total_seconds() / 3600 > stale_hours:
        return "stale", used
    return "fresh", used


def evaluate_quota(
    provider: dict,
    *,
    threshold: float = 75.0,
    use_provider_threshold: bool = True,
    now_utc: datetime | None = None,
    stale_hours: float = 6.0,
    cooldown_hours: float = 2.0,
    runs=(),
    breadcrumbs=(),
    role: str | None = None,
) -> dict:
    """Evaluate one provider's config-held quota data against its quota policy.

    States: ``available`` (fresh data under the cutoff), ``available_unmetered`` (an
    ``unmetered_ready`` provider without usable data), ``hot`` (exhausted or over the cutoff)
    and ``unknown`` (a ``strict`` provider whose data is missing, stale or malformed).
    """
    now = datetime.now(timezone.utc) if now_utc is None else now_utc
    if now.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware")
    now = now.astimezone(timezone.utc)
    telemetry, used = _telemetry(provider, now, stale_hours)

    def result(state: str, reason: str) -> dict:
        return {"state": state, "reason": reason, "telemetry": telemetry, "used_percent": used}

    exhausted = provider.get("exhausted_until")
    if exhausted is not None and exhausted != "":
        end = _utc_timestamp(exhausted)
        if end is None:
            return result("unknown", "invalid exhausted_until")
        if now < end:
            return result("hot", "provider is marked exhausted until " + str(exhausted))
    hours = provider.get("cooldown_hours", cooldown_hours)
    if not is_bounded_number(hours, 0, float("inf")):
        return result("unknown", "invalid cooldown_hours")
    if reason := _recent_limit_reason(provider, role, runs, breadcrumbs, now, hours):
        return result("hot", reason)

    unmetered = provider.get("quota_policy", "strict") == "unmetered_ready"
    if telemetry == "malformed":
        return result("unknown", "malformed quota data in the config")
    if telemetry == "fresh":
        provider_cutoff = provider.get("threshold_pct") if use_provider_threshold else None
        cutoff = threshold if provider_cutoff is None else provider_cutoff
        if used >= cutoff:
            label = (
                "the threshold" if provider_cutoff is None
                else f"the {str(cutoff).removesuffix('.0')}% cutoff for this provider"
            )
            return result("hot", f"quota_used_pct meets or exceeds {label}")
        return result("available", "quota_used_pct is below the threshold")
    if unmetered:
        detail = {
            "absent": "ready with no quota data",
            "stale": "ready; stale quota data ignored",
            "future": "ready; quota_updated_at is in the future so the data is ignored",
        }[telemetry]
        return result("available_unmetered", detail)
    return result("unknown", {
        "absent": "no quota data (strict providers need quota_used_pct and quota_updated_at)",
        "stale": f"quota data is stale or undated (older than {str(stale_hours).removesuffix('.0')}h)",
        "future": "quota_updated_at is in the future",
    }[telemetry])


def _load_breadcrumbs(path: Path | None) -> list[dict]:
    """Read JSONL breadcrumbs; no path or an absent file is an empty log, invalid JSON is an error."""
    if path is None:
        return []
    entries = []
    try:
        file = path.expanduser().open(encoding="utf-8-sig")
    except FileNotFoundError:
        return []
    with file:
        for index, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError as exc:
                raise ValueError(f"{path}:{index}: invalid JSONL breadcrumb") from exc
            if not isinstance(entry, dict):
                raise ValueError(f"{path}:{index}: breadcrumb must be a JSON object")
            entries.append(entry)
    return entries


def _effort_key(card: dict, provider: dict):
    """Effort option key for a card; a PRESENT but empty ``effort_option`` means 'no effort option'."""
    if "effort_option" in card and not card["effort_option"]:
        return ""
    return card.get("effort_option") or provider["effort_key"]


def _build_target(role: str, provider: dict, card: dict, model: str, effort, extra_raw) -> dict:
    options = parse_extra_options(extra_raw)
    effort_key = _effort_key(card, provider)
    if effort and effort_key:
        if not isinstance(effort, str) or not isinstance(effort_key, str):
            raise ValueError("effort and its option key must be strings")
        options[effort_key] = effort
    return {"plan_role": role, "provider_id": provider["instance_id"], "model": model, "options": options}


def _leg_target(route: dict, leg: str):
    """Target builder for one route leg (``primary`` or ``fallback``)."""
    def build(role: str, provider: dict, card: dict) -> dict:
        return _build_target(role, provider, card, route[f"{leg}_model"],
                             route.get(f"{leg}_effort"), route.get(f"{leg}_extra_options"))
    return build


def _model_card(notes: VaultNotes, role: str, model: str, origin: str | None = None) -> dict | None:
    """Resolve a model card for ``role``; a failover target may reuse the card of the role it replaces."""
    card = notes.models.get((role, model))
    if card is None and origin is not None:
        card = notes.models.get((origin, model))
    return card


@dataclass
class _Env:
    """Shared read-only routing inputs."""
    config: dict
    notes: VaultNotes
    running: frozenset
    quota_context: dict


def _assess(
    candidate: dict, ref, model, tier: str, author_family: str | None, env: _Env, make_target, *,
    task_class: str, allow_same_family: bool = False, origin: str | None = None,
) -> dict:
    """Apply every eligibility gate to one provider/model pair; make_target builds its delegate target."""

    def rejected(reason: str) -> dict:
        return candidate | {"state": "ineligible", "reason": reason}

    if not isinstance(model, str) or not model:
        return rejected("route leg has no model")
    try:
        role, instance, provider = resolve_role_or_provider(env.config, ref)
    except ValueError as exc:
        return rejected(str(exc))
    candidate.update(plan_role=role, provider_id=instance)
    card = _model_card(env.notes, role, model, origin)
    if card is None:
        return rejected("no matching model card")
    if card.get("status") != "active":
        status = card.get("status")
        return rejected(f"model card status is {status if status else 'missing'}, not active")
    allowed_tasks = card.get("allowed_task_classes")
    if allowed_tasks and task_class not in allowed_tasks:
        return rejected("model is restricted to task classes: " + ", ".join(allowed_tasks))
    family = card.get("model_family")
    candidate["model_family"] = family
    if provider.get("single_session") is True and role in env.running:
        return rejected("provider allows one session and one is already running")
    if tier == "critical":
        if author_family is None:
            return rejected("critical review requires --author-family")
        if family not in _ATTESTED or family != provider["family"]:
            return rejected("critical review requires a model family that matches its provider and is one of "
                            + ", ".join(_ATTESTED))
        if family == author_family and not allow_same_family:
            return rejected("same family as the author")
    elif author_family is not None and family == author_family and not allow_same_family:
        return rejected("same family as the author")

    quota = evaluate_quota(provider, role=role, **env.quota_context)
    candidate.update(quota)
    if quota["state"] in _AVAILABLE:
        try:
            candidate["delegate_target"] = make_target(role, provider, card)
        except ValueError as exc:
            return rejected(f"invalid options: {exc}")
    return candidate


def _assess_with_failover(
    candidate: dict, ref, model, tier: str, author_family: str | None, env: _Env, make_target, *,
    task_class: str, allow_same_family: bool = False,
) -> dict:
    """Assess one candidate; follow ``failover_to`` only when the provider is really exhausted (hot).

    The route's model is reused on the failover provider, so ``failover_to`` should name a second
    seat or account of the same model family; nothing here checks that the target serves the model.
    """
    first = _assess(dict(candidate), ref, model, tier, author_family, env, make_target,
                    task_class=task_class, allow_same_family=allow_same_family)
    if first.get("delegate_target") or first.get("state") != "hot":
        return first
    origin = first["plan_role"]
    providers = env.config["providers"]
    target = providers[origin].get("failover_to")
    tried = []
    last = None
    while target is not None:
        last = _assess(dict(candidate) | {"plan_role": target}, target, model, tier, author_family, env,
                       make_target, task_class=task_class, allow_same_family=allow_same_family, origin=origin)
        if last.get("delegate_target"):
            last["failover_from"] = origin
            last["reason"] = f"failover from {origin} ({first['reason']}); {last['reason']}"
            return last
        tried.append(f"{target}: {last['reason']}")
        if last.get("state") != "hot":
            break
        target = providers[last["plan_role"]].get("failover_to") if last.get("plan_role") in providers else None
    first["reason"] = f"{first['reason']}; failover {'; '.join(tried)}"
    if last is not None and last.get("state") != "hot":
        # The failover seat is unverifiable rather than out of usage, so this is not confirmed exhaustion.
        first["state"] = "unknown"
    return first


def _candidate(leg: str, task: str, route: dict, tier: str, author_family: str | None, env: _Env) -> dict:
    ref, model = route.get(f"{leg}_plan_role"), route.get(f"{leg}_model")
    candidate = {"leg": leg, "plan_role": ref, "model": model}
    return _assess_with_failover(
        candidate, ref, model, tier, author_family, env, _leg_target(route, leg), task_class=task,
    )


def _escalation_spec(route: dict, notes: VaultNotes):
    """Resolve ``escalation_model`` to ``(plan_role, model)`` through the first active model card with that id."""
    model = route.get("escalation_model")
    if not isinstance(model, str) or not model:
        return None
    for (role, slug), card in sorted(notes.models.items()):
        if slug == model and card.get("status") == "active":
            return role, model
    return None


def _annotate_escalation(result: dict, env: _Env, author_family: str | None) -> None:
    """Add ``escalation_note`` when the named escalation model is the author's own family (data unchanged)."""
    model = result.get("escalation_model")
    if not isinstance(model, str) or not model or author_family is None:
        return
    for (role, slug), card in sorted(env.notes.models.items()):
        if slug == model and card.get("model_family") == author_family:
            result["escalation_note"] = (
                f"escalation_model {model} is currently ineligible: same family as the author ({author_family})"
            )
            return


def _critical_panel(task: str, route: dict, author_family: str | None, env: _Env) -> dict:
    result = {
        "task_class": task, "tier": "critical", "selection": "decision-required",
        "delegate_target": None, "reviewers": [], "emergency_standin": None,
        "escalation_model": route.get("escalation_model"), "candidates": [],
    }
    if author_family is None:
        return result | {"reason": "critical review requires --author-family (claude, codex, gemini or other)"}
    _annotate_escalation(result, env, author_family)

    # The panel is the critical-review route's legs when that route exists, else this route's own legs.
    source = env.notes.routes.get("critical-review") or route
    specs = []
    for leg in ("primary", "fallback"):
        specs.append((leg, source.get(f"{leg}_plan_role"), source.get(f"{leg}_model"), _leg_target(source, leg)))
    escalation = _escalation_spec(source, env.notes)
    if escalation is not None:
        role, model = escalation

        def build(role_: str, provider: dict, card: dict, model=model) -> dict:
            effort = source.get("escalation_effort") or source.get("primary_effort")
            return _build_target(role_, provider, card, model, effort, None)

        specs.append(("escalation", role, model, build))

    candidates, standin_pool = [], []
    for leg, ref, model, make_target in specs:
        assessed = _assess_with_failover(
            {"leg": leg, "plan_role": ref, "model": model}, ref, model, "critical", author_family, env,
            make_target, task_class="critical-review", allow_same_family=True,
        )
        if assessed.get("delegate_target") and assessed.get("model_family") == author_family:
            standin_pool.append(assessed)
            assessed = {key: value for key, value in assessed.items() if key != "delegate_target"} | {
                "state": "ineligible", "reason": "same family as the author"}
        candidates.append(assessed)

    reviewers, families = [], set()
    for candidate in candidates:
        if candidate.get("delegate_target") and candidate["model_family"] not in families:
            families.add(candidate["model_family"])
            reviewers.append(candidate["delegate_target"])
    result |= {"candidates": candidates, "reviewers": reviewers}
    if len(reviewers) >= 2:
        return result | {
            "selection": "critical-panel", "delegate_target": reviewers[0], "reviewers": reviewers[:2],
            "reason": "two eligible reviewers from two different families",
        }
    result["reason"] = (
        f"only {len(reviewers)} eligible reviewer(s); R-REVIEW-01 requires two from families "
        "different from the author"
    )
    out_of_usage = any(c.get("state") == "hot" for c in candidates if c.get("model_family") != author_family)
    if len(reviewers) == 1 and out_of_usage and standin_pool:
        pick = standin_pool[0]
        result["emergency_standin"] = {
            "label": f"R-REVIEW-01 emergency stand-in: {pick['model']} on {pick['plan_role']} "
                     "(same family as the author); the parent must re-verify every finding against the source",
            "delegate_target": pick["delegate_target"],
        }
    return result


def _recommend(task: str, route: dict, tier: str | None, author_family: str | None, env: _Env) -> dict:
    route_tier = route.get("tier")
    if route_tier is not None and not isinstance(route_tier, str):
        raise ValueError(f"route {task!r}: tier must be a string (for example standard), not {type(route_tier).__name__}")
    route_tier = route_tier or "standard"
    effective_tier = (
        tier if (tier is not None and _TIER_RANK[tier] > _TIER_RANK.get(route_tier, 2)) else route_tier
    )
    if task == "critical-review" or effective_tier == "critical":
        return _critical_panel(task, route, author_family, env)
    if task == "standard-review" and author_family is None:
        return {
            "task_class": task, "tier": effective_tier, "selection": "decision-required",
            "delegate_target": None, "escalation_model": route.get("escalation_model"), "candidates": [],
            "reason": "standard review requires --author-family (claude, codex, gemini or other)",
        }
    candidates = [_candidate(leg, task, route, effective_tier, author_family, env) for leg in ("primary", "fallback")]
    winner = next((candidate for candidate in candidates if candidate.get("delegate_target")), None)
    result = {
        "task_class": task,
        "tier": effective_tier,
        "selection": "decision-required" if winner is None else winner["leg"],
        "delegate_target": None if winner is None else winner["delegate_target"],
        "escalation_model": route.get("escalation_model"),
        "candidates": candidates,
    }
    if winner is not None and winner.get("failover_from"):
        result["failover_from"] = winner["failover_from"]
    _annotate_escalation(result, env, author_family)
    return result


def _quota_report(env: _Env) -> dict:
    report = {}
    for role, provider in env.config["providers"].items():
        models = {model for (plan_role, model) in env.notes.models if plan_role == role}
        verdicts = {}
        for model in sorted(models | set(provider["expected_models"])):
            card = _model_card(env.notes, role, model)
            if card is None:
                verdict = {"state": "ineligible", "telemetry": "n/a", "used_percent": None,
                           "reason": "no matching model card"}
            elif card.get("status") != "active":
                status = card.get("status")
                verdict = {"state": "ineligible", "telemetry": "n/a", "used_percent": None,
                           "reason": f"model card status is {status if status else 'missing'}, not active"}
            else:
                verdict = evaluate_quota(provider, role=role, **env.quota_context)
            verdicts[model] = verdict
        report[role] = {
            "provider_id": provider["instance_id"],
            "quota_policy": provider["quota_policy"],
            "models": verdicts,
        }
    return report


def _update_exhausted_until(
    config_path: Path | None,
    ref: str,
    *,
    hours: float | None = None,
    until: str | None = None,
    clear: bool = False,
    now_utc: datetime | None = None,
) -> dict:
    """Atomically set or clear ``exhausted_until`` for one provider, preserving every other key."""
    explicit = config_path is not None
    target = Path(config_path).expanduser() if explicit else default_config_path()
    if not explicit and target.name == "providers.example.json":
        raise ValueError(f"refusing to modify {EXAMPLE_CONFIG}; pass --config to edit a file explicitly")
    if target.is_symlink():
        # Replace the real file atomically and keep the symlink itself intact.
        target = Path(os.path.realpath(target))
    config = load_config(target)  # validates, and raises the one-line missing-file hint
    role, instance, _ = resolve_role_or_provider(config, ref)
    if clear:
        value = None
    else:
        if hours is not None and until is not None:
            raise ValueError("pass either --hours or --until, not both")
        if until is not None:
            parsed = _utc_timestamp(until)
            if parsed is None:
                raise ValueError("--until must be a timezone-aware ISO-8601 timestamp")
            value = _format_utc(parsed)
        else:
            defaulted = hours is None
            if defaulted:
                hours = config["cooldown_hours"]  # default: the configured cooldown
            if not is_bounded_number(hours, 0.001, 24 * 31):
                if defaulted:
                    raise ValueError("cooldown_hours in the config is too small to use as a default; "
                                     "pass --hours or --until")
                raise ValueError("--hours must be a positive finite number up to 744")
            now = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
            value = _format_utc(now + timedelta(hours=hours))
    raw = json.loads(target.read_text(encoding="utf-8-sig"))  # load_config proved it is a JSON object
    entry = raw["providers"][role]
    if clear:
        entry.pop("exhausted_until", None)
    else:
        entry["exhausted_until"] = value

    # Keep the existing file's permission bits across the atomic replace.
    mode = target.stat().st_mode & 0o777
    tmp = target.with_name(f".tmp-{os.getpid()}-{uuid4().hex}.json")
    try:
        with tmp.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        load_config(tmp)  # never publish a file the loader would reject
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return {"plan_role": role, "provider_id": instance, "exhausted_until": value, "config_path": str(target)}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--task", help="task class to route (a slug from 01-Routing/Routes)")
    selection.add_argument("--all", action="store_true", help="route every active task class")
    selection.add_argument("--mark-exhausted", metavar="ROLE_OR_PROVIDER",
                           help="write exhausted_until for a provider into the config file")
    selection.add_argument("--clear-exhausted", metavar="ROLE_OR_PROVIDER",
                           help="remove exhausted_until for a provider from the config file")
    parser.add_argument("--hours", type=float,
                        help="with --mark-exhausted: hours until quota reset (default: cooldown_hours)")
    parser.add_argument("--until", help="with --mark-exhausted: ISO-8601 UTC reset timestamp")
    parser.add_argument("--quotas", action="store_true", help="also report quota state per provider and model")
    parser.add_argument("--threshold", type=float,
                        help="quota cutoff percent for every provider (default: default_threshold_pct)")
    parser.add_argument("--vault", type=Path, help="vault root (default: the repo root)")
    parser.add_argument("--config", type=Path,
                        help="provider config (default: $AI_STACK_CONFIG or config/providers.json)")
    parser.add_argument("--running-providers", action="append", default=[],
                        help=f"roles or provider IDs with a live session, or 'none' (also ${RUNNING_ENV_VAR})")
    parser.add_argument("--tier", choices=_TIERS, help="raise the effective tier (never lowers a route's tier)")
    parser.add_argument("--author-family", choices=FAMILIES, help="family of the model that wrote the change")
    parser.add_argument("--breadcrumbs", type=Path,
                        help="optional JSONL file of rate_limit events; an absent file is an empty log")
    parser.add_argument("--json", action="store_true")
    return parser


def _print_report(report: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    if "error" in report:
        print(report["error"], file=sys.stderr)
    for recommendation in report.get("routes", [report] if "selection" in report else []):
        print(f"{recommendation['task_class']}: {recommendation['selection']}")
        target = recommendation["delegate_target"]
        if target:
            print(f"  {json.dumps(target)}")
        if recommendation.get("failover_from"):
            print(f"  failover_from: {recommendation['failover_from']}")
        if recommendation.get("reason"):
            print(f"  reason: {recommendation['reason']}")
        for reviewer in recommendation.get("reviewers", []):
            print(f"  reviewer: {json.dumps(reviewer)}")
        standin = recommendation.get("emergency_standin")
        if standin:
            print(f"  emergency_standin: {standin['label']}")
            print(f"  {json.dumps(standin['delegate_target'])}")
        for candidate in recommendation["candidates"]:
            print(f"  {candidate['leg']}: {candidate['state']} ({candidate['reason']})")
        if recommendation["escalation_model"]:
            print(f"  escalation_model: {recommendation['escalation_model']}")
        if recommendation.get("escalation_note"):
            print(f"  escalation_note: {recommendation['escalation_note']}")
    for role, quota in report.get("quotas", {}).items():
        print(f"{role} ({quota['provider_id']}):")
        for model, verdict in quota["models"].items():
            print(f"  {model}: {verdict['state']} ({verdict['reason']})")
    for warning in report.get("errors", []):
        print(warning, file=sys.stderr)


def _fail(message: object) -> int:
    print(f"route_check.py: error: {' '.join(str(message).split())}", file=sys.stderr)
    return 2


def _running_roles(config: dict, values: list[str]) -> frozenset:
    tokens = [token for token in re.split(r"[\s,]+", " ".join(values).strip()) if token]
    return frozenset(
        resolve_role_or_provider(config, token)[0] for token in tokens if token.casefold() != "none"
    )


def main(argv: list[str] | None = None, *, now_utc: datetime | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not (args.task is not None or args.all or args.quotas or args.mark_exhausted or args.clear_exhausted):
        parser.error("provide --task, --all, --quotas, --mark-exhausted, or --clear-exhausted")
    if (args.hours is not None or args.until is not None) and not args.mark_exhausted:
        parser.error("--hours and --until only apply with --mark-exhausted")
    if args.mark_exhausted or args.clear_exhausted:
        try:
            updated = _update_exhausted_until(
                args.config,
                args.mark_exhausted or args.clear_exhausted,
                hours=args.hours,
                until=args.until,
                clear=bool(args.clear_exhausted),
                now_utc=now_utc,
            )
        except (OSError, ValueError) as exc:
            return _fail(exc)
        if args.json:
            print(json.dumps(updated, indent=2))
        else:
            status = (f"exhausted_until={updated['exhausted_until']}" if updated["exhausted_until"]
                      else "cleared exhausted_until")
            print(f"{updated['plan_role']} ({updated['provider_id']}): {status} in {updated['config_path']}")
        return 0
    try:
        config = load_config(args.config)
        threshold = config["default_threshold_pct"] if args.threshold is None else args.threshold
        if not is_bounded_number(threshold, 0, 100):
            raise ValueError("--threshold must be finite and between 0 and 100")
        notes = load_vault_notes(args.vault or REPO_ROOT, config)
        if args.task is not None and args.task not in notes.routes:
            _print_report({"error": f"Unknown task class: {args.task}", "errors": notes.errors}, args.json)
            return 1
        selected = sorted(notes.routes) if args.all else [args.task] if args.task is not None else []
        running = _running_roles(config, [os.environ.get(RUNNING_ENV_VAR, ""), *args.running_providers])
        env = _Env(config, notes, running, {
            "threshold": threshold, "use_provider_threshold": args.threshold is None,
            "now_utc": now_utc or datetime.now(timezone.utc),
            "stale_hours": config["stale_quota_hours"], "cooldown_hours": config["cooldown_hours"],
            "runs": notes.runs, "breadcrumbs": _load_breadcrumbs(args.breadcrumbs),
        })
        recommendations = [
            _recommend(task, notes.routes[task], args.tier, args.author_family, env) for task in selected
        ]
        report = recommendations[0] if args.task is not None else {"routes": recommendations} if args.all else {}
        if args.quotas:
            report["quotas"] = _quota_report(env)
        if notes.errors:
            report["errors"] = notes.errors
    except (OSError, ValueError) as exc:
        return _fail(exc)
    _print_report(report, args.json)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="backslashreplace")  # never crash on a narrow console encoding
    sys.exit(main())

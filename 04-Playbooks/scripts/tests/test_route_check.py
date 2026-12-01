"""Tests for route_check: config-driven eligibility, failover, critical review and exhausted marks."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import route_check  # noqa: E402
import vault_schema  # noqa: E402

NOW = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)
FRESH = "2026-11-27T19:30:00Z"
STALE = "2026-11-27T10:00:00Z"  # ten hours old, beyond the six-hour default
FUTURE = "2026-11-28T08:00:00Z"
PAST = "2026-11-27T12:00:00Z"
REPO_EXAMPLE = SCRIPTS.parents[1] / "config" / "providers.example.json"


def write_text(path: Path, text: str, newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline=newline) as handle:
        handle.write(text)


def note_text(fields: dict, body: str = "") -> str:
    lines = ["---"]
    for key, value in fields.items():
        if isinstance(value, list):
            lines.append(f"{key}:")
            lines.extend(f"  - {json.dumps(item)}" for item in value)
        else:
            lines.append(f"{key}: {json.dumps(value)}")
    lines += ["---", body]
    return "\n".join(lines)


def provider_set() -> dict:
    return {
        "claude": {"family": "claude", "instance_id": "claude-main", "effort_key": "effort",
                   "quota_used_pct": 10, "quota_updated_at": FRESH},
        "codex": {"family": "codex", "instance_id": "codex-main", "effort_key": "reasoning_effort",
                  "quota_used_pct": 10, "quota_updated_at": FRESH},
        "gemini": {"family": "gemini", "instance_id": "gemini-main", "effort_key": "thinking_level",
                   "quota_policy": "unmetered_ready"},
    }


class RouteCase(unittest.TestCase):
    """A temporary vault plus provider config shared by the routing tests."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.routing = self.root / "01-Routing"
        self.config_path = self.root / "providers.json"
        self.config = {"providers": provider_set()}
        self.save_config()
        environ = patch.dict(os.environ, {vault_schema.CONFIG_ENV_VAR: str(self.config_path),
                                          route_check.RUNNING_ENV_VAR: ""})
        environ.start()
        self.addCleanup(environ.stop)
        self.add_model("claude", "model-c", "claude")
        self.add_model("codex", "model-x", "codex")
        self.add_model("gemini", "model-g", "gemini")
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "medium"))

    def save_config(self):
        write_text(self.config_path, json.dumps(self.config, indent=2))

    def set_provider(self, role, **fields):
        self.config["providers"].setdefault(role, {}).update(fields)
        self.save_config()

    def drop_provider_key(self, role, key):
        self.config["providers"][role].pop(key, None)
        self.save_config()

    def add_model(self, role, model, family, status="active", **extra):
        fields = {"type": "model", "status": status, "plan_role": role, "model_id": model,
                  "model_family": family} | extra
        write_text(self.routing / "Models" / f"{role}-{model}.md", note_text(fields))

    def add_route(self, primary, fallback, task="implementation", **fields):
        data = {"type": "route", "status": "active", "task_class": task, "tier": "standard",
                "primary_plan_role": primary[0], "primary_model": primary[1], "primary_effort": primary[2],
                "fallback_plan_role": fallback[0], "fallback_model": fallback[1], "fallback_effort": fallback[2],
                "escalation_model": ""} | fields
        write_text(self.routing / "Routes" / f"{task}.md", note_text(data))

    def add_critical_route(self):
        self.add_route(("claude", "model-c", "xhigh"), ("codex", "model-x", "xhigh"),
                       task="critical-review", tier="critical", escalation_model="model-g")

    def invoke(self, *options, now=NOW, expect=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = route_check.main(["--vault", str(self.root), "--json", *options], now_utc=now)
        text = stdout.getvalue()
        return rc, (json.loads(text) if text.strip() else None), stderr.getvalue()

    def recommend(self, *options, task="implementation"):
        rc, result, stderr = self.invoke("--task", task, *options)
        self.assertEqual((rc, stderr), (0, ""), stderr)
        return result

    def critical(self, author, *options):
        return self.recommend("--tier", "critical", "--author-family", author, *options)

    @staticmethod
    def target(provider_id, model, **options):
        return {"plan_role": provider_id.split("-")[0], "provider_id": provider_id,
                "model": model, "options": options}


class QuotaEligibilityTests(RouteCase):
    def test_selects_primary_under_threshold(self):
        result = self.recommend()
        self.assertEqual(result["selection"], "primary")
        self.assertEqual(result["delegate_target"],
                         self.target("claude-main", "model-c", effort="high"))
        self.assertEqual(result["candidates"][0]["state"], "available")
        self.assertEqual(result["candidates"][0]["used_percent"], 10)

    def test_falls_back_over_75_pct(self):
        for used, selection in ((74.99, "primary"), (75, "fallback"), (100, "fallback")):
            with self.subTest(used=used):
                self.set_provider("claude", quota_used_pct=used)
                result = self.recommend()
                self.assertEqual(result["selection"], selection)
        self.assertEqual(result["candidates"][0]["state"], "hot")
        self.assertEqual(result["delegate_target"]["provider_id"], "codex-main")
        self.assertEqual(result["delegate_target"]["options"], {"reasoning_effort": "medium"})

    def test_threshold_precedence_provider_then_cli(self):
        self.set_provider("claude", quota_used_pct=82)
        self.assertEqual(self.recommend()["selection"], "fallback")
        self.set_provider("claude", threshold_pct=90)
        self.assertEqual(self.recommend()["selection"], "primary")
        # An explicit --threshold overrides provider and config defaults alike.
        self.assertEqual(self.recommend("--threshold", "50")["selection"], "fallback")
        self.set_provider("claude", quota_used_pct=20)
        self.config["default_threshold_pct"] = 15
        self.save_config()
        self.assertEqual(self.recommend("--threshold", "90")["selection"], "primary")
        self.assertEqual(self.recommend("--threshold", "0")["selection"], "decision-required")  # all hot
        self.assertEqual(self.recommend("--threshold", "15")["selection"], "fallback")  # claude 20, codex 10
        self.assertEqual(self.recommend()["selection"], "primary")  # claude's own 90% cutoff beats the default 15
        self.drop_provider_key("claude", "threshold_pct")
        self.assertEqual(self.recommend()["selection"], "fallback")  # now the config default 15 applies
        rc, _, stderr = self.invoke("--task", "implementation", "--threshold", "101")
        self.assertEqual(rc, 2)
        self.assertIn("--threshold", stderr)

    def test_stale_quota_ineligible_for_strict(self):
        for label, fields in (
            ("stale", {"quota_updated_at": STALE}),
            ("undated", {"quota_updated_at": None}),
            ("future", {"quota_updated_at": "2026-11-27T21:00:00Z"}),
        ):
            with self.subTest(label=label):
                self.set_provider("claude", **fields)
                result = self.recommend()
                self.assertEqual(result["selection"], "fallback")
                first = result["candidates"][0]
                self.assertEqual(first["state"], "unknown")
                self.assertNotIn("delegate_target", first)
        self.assertIn("future", first["reason"])
        self.set_provider("claude", quota_updated_at=STALE)
        self.assertIn("stale", self.recommend()["candidates"][0]["reason"])
        # stale_quota_hours widens the window.
        self.config["stale_quota_hours"] = 12
        self.save_config()
        self.assertEqual(self.recommend()["selection"], "primary")

    def test_stale_quota_does_not_block_unmetered_ready(self):
        self.add_route(("gemini", "model-g", "high"), ("codex", "model-x", "low"))
        for fields in ({"quota_used_pct": 99, "quota_updated_at": STALE}, {"quota_used_pct": 99}):
            with self.subTest(fields=fields):
                self.set_provider("gemini", **fields)
                result = self.recommend()
                self.assertEqual(result["selection"], "primary")
                self.assertEqual(result["candidates"][0]["state"], "available_unmetered")
        # Fresh data still counts for an unmetered provider.
        self.set_provider("gemini", quota_used_pct=99, quota_updated_at=FRESH)
        self.assertEqual(self.recommend()["selection"], "fallback")

    def test_no_quota_data_unmetered_ready_is_eligible(self):
        self.add_route(("gemini", "model-g", "high"), ("claude", "model-c", "low"))
        result = self.recommend()
        self.assertEqual(result["selection"], "primary")
        self.assertEqual(result["candidates"][0]["state"], "available_unmetered")
        self.assertIsNone(result["candidates"][0]["used_percent"])
        # The same absence on a strict provider is ineligible rather than a crash.
        self.set_provider("claude", quota_policy="strict")
        self.drop_provider_key("claude", "quota_used_pct")
        self.drop_provider_key("claude", "quota_updated_at")
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"))
        result = self.recommend()
        self.assertEqual((result["selection"], result["candidates"][0]["state"]), ("fallback", "unknown"))
        self.assertIn("no quota data", result["candidates"][0]["reason"])

    def test_exhausted_until_future_skips_and_past_does_not(self):
        self.set_provider("claude", exhausted_until=FUTURE)
        result = self.recommend()
        self.assertEqual((result["selection"], result["candidates"][0]["state"]), ("fallback", "hot"))
        self.assertIn(FUTURE, result["candidates"][0]["reason"])
        self.set_provider("claude", exhausted_until=PAST)
        self.assertEqual(self.recommend()["selection"], "primary")
        # The boundary instant is already over; an unmetered provider is skipped the same way.
        self.set_provider("claude", exhausted_until="2026-11-27T20:00:00Z")
        self.assertEqual(self.recommend()["selection"], "primary")
        self.add_route(("gemini", "model-g", "high"), ("codex", "model-x", "low"))
        self.set_provider("gemini", exhausted_until=FUTURE)
        self.assertEqual(self.recommend()["selection"], "fallback")
        self.set_provider("gemini", exhausted_until=None)
        self.assertEqual(self.recommend()["selection"], "primary")

    def test_exhausted_until_with_offset_compares_in_utc(self):
        self.set_provider("claude", exhausted_until="2026-11-27T22:00:00+02:00")  # 20:00Z, over
        self.assertEqual(self.recommend()["selection"], "primary")
        self.set_provider("claude", exhausted_until="2026-11-27T22:30:00+02:00")  # 20:30Z
        self.assertEqual(self.recommend()["selection"], "fallback")

    def test_all_providers_unavailable_needs_a_decision_with_exit_zero(self):
        self.set_provider("claude", quota_used_pct=90)
        self.set_provider("codex", exhausted_until=FUTURE)
        result = self.recommend()
        self.assertEqual((result["selection"], result["delegate_target"]), ("decision-required", None))

    def test_evaluate_quota_rejects_naive_now_and_bad_cooldown(self):
        provider = self.config["providers"]["claude"] | {"quota_policy": "strict"}
        with self.assertRaises(ValueError):
            route_check.evaluate_quota(provider, now_utc=datetime(2026, 11, 27, 20, 0))
        verdict = route_check.evaluate_quota(provider | {"cooldown_hours": "x"}, now_utc=NOW)
        self.assertEqual(verdict["state"], "unknown")
        bad = route_check.evaluate_quota(provider | {"quota_used_pct": True}, now_utc=NOW)
        self.assertEqual((bad["state"], bad["telemetry"]), ("unknown", "malformed"))

    def test_fractional_second_and_offset_timestamps_are_fresh(self):
        for stamp in ("2026-11-27T19:30:00.1Z", "2026-11-27T19:30:00.123456789Z", "2026-11-27T21:30:00+02:00"):
            with self.subTest(stamp=stamp):
                self.set_provider("claude", quota_updated_at=stamp)
                self.assertEqual(self.recommend()["selection"], "primary")


class QuotaEdgeTests(RouteCase):
    """Direct evaluate_quota checks for malformed values, threshold edges and evidence identity."""

    def provider(self, role="claude", **fields):
        return vault_schema.load_config(self.config_path)["providers"][role] | fields

    def state(self, role="claude", *, provider=None, **kwargs):
        provider = self.provider(role) if provider is None else provider
        return route_check.evaluate_quota(provider, role=role, now_utc=NOW, **kwargs)["state"]

    def test_zero_and_exact_threshold(self):
        for value, expected in ((0, "available"), (74.99, "available"), (75.0, "hot"), (100, "hot")):
            with self.subTest(value=value):
                self.assertEqual(self.state(provider=self.provider(quota_used_pct=value)), expected)

    def test_provider_threshold_edges(self):
        for percent, fields, expected in (
            (82, {}, "hot"),
            (82, {"threshold_pct": 100}, "available"),
            (100, {"threshold_pct": 100}, "hot"),
            (0, {"threshold_pct": 0}, "hot"),
            (0, {"threshold_pct": 100}, "available"),
        ):
            with self.subTest(percent=percent, fields=fields):
                provider = self.provider("codex", quota_used_pct=percent, **fields)
                self.assertEqual(self.state("codex", provider=provider), expected)
        # --threshold replaces the provider cutoff; the default reason names the plain threshold.
        provider = self.provider("codex", quota_used_pct=82, threshold_pct=100)
        verdict = route_check.evaluate_quota(provider, role="codex", now_utc=NOW, threshold=50,
                                             use_provider_threshold=False)
        self.assertEqual((verdict["state"], verdict["reason"]),
                         ("hot", "quota_used_pct meets or exceeds the threshold"))
        verdict = route_check.evaluate_quota(provider, role="codex", now_utc=NOW)
        self.assertEqual(verdict["state"], "available")
        provider = self.provider("codex", quota_used_pct=100, threshold_pct=100)
        self.assertIn("100% cutoff for this provider",
                      route_check.evaluate_quota(provider, role="codex", now_utc=NOW)["reason"])

    def test_malformed_quota_values_never_look_healthy(self):
        for role in ("claude", "gemini"):  # strict and unmetered_ready alike
            for value in (True, False, "0", "50", float("nan"), float("inf"), float("-inf"), -0.1, 100.1, [], {}):
                with self.subTest(role=role, value=value):
                    provider = self.provider(role, quota_used_pct=value, quota_updated_at=FRESH)
                    verdict = route_check.evaluate_quota(provider, role=role, now_utc=NOW)
                    self.assertEqual((verdict["state"], verdict["telemetry"]), ("unknown", "malformed"))
            for stamp in ("bad", "2026-11-27T19:30:00", 5, True, "", []):
                with self.subTest(role=role, stamp=stamp):
                    provider = self.provider(role, quota_used_pct=1, quota_updated_at=stamp)
                    self.assertEqual(self.state(role, provider=provider), "unknown")
            for stamp in ("bad", "2026-11-27T19:30:00", 5):
                with self.subTest(role=role, exhausted=stamp):
                    self.assertEqual(self.state(role, provider=self.provider(role, exhausted_until=stamp)),
                                     "unknown")

    def test_cooldowns_prefer_logical_roles_to_machine_specific_ids(self):
        for source, evidence in (
            ("runs", {"recorded_at": FRESH, "outcome": "fail", "notes": "429 rate limit"}),
            ("breadcrumbs", {"timestamp": FRESH, "event": "rate_limit"}),
        ):
            for identity, expected in (
                ({"plan_role": "claude", "provider_id": "gemini-main"}, "available_unmetered"),
                ({"plan_role": "codex", "provider_id": "gemini-main"}, "available_unmetered"),
                ({"plan_role": "GEMINI", "provider_id": "codex-main"}, "hot"),
                ({"role": "Gemini", "provider_id": "codex-main"}, "hot"),
                ({"provider_id": "GEMINI-MAIN"}, "hot"),
                ({"provider": "gemini-main"}, "hot"),
                ({"other_key": "gemini-main"}, "available_unmetered"),  # not a recognised key
                ({}, "available_unmetered"),
            ):
                with self.subTest(source=source, identity=identity):
                    verdict = self.state("gemini", **{source: [evidence | identity]})
                    self.assertEqual(verdict, expected)

    def test_unmetered_cooldown_uses_latest_run_and_valid_breadcrumb(self):
        failure = {"plan_role": "gemini", "recorded_at": FRESH, "outcome": "fail", "notes": "429 rate limit"}
        success = failure | {"recorded_at": "2026-11-27T19:45:00Z", "outcome": "pass"}
        later_failure = failure | {"recorded_at": "2026-11-27T19:50:00Z"}
        breadcrumb = {"provider_id": "gemini-main", "timestamp": FRESH, "event": "rate_limit"}
        self.assertEqual(self.state("gemini", runs=[failure]), "hot")
        self.assertEqual(self.state("gemini", runs=[failure, success]), "available_unmetered")
        self.assertEqual(self.state("gemini", runs=[success, later_failure]), "hot")
        self.assertEqual(self.state("gemini", runs=[failure | {"notes": "unit test failed"}]),
                         "available_unmetered")
        self.assertEqual(self.state("gemini", breadcrumbs=[breadcrumb]), "hot")
        self.assertEqual(self.state("gemini", breadcrumbs=[breadcrumb | {"event": "other"}]),
                         "available_unmetered")
        self.assertEqual(self.state("gemini", breadcrumbs=[breadcrumb | {"timestamp": "bad"}]),
                         "available_unmetered")
        self.assertEqual(self.state("gemini", provider=self.provider("gemini", exhausted_until=FUTURE)), "hot")
        self.assertEqual(self.state("gemini", provider=self.provider(
            "gemini", exhausted_until="2026-11-27T20:00:00Z")), "available_unmetered")

    def test_strict_providers_honor_cooldowns_and_a_provider_cooldown_override(self):
        failure = {"plan_role": "claude", "recorded_at": FRESH, "outcome": "fail", "notes": "429 rate limit"}
        success = failure | {"recorded_at": "2026-11-27T19:45:00Z", "outcome": "pass"}
        breadcrumb = {"provider_id": "claude-main", "timestamp": FRESH, "event": "rate_limit"}
        self.assertEqual(self.state(runs=[failure]), "hot")
        self.assertEqual(self.state(runs=[failure, success]), "available")
        self.assertEqual(self.state(breadcrumbs=[breadcrumb]), "hot")
        # A 30-minute-old failure is outside a 0.25h cooldown, and an invalid override fails closed.
        self.assertEqual(self.state(provider=self.provider(cooldown_hours=0.25), runs=[failure]), "available")
        self.assertEqual(self.state(provider=self.provider(cooldown_hours="x"), breadcrumbs=[breadcrumb]),
                         "unknown")


class ModifierFlagTests(RouteCase):
    def test_hours_and_until_require_mark_exhausted(self):
        for options in (["--task", "implementation", "--hours", "1"], ["--all", "--until", FUTURE]):
            with self.subTest(options=options):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                    route_check.main(["--vault", str(self.root), *options], now_utc=NOW)
                self.assertEqual(caught.exception.code, 2)

    def test_zero_cooldown_default_names_the_right_flags(self):
        self.config["cooldown_hours"] = 0
        self.save_config()
        rc, _, stderr = self.invoke("--mark-exhausted", "claude")
        self.assertEqual(rc, 2)
        self.assertIn("cooldown_hours", stderr)
        self.assertIn("--hours or --until", stderr)
        self.assertEqual(self.invoke("--mark-exhausted", "claude", "--hours", "1")[0], 0)


class BadRouteNoteTests(RouteCase):
    def test_non_string_tier_is_a_clean_one_line_error(self):
        route = self.routing / "Routes" / "implementation.md"
        text = route.read_text(encoding="utf-8").replace('tier: "standard"', 'tier:\n  - "x"')
        self.assertIn('tier:\n  - "x"', text)
        write_text(route, text)
        for options in ([], ["--tier", "small"], ["--tier", "critical", "--author-family", "claude"]):
            with self.subTest(options=options):
                rc, out, stderr = self.invoke("--task", "implementation", *options)
                self.assertEqual((rc, out), (2, None))
                self.assertEqual(len(stderr.strip().splitlines()), 1)
                self.assertIn("tier must be a string", stderr)
                self.assertIn("implementation", stderr)
                self.assertNotIn("Traceback", stderr)
        rc, out, stderr = self.invoke("--all", "--tier", "small")
        self.assertEqual((rc, out), (2, None))
        self.assertIn("tier must be a string", stderr)
        # Valid strings, including an unrecognised one, keep working.
        write_text(route, text.replace('tier:\n  - "x"', 'tier: "weird"'))
        self.assertEqual(self.recommend("--tier", "small")["tier"], "weird")


class CooldownTests(RouteCase):
    def run_note(self, outcome, notes="429 rate limit", when=FRESH, name="recent", role="claude"):
        write_text(self.routing / "Runs" / f"{name}.md",
                   note_text({"type": "run_log", "plan_role": role, "recorded_at": when, "outcome": outcome},
                             f"\n## Routing Takeaway\n{notes}\n"))

    def test_latest_rate_limited_run_makes_provider_hot_until_cooldown_ends(self):
        self.run_note("fail")
        result = self.recommend()
        self.assertEqual((result["selection"], result["candidates"][0]["state"]), ("fallback", "hot"))
        self.assertIn("rate limit", result["candidates"][0]["reason"])
        self.run_note("pass", name="newer", when="2026-11-27T19:45:00Z")
        self.assertEqual(self.recommend()["selection"], "primary")
        (self.routing / "Runs" / "newer.md").unlink()
        self.run_note("fail", when="2026-11-27T17:00:00Z")  # outside the 2h cooldown
        self.assertEqual(self.recommend()["selection"], "primary")
        self.run_note("fail", notes="ordinary test failure")
        self.assertEqual(self.recommend()["selection"], "primary")

    def test_unmetered_provider_run_note_cooldown_selects_the_fallback(self):
        self.add_route(("gemini", "model-g", "high"), ("codex", "model-x", "low"))
        self.assertEqual(self.recommend()["selection"], "primary")
        self.run_note("fail", role="gemini")
        result = self.recommend()
        self.assertEqual((result["selection"], result["candidates"][0]["state"]), ("fallback", "hot"))
        self.run_note("pass", name="newer", when="2026-11-27T19:45:00Z", role="gemini")
        self.assertEqual(self.recommend()["selection"], "primary")

    def test_breadcrumbs_are_optional_and_never_read_by_default(self):
        crumbs = self.root / "crumbs.jsonl"
        write_text(crumbs, json.dumps({"event": "rate_limit", "timestamp": FRESH, "plan_role": "claude"}) + "\n")
        self.assertEqual(self.recommend()["selection"], "primary")
        result = self.recommend("--breadcrumbs", str(crumbs))
        self.assertEqual(result["selection"], "fallback")
        self.assertIn("breadcrumb", result["candidates"][0]["reason"])
        self.assertEqual(self.recommend("--breadcrumbs", str(self.root / "absent.jsonl"))["selection"], "primary")
        write_text(crumbs, "not json\n")
        rc, _, stderr = self.invoke("--task", "implementation", "--breadcrumbs", str(crumbs))
        self.assertEqual(rc, 2)
        self.assertIn("invalid JSONL breadcrumb", stderr)


class FailoverTests(RouteCase):
    def test_failover_only_on_exhaustion(self):
        self.set_provider("claude", failover_to="codex")
        # Healthy primary: failover is configured but never used (no per-turn alternation).
        for _ in range(2):
            result = self.recommend()
            self.assertEqual(result["selection"], "primary")
            self.assertEqual(result["delegate_target"]["provider_id"], "claude-main")
            self.assertNotIn("failover_from", result)
        # Real exhaustion by quota follows failover_to with the same model.
        self.set_provider("claude", quota_used_pct=90)
        result = self.recommend()
        self.assertEqual(result["selection"], "primary")
        self.assertEqual(result["failover_from"], "claude")
        self.assertEqual(result["delegate_target"], self.target(
            "codex-main", "model-c", reasoning_effort="high"))
        self.assertIn("failover from claude", result["candidates"][0]["reason"])
        # So does an exhausted_until mark.
        self.set_provider("claude", quota_used_pct=10, exhausted_until=FUTURE)
        self.assertEqual(self.recommend()["delegate_target"]["provider_id"], "codex-main")
        # Not exhaustion: unknown or ineligible providers never trigger failover.
        self.set_provider("claude", exhausted_until=None, quota_updated_at=STALE)
        result = self.recommend()
        self.assertEqual((result["selection"], result["delegate_target"]["model"]), ("fallback", "model-x"))
        self.assertNotIn("failover_from", result)
        self.set_provider("claude", quota_updated_at=FRESH)
        self.add_model("claude", "model-c", "claude", status="untested")
        result = self.recommend()
        self.assertEqual(result["selection"], "fallback")
        self.assertNotIn("failover_from", result)

    def test_failover_chain_skips_hot_targets_and_reports_unverifiable_seat(self):
        self.set_provider("claude", failover_to="codex", quota_used_pct=90)
        self.set_provider("codex", failover_to="gemini", quota_used_pct=90)
        result = self.recommend()
        self.assertEqual(result["delegate_target"]["provider_id"], "gemini-main")
        self.assertEqual(result["failover_from"], "claude")
        # A failover target that is merely unverifiable (strict, no data) leaves the primary unconfirmed.
        self.set_provider("claude", failover_to="codex", quota_used_pct=90)
        self.drop_provider_key("codex", "failover_to")
        self.drop_provider_key("codex", "quota_updated_at")
        self.add_route(("claude", "model-c", "high"), ("gemini", "model-g", "low"))
        result = self.recommend()
        self.assertEqual(result["selection"], "fallback")
        self.assertEqual(result["candidates"][0]["state"], "unknown")
        self.assertIn("failover codex", result["candidates"][0]["reason"])

    def test_failover_target_still_passes_every_gate(self):
        self.add_route(("claude", "model-c", "high"), ("gemini", "model-g", "low"))
        self.set_provider("claude", failover_to="codex", quota_used_pct=90)
        self.set_provider("codex", quota_used_pct=95)  # the failover target is exhausted too
        result = self.recommend()
        self.assertEqual((result["selection"], result["delegate_target"]["provider_id"]),
                         ("fallback", "gemini-main"))
        self.assertEqual(result["candidates"][0]["state"], "hot")
        self.assertNotIn("failover_from", result)
        # The author-family rule applies to the failover provider's own model card family.
        self.set_provider("codex", quota_used_pct=10)
        self.add_model("codex", "model-c", "codex")
        result = self.recommend("--author-family", "codex")
        self.assertEqual(result["candidates"][0]["state"], "unknown")
        self.assertIn("failover codex: same family as the author", result["candidates"][0]["reason"])
        self.assertEqual(result["delegate_target"]["provider_id"], "gemini-main")


class CriticalReviewTests(RouteCase):
    def setUp(self):
        super().setUp()
        self.add_critical_route()

    def provider_ids(self, result):
        return [target["provider_id"] for target in result["reviewers"]]

    def test_critical_review_excludes_author_family(self):
        for author, expected in (("claude", ["codex-main", "gemini-main"]),
                                 ("codex", ["claude-main", "gemini-main"]),
                                 ("gemini", ["claude-main", "codex-main"])):
            with self.subTest(author=author):
                result = self.recommend("--author-family", author, task="critical-review")
                self.assertEqual((result["tier"], result["selection"]), ("critical", "critical-panel"))
                self.assertEqual(self.provider_ids(result), expected)
                self.assertEqual(result["delegate_target"], result["reviewers"][0])
                self.assertIsNone(result["emergency_standin"])
                families = {c["model_family"] for c in result["candidates"]
                            if c.get("delegate_target")}
                self.assertNotIn(author, families)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual(result["reviewers"][0]["options"], {"reasoning_effort": "xhigh"})
        self.assertEqual(result["reviewers"][1]["options"], {"thinking_level": "xhigh"})

    def test_critical_review_decision_required_when_one_reviewer(self):
        self.set_provider("codex", quota_used_pct=90)  # out of usage
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], result["delegate_target"]), ("decision-required", None))
        self.assertEqual(self.provider_ids(result), ["gemini-main"])
        self.assertIn("only 1 eligible reviewer", result["reason"])
        standin = result["emergency_standin"]
        self.assertEqual(standin["delegate_target"]["provider_id"], "claude-main")
        self.assertIn("same family as the author", standin["label"])
        self.assertIn("R-REVIEW-01", standin["label"])
        self.assertIn("re-verify", standin["label"])
        # Unavailable for a reason other than usage: no stand-in is suggested.
        self.set_provider("codex", quota_used_pct=10)
        self.add_model("codex", "model-x", "codex", status="untested")
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], self.provider_ids(result)), ("decision-required", ["gemini-main"]))
        self.assertIsNone(result["emergency_standin"])

    def test_critical_panel_fails_over_to_a_second_seat_of_the_same_family(self):
        self.set_provider("codex2", family="codex", instance_id="codex-two", effort_key="reasoning_effort",
                          quota_used_pct=10, quota_updated_at=FRESH)
        self.set_provider("codex", failover_to="codex2", quota_used_pct=90)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], self.provider_ids(result)),
                         ("critical-panel", ["codex-two", "gemini-main"]))
        seat = [c for c in result["candidates"] if c["leg"] == "fallback"][0]
        self.assertEqual((seat["failover_from"], seat["model_family"]), ("codex", "codex"))
        self.assertEqual(result["reviewers"][0]["options"], {"reasoning_effort": "xhigh"})
        # Both seats exhausted: one reviewer remains and the labelled stand-in is offered.
        self.set_provider("codex2", quota_used_pct=90)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], self.provider_ids(result)), ("decision-required", ["gemini-main"]))
        self.assertIsNotNone(result["emergency_standin"])
        # The second seat never turns the author's own family into a reviewer.
        self.set_provider("codex2", quota_used_pct=10)
        result = self.recommend("--author-family", "codex", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["claude-main", "gemini-main"])

    def test_provider_threshold_preserves_two_critical_reviewer_families(self):
        self.set_provider("codex", quota_used_pct=82)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["gemini-main"])
        self.set_provider("codex", threshold_pct=100)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], self.provider_ids(result)),
                         ("critical-panel", ["codex-main", "gemini-main"]))
        # An explicit --threshold applies to every provider and overrides the per-provider cutoff.
        result = self.recommend("--author-family", "claude", "--threshold", "50", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["gemini-main"])

    def test_critical_review_with_no_reviewer_has_no_standin(self):
        self.set_provider("codex", quota_used_pct=90)
        self.set_provider("gemini", exhausted_until=FUTURE)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual((result["selection"], result["reviewers"], result["emergency_standin"]),
                         ("decision-required", [], None))

    def test_critical_review_requires_author_family(self):
        for options in (("--tier", "critical"), ()):
            task = "critical-review" if not options else "implementation"
            result = self.recommend(*options, task=task)
            self.assertEqual((result["selection"], result["delegate_target"], result["reviewers"]),
                             ("decision-required", None, []))
            self.assertIn("--author-family", result["reason"])

    def test_critical_review_needs_two_distinct_families(self):
        self.add_route(("claude", "model-c", "xhigh"), ("claude", "model-c", "xhigh"),
                       task="critical-review", tier="critical", escalation_model="")
        result = self.recommend("--author-family", "codex", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["claude-main"])
        self.assertEqual(result["selection"], "decision-required")

    def test_critical_family_must_be_attested_and_match_its_provider(self):
        self.add_model("gemini", "model-g", "claude")  # a Claude model on a Gemini provider
        result = self.recommend("--author-family", "codex", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["claude-main"])
        reason = [c for c in result["candidates"] if c["leg"] == "escalation"][0]["reason"]
        self.assertIn("matches its provider", reason)
        self.add_model("gemini", "model-g", "other")
        self.set_provider("gemini", family="other")
        result = self.recommend("--author-family", "codex", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["claude-main"])

    def test_tier_critical_on_any_route_uses_critical_review_route_legs(self):
        result = self.critical("claude")
        self.assertEqual((result["task_class"], result["selection"]), ("implementation", "critical-panel"))
        self.assertEqual(self.provider_ids(result), ["codex-main", "gemini-main"])
        # Without a critical-review route the task's own legs form the panel.
        (self.routing / "Routes" / "critical-review.md").unlink()
        result = self.critical("claude")
        self.assertEqual(self.provider_ids(result), ["codex-main"])
        self.assertEqual(result["selection"], "decision-required")

    def test_route_tier_critical_always_needs_the_panel(self):
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "high"), tier="critical")
        result = self.recommend("--author-family", "gemini")
        self.assertEqual((result["selection"], result["tier"]), ("critical-panel", "critical"))

    def test_critical_panel_checks_model_card_status_and_quota(self):
        self.add_model("codex", "model-x", "codex", status="archived")
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["gemini-main"])
        self.add_model("codex", "model-x", "codex")
        self.set_provider("codex", quota_used_pct=80)
        result = self.recommend("--author-family", "claude", task="critical-review")
        self.assertEqual(self.provider_ids(result), ["gemini-main"])


class GateTests(RouteCase):
    def test_same_family_as_author_is_skipped_for_non_critical_work(self):
        result = self.recommend("--author-family", "claude")
        self.assertEqual(result["selection"], "fallback")
        self.assertEqual(result["candidates"][0]["reason"], "same family as the author")
        self.assertEqual(self.recommend("--author-family", "codex")["selection"], "primary")

    def test_standard_review_requires_an_author_family(self):
        self.add_route(("codex", "model-x", "high"), ("gemini", "model-g", "high"), task="standard-review")
        result = self.recommend(task="standard-review")
        self.assertEqual((result["selection"], result["delegate_target"]), ("decision-required", None))
        self.assertIn("--author-family", result["reason"])
        result = self.recommend("--author-family", "codex", task="standard-review")
        self.assertEqual((result["selection"], result["delegate_target"]["provider_id"]),
                         ("fallback", "gemini-main"))

    def test_model_card_status_fails_closed(self):
        for status in ("untested", "archived", "experimental", ""):
            with self.subTest(status=status):
                self.add_model("claude", "model-c", "claude", status=status)
                result = self.recommend()
                self.assertEqual(result["selection"], "fallback")
                self.assertIn("not active", result["candidates"][0]["reason"])
        write_text(self.routing / "Models" / "claude-model-c.md",
                   note_text({"type": "model", "plan_role": "claude", "model_id": "model-c",
                              "model_family": "claude"}))
        result = self.recommend()
        self.assertEqual(result["selection"], "fallback")
        self.assertIn("missing, not active", result["candidates"][0]["reason"])

    def test_missing_model_card_and_unknown_role_are_ineligible_not_crashes(self):
        self.add_route(("claude", "no-such-model", "high"), ("nobody", "model-x", "high"))
        result = self.recommend()
        self.assertEqual(result["selection"], "decision-required")
        self.assertEqual(result["candidates"][0]["reason"], "no matching model card")
        self.assertIn("unknown role or provider", result["candidates"][1]["reason"])

    def test_allowed_task_classes_restrict_a_model(self):
        self.add_model("claude", "model-c", "claude", allowed_task_classes=["deep-dive"])
        result = self.recommend()
        self.assertEqual(result["selection"], "fallback")
        self.assertEqual(result["candidates"][0]["reason"], "model is restricted to task classes: deep-dive")
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"), task="deep-dive")
        self.assertEqual(self.recommend(task="deep-dive")["selection"], "primary")
        write_text(self.routing / "Models" / "claude-model-c.md", note_text(
            {"type": "model", "status": "active", "plan_role": "claude", "model_id": "model-c",
             "model_family": "claude", "allowed_task_classes": []}))
        rc, result, _ = self.invoke("--task", "implementation")
        self.assertEqual(rc, 0)
        self.assertIn("allowed_task_classes", " ".join(result["errors"]))
        self.assertEqual(result["selection"], "fallback")  # the rejected card is not indexed

    def test_tier_override_only_raises_and_default_tier_is_standard(self):
        result = self.recommend()
        self.assertEqual(result["tier"], "standard")
        self.assertEqual(self.recommend("--tier", "small")["tier"], "standard")
        self.assertEqual(self.recommend("--tier", "critical", "--author-family", "gemini")["tier"], "critical")
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"), tier="small")
        self.assertEqual(self.recommend()["tier"], "small")
        self.assertEqual(self.recommend("--tier", "standard")["tier"], "standard")

    def test_single_session_provider_is_skipped_while_running(self):
        self.set_provider("claude", single_session=True)
        self.assertEqual(self.recommend("--running-providers", "none")["selection"], "primary")
        for running in ("claude", "claude-main", "CLAUDE", "codex,claude"):
            with self.subTest(running=running):
                result = self.recommend("--running-providers", running)
                self.assertEqual(result["selection"], "fallback")
                self.assertIn("already running", result["candidates"][0]["reason"])
        # Only providers that opt in are affected; the env var works like the flag.
        self.assertEqual(self.recommend("--running-providers", "codex")["selection"], "primary")
        with patch.dict(os.environ, {route_check.RUNNING_ENV_VAR: "claude"}):
            self.assertEqual(self.recommend()["selection"], "fallback")
        rc, _, stderr = self.invoke("--task", "implementation", "--running-providers", "mystery")
        self.assertEqual(rc, 2)
        self.assertIn("unknown role or provider", stderr)

    def test_effort_key_comes_from_the_card_or_the_provider(self):
        self.add_model("claude", "model-c", "claude", effort_option="think")
        self.assertEqual(self.recommend()["delegate_target"]["options"], {"think": "high"})
        self.add_model("claude", "model-c", "claude", effort_option="")
        self.assertEqual(self.recommend()["delegate_target"]["options"], {})
        self.add_model("claude", "model-c", "claude")
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"),
                       primary_extra_options='{"flag":true,"effort":"low"}')
        self.assertEqual(self.recommend()["delegate_target"]["options"], {"flag": True, "effort": "high"})
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"),
                       primary_extra_options="[1]")
        result = self.recommend()
        self.assertEqual(result["selection"], "fallback")
        self.assertIn("invalid options", result["candidates"][0]["reason"])

    def test_escalation_note_when_the_escalation_model_matches_the_author(self):
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"), escalation_model="model-g")
        self.assertNotIn("escalation_note", self.recommend("--author-family", "codex"))
        result = self.recommend("--author-family", "gemini")
        self.assertIn("same family as the author (gemini)", result["escalation_note"])
        self.assertEqual(result["escalation_model"], "model-g")


class CliTests(RouteCase):
    def test_unknown_task_exits_one_and_all_lists_every_active_route(self):
        rc, result, stderr = self.invoke("--task", "nonexistent")
        self.assertEqual(rc, 1)
        self.assertIn("Unknown task class", result["error"])
        self.add_route(("claude", "model-c", "high"), ("codex", "model-x", "low"), task="alpha")
        write_text(self.routing / "Routes" / "inactive.md", note_text(
            {"type": "route", "status": "archived", "task_class": "zeta"}))
        rc, report, _ = self.invoke("--all")
        self.assertEqual(rc, 0)
        self.assertEqual([r["task_class"] for r in report["routes"]], ["alpha", "implementation"])

    def test_quota_report_lists_models_from_cards_and_expected_models(self):
        self.set_provider("claude", quota_used_pct=90, expected_models=["model-c", "model-z"])
        rc, report, _ = self.invoke("--quotas")
        self.assertEqual(rc, 0)
        models = report["quotas"]["claude"]["models"]
        self.assertEqual(models["model-c"]["state"], "hot")
        self.assertEqual(models["model-z"]["reason"], "no matching model card")
        self.assertEqual(report["quotas"]["gemini"]["models"]["model-g"]["state"], "available_unmetered")
        self.assertEqual(report["quotas"]["claude"]["provider_id"], "claude-main")

    def test_text_output_is_readable(self):
        self.set_provider("claude", quota_used_pct=90)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = route_check.main(["--vault", str(self.root), "--task", "implementation", "--quotas"],
                                  now_utc=NOW)
        out = stdout.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("implementation: fallback", out)
        self.assertIn("primary: hot", out)
        self.assertIn("codex (codex-main):", out)

    def test_usage_error_when_nothing_requested(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            route_check.main(["--vault", str(self.root)])
        self.assertEqual(caught.exception.code, 2)

    def test_missing_vault_routing_directory_is_a_one_line_error(self):
        rc, _, stderr = self.invoke("--all", "--vault", str(self.root / "nowhere"))
        self.assertEqual(rc, 2)
        self.assertEqual(len(stderr.strip().splitlines()), 1)
        self.assertIn("vault routing directory not found", stderr)

    def test_bad_notes_are_reported_not_fatal_and_crlf_bom_notes_parse(self):
        write_text(self.routing / "Routes" / "broken.md", "---\nbad line\n---\n")
        route_path = self.routing / "Routes" / "implementation.md"
        text = route_path.read_text(encoding="utf-8")
        for newline, bom in (("\r\n", False), ("\r\n", True), ("\n", True)):
            with self.subTest(newline=newline, bom=bom):
                write_text(route_path, ("﻿" if bom else "") + text.replace("\n", newline), newline="")
                rc, result, _ = self.invoke("--task", "implementation")
                self.assertEqual((rc, result["selection"]), (0, "primary"))
                self.assertTrue(any("broken.md" in message for message in result["errors"]))


class MissingConfigTests(RouteCase):
    def test_missing_config_exits_nonzero_with_hint_no_traceback(self):
        missing = self.root / "absent.json"
        for label, args, env in (
            ("flag", ["--config", str(missing)], {}),
            ("env", [], {vault_schema.CONFIG_ENV_VAR: str(missing)}),
        ):
            with self.subTest(label=label), patch.dict(os.environ, env):
                for command in (["--task", "implementation"], ["--all"], ["--mark-exhausted", "claude"]):
                    rc, out, stderr = self.invoke(*args, *command)
                    self.assertEqual(rc, 2)
                    self.assertIsNone(out)
                    self.assertEqual(len(stderr.strip().splitlines()), 1)
                    self.assertIn("config/providers.example.json", stderr)
                    self.assertIn("route_check.py: error:", stderr)
                    self.assertNotIn("Traceback", stderr)

    def test_malformed_config_is_a_one_line_error(self):
        for text in ("{not json", "[]", json.dumps({"providers": {"x": {"family": "nope"}}})):
            with self.subTest(text=text):
                write_text(self.config_path, text)
                rc, _, stderr = self.invoke("--task", "implementation")
                self.assertEqual(rc, 2)
                self.assertEqual(len(stderr.strip().splitlines()), 1)
                self.assertIn("config/providers.example.json", stderr)
                self.assertNotIn("Traceback", stderr)

    def test_subprocess_missing_config_has_no_traceback(self):
        env = {key: value for key, value in os.environ.items() if key != vault_schema.CONFIG_ENV_VAR}
        env[vault_schema.CONFIG_ENV_VAR] = str(self.root / "gone.json")
        proc = subprocess.run([sys.executable, str(SCRIPTS / "route_check.py"), "--all", "--vault", str(self.root)],
                              capture_output=True, text=True, cwd=self.root, env=env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("config/providers.example.json", proc.stderr)
        self.assertEqual(proc.stdout, "")


class ExhaustedMarkTests(RouteCase):
    def setUp(self):
        super().setUp()
        self.config = {
            "schema_version": 1, "machine_id": "box", "custom_top_level": {"keep": [1, {"x": None}]},
            "providers": provider_set(),
        }
        self.config["providers"]["claude"]["future_setting"] = {"deep": ["é", 2.5]}
        self.save_config()
        self.original = json.loads(self.config_path.read_text(encoding="utf-8"))

    def mark(self, *options):
        return self.invoke(*options)

    def temp_files(self):
        return [path.name for path in self.root.glob(".tmp-*")]

    def test_mark_and_clear_exhausted_roundtrip(self):
        self.assertEqual(self.recommend()["selection"], "primary")
        rc, out, stderr = self.mark("--mark-exhausted", "claude", "--hours", "3")
        self.assertEqual((rc, stderr), (0, ""))
        self.assertEqual(out["exhausted_until"], "2026-11-27T23:00:00Z")
        self.assertEqual((out["plan_role"], out["provider_id"]), ("claude", "claude-main"))
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data["providers"]["claude"]["exhausted_until"], "2026-11-27T23:00:00Z")
        # Everything else, including unknown keys, is preserved.
        expected = copy.deepcopy(self.original)
        expected["providers"]["claude"]["exhausted_until"] = "2026-11-27T23:00:00Z"
        self.assertEqual(data, expected)
        result = self.recommend()
        self.assertEqual((result["selection"], result["candidates"][0]["state"]), ("fallback", "hot"))
        rc, out, _ = self.mark("--clear-exhausted", "claude-main")  # the provider id works too
        self.assertEqual((rc, out["exhausted_until"]), (0, None))
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8")), self.original)
        self.assertEqual(self.recommend()["selection"], "primary")
        # Clearing an unmarked provider is a harmless no-op.
        self.assertEqual(self.mark("--clear-exhausted", "codex")[0], 0)
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8")), self.original)
        self.assertEqual(self.temp_files(), [])

    def test_until_hours_default_and_validation(self):
        rc, out, _ = self.mark("--mark-exhausted", "codex", "--until", "2026-11-28T01:00:00+02:00")
        self.assertEqual((rc, out["exhausted_until"]), (0, "2026-11-27T23:00:00Z"))
        rc, out, _ = self.mark("--mark-exhausted", "codex")  # default: cooldown_hours (2)
        self.assertEqual((rc, out["exhausted_until"]), (0, "2026-11-27T22:00:00Z"))
        before = self.config_path.read_bytes()
        for options in (["--hours", "0"], ["--hours", "800"], ["--hours", "nan"], ["--hours", "-1"],
                        ["--until", "2026-11-27T22:00:00"], ["--until", "soon"],
                        ["--hours", "1", "--until", "2026-11-28T01:00:00Z"]):
            with self.subTest(options=options):
                rc, out, stderr = self.mark("--mark-exhausted", "codex", *options)
                self.assertEqual((rc, out), (2, None))
                self.assertEqual(len(stderr.strip().splitlines()), 1)
        rc, _, stderr = self.mark("--mark-exhausted", "nobody", "--hours", "1")
        self.assertEqual(rc, 2)
        self.assertIn("unknown role or provider", stderr)
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_write_is_atomic_and_failure_leaves_the_original_intact(self):
        before = self.config_path.read_bytes()
        with patch.object(route_check.os, "replace", side_effect=OSError("synthetic replace failure")):
            rc, _, stderr = self.mark("--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 2)
        self.assertIn("synthetic replace failure", stderr)
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertEqual(self.temp_files(), [])
        replaced = []
        real_replace = os.replace

        def spy(source, destination):
            replaced.append((Path(source).name, Path(destination)))
            return real_replace(source, destination)

        with patch.object(route_check.os, "replace", side_effect=spy), \
                patch.object(route_check.os, "fsync", wraps=os.fsync) as fsync:
            rc, _, _ = self.mark("--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 0)
        self.assertEqual(len(replaced), 1)
        self.assertTrue(replaced[0][0].startswith(".tmp-"))
        self.assertEqual(replaced[0][1], self.config_path)
        self.assertGreaterEqual(fsync.call_count, 1)
        self.assertEqual(self.temp_files(), [])

    def test_symlinked_config_keeps_the_link(self):
        link = self.root / "link.json"
        try:
            link.symlink_to(self.config_path)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlinks on this account")
        rc, _, _ = self.mark("--config", str(link), "--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 0)
        self.assertTrue(link.is_symlink())
        self.assertIn("exhausted_until", self.config_path.read_text(encoding="utf-8"))

    def test_example_config_is_never_touched_by_default(self):
        digest = hashlib.sha256(REPO_EXAMPLE.read_bytes()).hexdigest()
        # The default path (no --config) is the env/providers.json path, never the example.
        rc, _, _ = self.mark("--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 0)
        # Even when the environment points at an example-named file, writing needs an explicit --config.
        example_copy = self.root / "providers.example.json"
        shutil.copyfile(REPO_EXAMPLE, example_copy)
        copy_digest = hashlib.sha256(example_copy.read_bytes()).hexdigest()
        with patch.dict(os.environ, {vault_schema.CONFIG_ENV_VAR: str(example_copy)}):
            rc, _, stderr = self.mark("--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 2)
        self.assertIn("refusing to modify", stderr)
        self.assertEqual(hashlib.sha256(example_copy.read_bytes()).hexdigest(), copy_digest)
        self.assertEqual(hashlib.sha256(REPO_EXAMPLE.read_bytes()).hexdigest(), digest)
        rc, _, _ = self.mark("--config", str(example_copy), "--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 0)  # an explicit path is honoured

    def test_permission_bits_are_preserved(self):
        if os.name == "nt":
            self.skipTest("POSIX permission bits only")
        os.chmod(self.config_path, 0o640)
        self.assertEqual(self.mark("--mark-exhausted", "claude", "--hours", "1")[0], 0)
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o640)

    def test_text_output_names_the_change(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = route_check.main(["--mark-exhausted", "claude", "--hours", "1"], now_utc=NOW)
        self.assertEqual(rc, 0)
        self.assertIn("claude (claude-main): exhausted_until=2026-11-27T21:00:00Z", stdout.getvalue())
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            route_check.main(["--clear-exhausted", "claude"], now_utc=NOW)
        self.assertIn("cleared exhausted_until", stdout.getvalue())

    def test_failed_config_validation_blocks_marking(self):
        write_text(self.config_path, "{broken")
        rc, _, stderr = self.mark("--mark-exhausted", "claude", "--hours", "1")
        self.assertEqual(rc, 2)
        self.assertIn("config/providers.example.json", stderr)
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), "{broken")


class RelocatedRepoTests(unittest.TestCase):
    """Review Focus 2: spaces, non-ASCII characters and an unrelated working directory."""

    def test_repo_with_spaces_and_non_ascii_runs_from_any_cwd(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "répo with spaces 日本"
            scripts = repo / "04-Playbooks" / "scripts"
            scripts.mkdir(parents=True)
            for name in ("route_check.py", "vault_schema.py"):
                shutil.copyfile(SCRIPTS / name, scripts / name)
            write_text(repo / "config" / "providers.json", json.dumps({"providers": provider_set()}))
            routing = repo / "01-Routing"
            write_text(routing / "Models" / "m.md", note_text(
                {"type": "model", "status": "active", "plan_role": "gemini", "model_id": "model-g",
                 "model_family": "gemini"}))
            write_text(routing / "Routes" / "r.md", note_text(
                {"type": "route", "status": "active", "task_class": "implementation", "tier": "standard",
                 "primary_plan_role": "gemini", "primary_model": "model-g", "primary_effort": "high",
                 "fallback_plan_role": "gemini", "fallback_model": "model-g", "fallback_effort": "low"}))
            elsewhere = Path(temp) / "else where"
            elsewhere.mkdir()
            env = {key: value for key, value in os.environ.items()
                   if key not in (vault_schema.CONFIG_ENV_VAR, route_check.RUNNING_ENV_VAR)}
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(scripts / "route_check.py"), "--task", "implementation", "--json"],
                capture_output=True, text=True, encoding="utf-8", cwd=elsewhere, env=env)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""), proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["selection"], "primary")
            self.assertEqual(result["delegate_target"]["provider_id"], "gemini-main")
            # Marking resolves the same default config next to the script.
            proc = subprocess.run(
                [sys.executable, str(scripts / "route_check.py"), "--mark-exhausted", "gemini",
                 "--hours", "1", "--json"],
                capture_output=True, text=True, encoding="utf-8", cwd=elsewhere, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("exhausted_until",
                          (repo / "config" / "providers.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

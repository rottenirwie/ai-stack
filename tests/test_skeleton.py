"""Checks that the vault skeleton at the repo root is complete, lints clean and routes.

Run from the repo root with ``python -m unittest discover -s tests -v``. Standard library only.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "04-Playbooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from vault_schema import BYTE_CAPS, REQUIRED_ANCHORS, parse_frontmatter  # noqa: E402

LINT = SCRIPTS / "vault_lint.py"
ROUTE_CHECK = SCRIPTS / "route_check.py"
EXAMPLE_CONFIG = ROOT / "config" / "providers.example.json"
HARD_INVARIANTS = ROOT / "04-Playbooks" / "Hard-Invariants.md"

EXAMPLE_TASK_CLASSES = {
    "everyday-coding",
    "small-build",
    "standard-review",
    "critical-review",
    "deep-research",
    "bulk-triage",
}

REQUIRED_FILES = [
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "Home.md",
    "01-Routing/Routing-Playbook.md",
    "01-Routing/Runs/.gitkeep",
    "01-Routing/Plans/plan-claude.md",
    "01-Routing/Plans/plan-codex.md",
    "01-Routing/Plans/plan-gemini.md",
    "01-Routing/Recipes/recipe-cross-vendor-review.md",
    "01-Routing/Recipes/recipe-fanout-audit.md",
    "01-Routing/Recipes/recipe-feature-build-pipeline.md",
    "02-Memory/hot.md", "02-Memory/decisions.md", "02-Memory/learnings.md",
    "02-Memory/profile.md", "02-Memory/vault-changelog.md",
    "03-Projects/Example-Project/Example-Project-Hub.md",
    "04-Playbooks/Hard-Invariants.md",
    "04-Playbooks/child-rules.md",
    "04-Playbooks/global-pointer.md",
    "04-Playbooks/Subagent-Brief-Template.md",
    "04-Playbooks/Skills-Index.md",
    "05-Wiki/MOCs/MOC-AI-Stack.md",
    "99-Templates/Template-Learning.md",
    "99-Templates/Template-Model.md",
    "99-Templates/Template-Project-Hub.md",
    "99-Templates/Template-Route.md",
    "99-Templates/Template-Run-Log.md",
] + [f"01-Routing/Routes/route-{name}.md" for name in sorted(EXAMPLE_TASK_CLASSES)]

# Skeleton areas that must carry no personal or setup-specific strings. Patterns are assembled
# from fragments so this file does not itself contain the strings it forbids.
SKELETON_PATHS = [
    "AGENTS.md", "CLAUDE.md", "GEMINI.md", "Home.md", "00-Bases", "01-Routing", "02-Memory",
    "03-Projects", "04-Playbooks", "05-Wiki", "99-Templates",
]
FORBIDDEN = [
    "".join(parts)
    for parts in (
        ("C:", "/Users"), ("C:", "\\Users"), ("/Us", "ers/"), ("~/.", "t3"),
    )
]


def run_python(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(script), *args],
        cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


def skeleton_files():
    for name in SKELETON_PATHS:
        path = ROOT / name
        if path.is_file():
            yield path
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                # The scripts and their tests are tested by their own test modules.
                if (
                    child.is_file() and "__pycache__" not in child.parts and child.suffix != ".pyc"
                    and "scripts" not in child.relative_to(path).parts
                ):
                    yield child


def fresh_quota_config(directory: Path) -> Path:
    """A copy of the example config whose strict providers carry fresh, low quota data."""
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for provider in config["providers"].values():
        provider["quota_used_pct"] = 10
        provider["quota_updated_at"] = now
    target = directory / "providers.json"
    target.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return target


class SkeletonFilesTest(unittest.TestCase):
    def test_required_files_exist(self):
        missing = [name for name in REQUIRED_FILES if not (ROOT / name).is_file()]
        self.assertEqual(missing, [])

    def test_byte_capped_files_are_within_their_caps(self):
        caps = {
            "AGENTS.md": BYTE_CAPS["agents_md"],
            "04-Playbooks/child-rules.md": BYTE_CAPS["child_rules_md"],
            "04-Playbooks/global-pointer.md": BYTE_CAPS["global_pointer"],
            "02-Memory/hot.md": BYTE_CAPS["hot_md"],
            "02-Memory/learnings.md": BYTE_CAPS["learnings_md"],
        }
        for name, cap in caps.items():
            with self.subTest(name=name):
                size = len((ROOT / name).read_text(encoding="utf-8-sig").replace("\r\n", "\n").encode("utf-8"))
                self.assertLessEqual(size, cap)

    def test_agents_md_is_static_and_names_the_contract(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8-sig")
        for needle in ("route_check.py", "Hard-Invariants", "child-rules", "hot.md", "single writer"):
            with self.subTest(needle=needle):
                self.assertIn(needle.lower(), text.lower())
        self.assertNotRegex(text, r"\b20\d\d-\d\d-\d\d\b", "AGENTS.md must hold no dates")

    def test_claude_and_gemini_files_point_at_agents_md(self):
        for name in ("CLAUDE.md", "GEMINI.md"):
            with self.subTest(name=name):
                self.assertIn("AGENTS.md", (ROOT / name).read_text(encoding="utf-8-sig"))

    def test_no_personal_or_setup_specific_strings(self):
        offenders = []
        for path in skeleton_files():
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                continue
            lowered = text.lower()
            relative = path.relative_to(ROOT).as_posix()
            offenders += [f"{relative}: {term}" for term in FORBIDDEN if term.lower() in lowered]
        self.assertEqual(offenders, [])

    def test_commands_use_python_and_relative_forward_slash_paths(self):
        offenders = []
        for path in skeleton_files():
            if path.suffix != ".md":
                continue
            text = path.read_text(encoding="utf-8-sig")
            for match in re.finditer(r"\bpy\s+-3|\bpython3\b|(?<![A-Za-z])[A-Za-z]:(?:\\|/(?!/))", text):
                offenders.append(f"{path.relative_to(ROOT).as_posix()}: {match.group(0)}")
        self.assertEqual(offenders, [])

    def test_model_cards_carry_the_example_banner(self):
        cards = sorted((ROOT / "01-Routing" / "Models").glob("*.md"))
        self.assertTrue(cards)
        for card in cards:
            with self.subTest(card=card.name):
                self.assertIn("EXAMPLE — edit to match the models you actually have", card.read_text(encoding="utf-8-sig"))


class AnchorTest(unittest.TestCase):
    def test_every_required_anchor_is_present_once_with_a_bold_rule(self):
        text = HARD_INVARIANTS.read_text(encoding="utf-8-sig")
        for anchor in REQUIRED_ANCHORS:
            with self.subTest(anchor=anchor):
                self.assertEqual(text.count(f"<!-- {anchor} -->"), 1)
                self.assertRegex(text, rf"<!-- {re.escape(anchor)} -->\s*\n\s*\*\*{re.escape(anchor)}\.\*\* \S")

    def test_anchor_ids_are_the_generic_list(self):
        self.assertEqual(
            REQUIRED_ANCHORS,
            [
                "R-CLAIM-01", "R-CLAIM-02", "R-CLAIM-03", "R-CLAIM-04",
                "R-REVIEW-01", "R-REVIEW-02", "R-REVIEW-03", "R-REVIEW-04",
                "R-SECRET-01", "R-RESEARCH-01", "R-MODEL-01", "R-CONT-01", "R-CONT-02", "R-LIVE-01",
            ],
        )


class LintTest(unittest.TestCase):
    def _lint(self, cwd: Path, vault: str):
        result = run_python(LINT, vault, "--json", "--check-anchors", "--check-file-links", cwd=cwd)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stderr.strip(), "")
        return result, json.loads(result.stdout)

    def test_repo_root_lints_with_zero_errors_from_the_repo_root(self):
        result, report = self._lint(ROOT, ".")
        self.assertEqual(
            [issue for issue in report["issues"] if issue["severity"] == "error"], [], result.stdout
        )
        self.assertEqual(report["errors"], 0)
        self.assertEqual(result.returncode, 0)

    def test_repo_root_lints_with_zero_errors_from_another_directory(self):
        with tempfile.TemporaryDirectory() as other:
            result, report = self._lint(Path(other), str(ROOT))
        self.assertEqual(report["errors"], 0, result.stdout)
        self.assertEqual(result.returncode, 0)

    def test_orphan_check_reports_no_orphans_among_skeleton_notes(self):
        result = run_python(LINT, str(ROOT), "--json", "--orphans", cwd=ROOT)
        report = json.loads(result.stdout)
        orphans = [
            issue["path"] for issue in report["issues"]
            if issue["severity"] == "warning" and "inbound" in issue["message"]
            and issue["path"].split("/")[0] in {
                "00-Bases", "01-Routing", "02-Memory", "03-Projects", "04-Playbooks", "05-Wiki",
            }
        ]
        self.assertEqual(orphans, [])


class RouteCheckTest(unittest.TestCase):
    def _route_all(self, config: Path, cwd: Path, *extra: str):
        result = run_python(
            ROUTE_CHECK, "--all", "--json", "--config", str(config), "--vault", str(ROOT),
            "--running-providers", "none", *extra, cwd=cwd,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout)

    def test_all_routes_report_is_well_formed_for_the_example_config(self):
        report = self._route_all(EXAMPLE_CONFIG, ROOT)
        self.assertNotIn("errors", report, report.get("errors"))
        routes = {route["task_class"]: route for route in report["routes"]}
        self.assertEqual(set(routes), EXAMPLE_TASK_CLASSES)
        for task, route in routes.items():
            with self.subTest(task=task):
                self.assertIn(route["selection"], {"primary", "fallback", "decision-required", "critical-panel"})
                self.assertIn("candidates", route)
                for candidate in route["candidates"]:
                    reason = candidate.get("reason", "")
                    self.assertNotIn("no matching model card", reason)
                    self.assertNotIn("unknown role", reason)
                    self.assertNotIn("not active", reason)
                if route["selection"] in ("primary", "fallback"):
                    target = route["delegate_target"]
                    self.assertEqual(set(target), {"plan_role", "provider_id", "model", "options"})

    def test_example_config_works_out_of_the_box_without_quota_data(self):
        config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
        for role, provider in config["providers"].items():
            with self.subTest(role=role):
                self.assertEqual(provider["quota_policy"], "unmetered_ready")
                self.assertNotIn("quota_used_pct", provider)
        report = self._route_all(EXAMPLE_CONFIG, ROOT, "--author-family", "other")
        for route in report["routes"]:
            with self.subTest(task=route["task_class"]):
                self.assertIn(route["selection"], {"primary", "critical-panel"}, route)
                self.assertTrue(route["delegate_target"])

    def test_review_routes_need_an_author_family_on_the_unmodified_example_config(self):
        report = self._route_all(EXAMPLE_CONFIG, ROOT)
        routes = {route["task_class"]: route for route in report["routes"]}
        self.assertEqual(routes["bulk-triage"]["selection"], "primary")
        self.assertEqual(routes["critical-review"]["selection"], "decision-required")
        self.assertEqual(routes["standard-review"]["selection"], "decision-required")

    def test_critical_review_gives_a_usable_panel_on_the_unmodified_example_config(self):
        expected = {"claude": {"codex", "gemini"}, "codex": {"claude", "gemini"}, "gemini": {"claude", "codex"}}
        for author, reviewer_roles in expected.items():
            with self.subTest(author=author):
                result = run_python(
                    ROUTE_CHECK, "--task", "critical-review", "--author-family", author,
                    "--running-providers", "none", "--json", "--config", str(EXAMPLE_CONFIG),
                    "--vault", str(ROOT), cwd=ROOT,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["selection"], "critical-panel", report)
                self.assertEqual({r["plan_role"] for r in report["reviewers"]}, reviewer_roles)
                self.assertEqual(len(report["reviewers"]), 2)

    def test_standard_review_gives_a_reviewer_on_the_unmodified_example_config(self):
        result = run_python(
            ROUTE_CHECK, "--task", "standard-review", "--author-family", "claude",
            "--running-providers", "none", "--json", "--config", str(EXAMPLE_CONFIG),
            "--vault", str(ROOT), cwd=ROOT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["selection"], "primary", report)
        self.assertNotEqual(report["delegate_target"]["plan_role"], "claude")

    def test_all_routes_report_works_from_another_directory(self):
        with tempfile.TemporaryDirectory() as other:
            report = self._route_all(EXAMPLE_CONFIG, Path(other))
        self.assertEqual({route["task_class"] for route in report["routes"]}, EXAMPLE_TASK_CLASSES)

    def test_every_route_leg_resolves_with_fresh_quota_data(self):
        with tempfile.TemporaryDirectory() as directory:
            config = fresh_quota_config(Path(directory))
            report = self._route_all(config, ROOT, "--author-family", "other")
        for route in report["routes"]:
            with self.subTest(task=route["task_class"]):
                self.assertIn(route["selection"], {"primary", "critical-panel"}, route)
                self.assertTrue(route["delegate_target"])

    def test_critical_review_builds_a_two_family_panel_for_every_author_family(self):
        with tempfile.TemporaryDirectory() as directory:
            config = fresh_quota_config(Path(directory))
            for author in ("claude", "codex", "gemini"):
                with self.subTest(author=author):
                    result = run_python(
                        ROUTE_CHECK, "--task", "critical-review", "--author-family", author, "--json",
                        "--config", str(config), "--vault", str(ROOT), "--running-providers", "none",
                        cwd=ROOT,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["selection"], "critical-panel", report)
                    roles = [reviewer["plan_role"] for reviewer in report["reviewers"]]
                    self.assertEqual(len(set(roles)), 2)
                    self.assertNotIn(author, roles)
                    for reviewer in report["reviewers"]:
                        self.assertEqual(reviewer["options"].get("effort", reviewer["options"].get(
                            "reasoning_effort", reviewer["options"].get("thinking_level"))), "xhigh")

    def test_standard_review_excludes_the_author_family(self):
        with tempfile.TemporaryDirectory() as directory:
            config = fresh_quota_config(Path(directory))
            result = run_python(
                ROUTE_CHECK, "--task", "standard-review", "--author-family", "gemini", "--json",
                "--config", str(config), "--vault", str(ROOT), "--running-providers", "none", cwd=ROOT,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["selection"], "fallback")
        self.assertNotEqual(report["delegate_target"]["plan_role"], "gemini")

    def test_quota_report_lists_every_example_model_card(self):
        result = run_python(
            ROUTE_CHECK, "--quotas", "--json", "--config", str(EXAMPLE_CONFIG), "--vault", str(ROOT),
            "--running-providers", "none", cwd=ROOT,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        quotas = json.loads(result.stdout)["quotas"]
        self.assertEqual(set(quotas), {"claude", "codex", "gemini"})
        for role, quota in quotas.items():
            with self.subTest(role=role):
                self.assertTrue(quota["models"])
                for model, verdict in quota["models"].items():
                    self.assertNotEqual(verdict["reason"], "no matching model card", model)


def frontmatter(relative: str) -> dict:
    fields, _, errors = parse_frontmatter((ROOT / relative).read_text(encoding="utf-8-sig"), relative)
    assert not errors, errors
    return fields


UNTESTED_MODEL = "example-gemini-preview-model"


class PlanCardsTest(unittest.TestCase):
    def test_plan_cards_match_the_example_config_quota_policy(self):
        providers = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))["providers"]
        cards = sorted((ROOT / "01-Routing" / "Plans").glob("plan-*.md"))
        self.assertEqual({card.stem.removeprefix("plan-") for card in cards}, set(providers))
        for card in cards:
            role = card.stem.removeprefix("plan-")
            with self.subTest(role=role):
                fields = frontmatter(f"01-Routing/Plans/{card.name}")
                self.assertEqual(fields["plan_role"], role)
                self.assertEqual(fields["quota_policy"], providers[role]["quota_policy"])
                self.assertEqual(fields["model_family"], providers[role]["family"])


class ModelGatingTest(unittest.TestCase):
    def test_new_model_template_starts_untested(self):
        # The template holds an Obsidian date placeholder, so it is not parseable frontmatter; read the line.
        text = (ROOT / "99-Templates" / "Template-Model.md").read_text(encoding="utf-8-sig")
        self.assertRegex(text, r'(?m)^status: "untested"$')
        self.assertNotRegex(text, r'(?m)^status: "active"$')

    def test_rules_say_new_cards_start_untested_and_examples_are_active_only_for_the_demo(self):
        invariant = HARD_INVARIANTS.read_text(encoding="utf-8-sig")
        match = re.search(r"\*\*R-MODEL-01\.\*\*.*", invariant)
        self.assertIsNotNone(match)
        self.assertRegex(match.group(0), r"(?i)new (model )?cards? start `?(status: \")?untested")
        playbook = (ROOT / "01-Routing" / "Routing-Playbook.md").read_text(encoding="utf-8-sig")
        self.assertRegex(playbook, r"(?i)cards you add start `untested`")
        self.assertRegex(playbook, r"(?i)example cards.{0,80}\bactive\b.{0,80}demo")

    def test_an_example_untested_card_exists_and_is_labelled(self):
        card = ROOT / "01-Routing" / "Models" / f"{UNTESTED_MODEL}.md"
        self.assertTrue(card.is_file())
        self.assertEqual(frontmatter(f"01-Routing/Models/{card.name}")["status"], "untested")
        self.assertIn("EXAMPLE", card.read_text(encoding="utf-8-sig"))

    def test_shipped_active_cards_are_the_ones_the_routes_use(self):
        used = set()
        for route in (ROOT / "01-Routing" / "Routes").glob("route-*.md"):
            fields = frontmatter(f"01-Routing/Routes/{route.name}")
            used |= {fields[key] for key in ("primary_model", "fallback_model", "escalation_model") if fields.get(key)}
        for card in (ROOT / "01-Routing" / "Models").glob("*.md"):
            fields = frontmatter(f"01-Routing/Models/{card.name}")
            with self.subTest(card=card.name):
                self.assertEqual(fields["status"] == "active", fields["model_id"] in used)

    def test_route_check_never_selects_the_untested_card(self):
        report = run_python(
            ROUTE_CHECK, "--all", "--json", "--config", str(EXAMPLE_CONFIG), "--vault", str(ROOT),
            "--running-providers", "none", "--author-family", "other", cwd=ROOT,
        )
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertNotIn(UNTESTED_MODEL, [
            route["delegate_target"]["model"] for route in json.loads(report.stdout)["routes"]
            if route["delegate_target"]
        ])
        quotas = json.loads(run_python(
            ROUTE_CHECK, "--quotas", "--json", "--config", str(EXAMPLE_CONFIG), "--vault", str(ROOT),
            "--running-providers", "none", cwd=ROOT,
        ).stdout)["quotas"]
        verdict = quotas["gemini"]["models"][UNTESTED_MODEL]
        self.assertEqual(verdict["state"], "ineligible")
        self.assertIn("untested", verdict["reason"])

    def test_a_route_pointing_at_the_untested_card_is_skipped_for_its_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "vault"
            shutil.copytree(ROOT / "01-Routing", vault / "01-Routing")
            route = vault / "01-Routing" / "Routes" / "route-deep-research.md"
            text = route.read_text(encoding="utf-8")
            self.assertIn('primary_model: "example-gemini-model"', text)
            route.write_text(text.replace('primary_model: "example-gemini-model"',
                                          f'primary_model: "{UNTESTED_MODEL}"'), encoding="utf-8", newline="\n")
            result = run_python(
                ROUTE_CHECK, "--task", "deep-research", "--json", "--config", str(EXAMPLE_CONFIG),
                "--vault", str(vault), "--running-providers", "none", cwd=Path(directory),
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        primary = next(c for c in report["candidates"] if c["leg"] == "primary")
        self.assertEqual(primary["state"], "ineligible")
        self.assertIn("untested", primary["reason"])
        self.assertEqual(report["selection"], "fallback")
        self.assertNotEqual(report["delegate_target"]["model"], UNTESTED_MODEL)


class SkeletonDocsTest(unittest.TestCase):
    def read(self, relative: str) -> str:
        return (ROOT / relative).read_text(encoding="utf-8-sig")

    def test_agents_md_copies_the_config_before_the_first_command_and_scopes_child_reads(self):
        text = self.read("AGENTS.md")
        self.assertLess(text.index("cp config/providers.example.json config/providers.json"),
                        text.index("route_check.py --all"))
        self.assertIn("their brief, the repo `AGENTS.md`", text)
        self.assertRegex(text, r"(?i)stands for whatever launches Python 3")

    def test_global_pointer_has_the_python_caveat(self):
        self.assertRegex(self.read("04-Playbooks/global-pointer.md"), r"(?i)stands for whatever launches Python 3")

    def test_quota_cutoff_is_explained_as_needing_quota_numbers(self):
        for relative in ("AGENTS.md", "01-Routing/Routing-Playbook.md"):
            with self.subTest(relative=relative):
                self.assertRegex(self.read(relative), r"(?i)cutoff only (applies|bites|takes effect)")

    def test_guard_hook_is_documented_as_claude_code_only(self):
        invariant = self.read("04-Playbooks/Hard-Invariants.md")
        self.assertRegex(re.search(r"\*\*R-SECRET-01\.\*\*.*", invariant).group(0), r"Claude Code only")

    def test_backlinks_view_is_embedded_in_the_hub_and_its_template(self):
        for relative in ("03-Projects/Example-Project/Example-Project-Hub.md", "99-Templates/Template-Project-Hub.md"):
            with self.subTest(relative=relative):
                self.assertIn("![[00-Bases/Project-Backlinks.base]]", self.read(relative))

    def test_route_template_and_playbook_mention_escalation_effort(self):
        self.assertIn("escalation_effort", self.read("99-Templates/Template-Route.md"))
        self.assertIn("escalation_effort", self.read("01-Routing/Routing-Playbook.md"))


if __name__ == "__main__":
    unittest.main()

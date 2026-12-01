"""Tests for vault_lint: frontmatter checks, wikilinks, byte caps, anchors, CLI behavior."""

from __future__ import annotations

import io
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import vault_lint  # noqa: E402
import vault_schema  # noqa: E402

LINTER = SCRIPTS / "vault_lint.py"
ANCHORS = list(vault_schema.REQUIRED_ANCHORS)
FIRST_ANCHOR = ANCHORS[0]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def run_lint(vault, *args, cwd=None):
    return subprocess.run(
        [sys.executable, str(LINTER), str(vault), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
    )


def anchor_text(omit=(), extra=""):
    blocks = [
        f"<!-- {anchor} -->\n**{anchor}.** Rule text for {anchor}.\n"
        for anchor in ANCHORS
        if anchor not in omit
    ]
    return "# Hard invariants\n\n" + "\n".join(blocks) + extra


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name) / "vault"
        self.vault.mkdir()

    def write_canonical(self, text):
        write(self.vault / "04-Playbooks" / "Hard-Invariants.md", text)


class VaultLintTests(VaultCase):
    def test_clean_vault_exits_zero(self):
        write(self.vault / "note.md", "# Note\n\nSee [[other]].\n")
        write(self.vault / "other.md", "# Other\n\nSee [[note]].\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0 error(s)", result.stdout)

    def test_global_pointer_cap_counts_bytes(self):
        pointer = self.vault / "04-Playbooks" / "global-pointer.md"
        write(pointer, "é" * 1024)
        self.assertEqual(run_lint(self.vault).returncode, 0)
        write(pointer, "é" * 1024 + "\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("file is 2049 bytes; maximum is 2048", result.stdout)

    def test_model_task_scope_must_be_a_list_of_task_classes(self):
        card = self.vault / "01-Routing" / "Models" / "example.md"
        write(card, '---\ntype: model\nallowed_task_classes: ["frontier-deep-dive"]\n---\n')
        self.assertEqual(run_lint(self.vault).returncode, 0)
        write(card, '---\ntype: model\nallowed_task_classes: "frontier-deep-dive"\n---\n')
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("allowed_task_classes must be a list of task classes", result.stdout)

    def test_ignores_wikilinks_in_fenced_and_inline_code(self):
        write(
            self.vault / "note.md",
            "Inline `[[missing-inline]]` stays code.\n\n"
            "```markdown\n[[missing-fenced]]\n```\n"
            "~~~\n![[missing-tilde]]\n~~~\n",
        )
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("missing-", result.stdout + result.stderr)

    def test_broken_wikilink_is_flagged(self):
        write(self.vault / "note.md", "See [[not-here]].\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-here", result.stdout)
        self.assertIn("ERROR", result.stdout)

    def test_ambiguous_bare_basename_is_an_error(self):
        write(self.vault / "note.md", "See [[plan]].\n")
        write(self.vault / "01-Routing" / "plan.md", "# One\n")
        write(self.vault / "02-Memory" / "plan.md", "# Two\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ambiguous", result.stdout.lower())

    def test_raw_target_resolves_without_being_scanned(self):
        write(self.vault / "note.md", "See [[scan]].\n")
        raw = self.vault / "06-Raw" / "scan.pdf"
        raw.parent.mkdir()
        raw.write_bytes(b"pdf")
        write(self.vault / "06-Raw" / "raw-note.md", "[[broken-in-raw]]\n" + "x" * 30000)
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("raw-note", result.stdout)

    def test_templates_folder_is_not_scanned(self):
        write(self.vault / "99-Templates" / "template.md", "[[placeholder-target]]\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dot_folders_are_not_scanned(self):
        write(self.vault / ".obsidian" / "private.md", "[[broken]]\n")
        write(self.vault / ".git" / "x.md", "[[broken]]\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_projects_subfolders_get_no_special_casing(self):
        write(self.vault / "03-Projects" / "Scratch" / "journal.md", "[[broken]]\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("03-Projects/Scratch/journal.md", result.stdout)

    def test_dotted_names_heading_links_and_table_escaped_aliases_resolve(self):
        write(self.vault / "01-Routing" / "Models" / "model-6.2-large.md", "# Large\n")
        write(
            self.vault / "note.md",
            "| Col |\n| --- |\n"
            "| [[01-Routing/Models/model-6.2-large\\|Large]] |\n"
            "| [[model-6.2-large]] |\n"
            "| [[#Section]] |\n",
        )
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_frontmatter_scalar_types_are_checked(self):
        write(
            self.vault / "note.md",
            "---\n"
            "last_verified: yesterday\n"
            "date: 2026-13-40\n"
            "tags: routing\n"
            "rework_needed: yes\n"
            "effort_option: 3\n"
            "verification: maybe\n"
            "---\n",
        )
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        for field in ("last_verified", "date", "tags", "rework_needed", "effort_option", "verification"):
            self.assertIn(field, result.stdout)

    def test_frontmatter_handles_bom_dates_comments_and_list_forms(self):
        inline = (
            "﻿---\n"
            "last_verified: 2026-02-20 # date comment\n"
            "date: 2026-02-21\n"
            "tags: [routing, \"hash # stays\"]\n"
            "rework_needed: false\n"
            "effort_option: high\n"
            "verification: verified\n"
            "---\n# Note\n"
        )
        block = (
            "---\n"
            "tags:\n"
            "  - one\n"
            "  - 'two # stays'\n"
            "---\n# Another note\n"
        )
        write(self.vault / "inline.md", inline)
        write(self.vault / "block.md", block)
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_frontmatter_parse_errors_are_reported_with_line_numbers(self):
        write(self.vault / "note.md", "---\ntitle: ok\ntags: [unfinished\n---\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("frontmatter parse error", result.stdout)
        self.assertIn("note.md:3", result.stdout)

    def test_missing_closing_frontmatter_delimiter_is_reported(self):
        write(self.vault / "note.md", "---\ntitle: ok\n\nBody never closes.\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("frontmatter parse error", result.stdout)

    def test_note_without_frontmatter_is_fine(self):
        write(self.vault / "note.md", "# Plain\n\nNo frontmatter here.\n")
        self.assertEqual(run_lint(self.vault).returncode, 0)

    def test_byte_cap_is_error_but_living_note_size_is_warning(self):
        write(self.vault / "02-Memory" / "hot.md", "x" * 2049)
        write(self.vault / "large.md", "y" * 25601)
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: 02-Memory/hot.md", result.stdout)
        self.assertIn("WARNING: large.md", result.stdout)

    def test_oversize_living_note_warns_without_failing(self):
        write(self.vault / "large.md", "x" * 25601)
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING: large.md", result.stdout)
        self.assertIn("1 warning(s)", result.stdout)

    def test_living_note_at_threshold_does_not_warn(self):
        write(self.vault / "edge.md", "x" * vault_schema.BYTE_CAPS["living_note_warn"])
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0)
        self.assertIn("0 warning(s)", result.stdout)

    def test_attachments_are_exempt_from_size_warning(self):
        write(self.vault / "Projects" / "attachments" / "big.md", "x" * 25601)
        result = run_lint(self.vault)
        self.assertIn("0 warning(s)", result.stdout)

    def test_no_byte_cap_on_unlisted_files_and_agents_cap_applies(self):
        write(self.vault / "AGENTS.md", "x" * (vault_schema.BYTE_CAPS["agents_md"] + 1))
        write(self.vault / "02-Memory" / "learnings.md", "x" * (vault_schema.BYTE_CAPS["learnings_md"] + 1))
        write(self.vault / "04-Playbooks" / "Child-Rules.md", "x" * (vault_schema.BYTE_CAPS["child_rules_md"] + 1))
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("ERROR:"), 3, result.stdout)

    def test_json_output_is_valid_and_reports_errors(self):
        write(self.vault / "note.md", "[[broken]]\n")
        result = run_lint(self.vault, "--json")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertTrue(any(item["severity"] == "error" for item in payload["issues"]))
        self.assertEqual(payload["errors"], 1)
        self.assertEqual(payload["warnings"], 0)
        self.assertEqual(payload["issues"][0]["path"], "note.md")

    def test_json_output_for_clean_vault(self):
        write(self.vault / "note.md", "# Fine\n")
        result = run_lint(self.vault, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"issues": [], "errors": 0, "warnings": 0})

    def test_file_selection_limits_the_scan(self):
        write(self.vault / "good.md", "# Good\n")
        write(self.vault / "bad.md", "[[nowhere]]\n")
        self.assertEqual(run_lint(self.vault, "--file", "good.md").returncode, 0)
        result = run_lint(self.vault, "--file", "bad.md")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nowhere", result.stdout)

    def test_file_selection_rejects_a_missing_file_in_one_line(self):
        result = run_lint(self.vault, "--file", "absent.md")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)

    def test_missing_vault_is_a_one_line_error(self):
        result = run_lint(Path(self.temp.name) / "no-such-vault")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)
        self.assertIn("no-such-vault", result.stderr)

    def test_orphans_option_warns_and_exempts_entry_notes(self):
        write(self.vault / "AGENTS.md", "# Entry\n\n[[linked]]\n")
        write(self.vault / "linked.md", "# Linked\n")
        write(self.vault / "lonely.md", "# Lonely\n")
        result = run_lint(self.vault, "--orphans")
        self.assertEqual(result.returncode, 0)
        self.assertIn("WARNING: lonely.md: working note has no inbound wikilinks", result.stdout)
        self.assertNotIn("AGENTS.md", result.stdout)
        self.assertNotIn("WARNING: linked.md", result.stdout)

    def test_file_url_check_decodes_escaped_spaces(self):
        write(self.vault / "a file.txt", "here\n")
        uri = (self.vault / "a file.txt").as_uri()
        write(self.vault / "note.md", f"[present]({uri})\n[missing](file:///missing%20file.pdf)\n")
        result = run_lint(self.vault, "--check-file-links")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing file.pdf", result.stdout)
        self.assertNotIn("a%20file.txt", result.stdout)

    def test_all_flag_is_accepted(self):
        write(self.vault / "note.md", "# Note\n")
        self.assertEqual(run_lint(self.vault, "--all").returncode, 0)


class AnchorTests(VaultCase):
    def test_anchor_list_comes_from_the_schema(self):
        self.assertIs(vault_lint.REQUIRED_ANCHORS, vault_schema.REQUIRED_ANCHORS)
        self.assertIs(vault_lint.BYTE_CAPS, vault_schema.BYTE_CAPS)

    def test_clean_canonical_file_passes(self):
        self.write_canonical(anchor_text())
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_required_anchor_is_flagged(self):
        write(self.vault / "note.md", "# Note\n")
        self.write_canonical("# Hard invariants\n")
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 1)
        for anchor in ANCHORS:
            self.assertIn(f"required anchor is missing: {anchor}", result.stdout)

    def test_one_missing_anchor_names_only_that_anchor(self):
        self.write_canonical(anchor_text(omit=(FIRST_ANCHOR,)))
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("ERROR:"), 1, result.stdout)
        self.assertIn(FIRST_ANCHOR, result.stdout)

    def test_missing_canonical_anchor_file_is_an_error(self):
        write(self.vault / "note.md", "# Note\n")
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Hard-Invariants.md", result.stdout)

    def test_anchor_check_runs_even_with_file_selection(self):
        write(self.vault / "selected.md", "# Selected\n")
        self.write_canonical(anchor_text())
        result = run_lint(self.vault, "--file", "selected.md", "--check-anchors")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_anchors_are_not_checked_unless_requested(self):
        write(self.vault / "note.md", "# Note\n")
        self.assertEqual(run_lint(self.vault).returncode, 0)

    def test_anchors_copied_outside_the_canonical_file_do_not_count(self):
        write(self.vault / "anchors.md", anchor_text())
        self.write_canonical(anchor_text(omit=(FIRST_ANCHOR,)))
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 1)
        self.assertIn(FIRST_ANCHOR, result.stdout)
        self.write_canonical("# Empty\n")
        self.assertEqual(run_lint(self.vault, "--check-anchors").returncode, 1)

    def test_duplicate_anchor_marker_is_an_error(self):
        self.write_canonical(anchor_text(extra=f"\n<!-- {FIRST_ANCHOR} -->\n**{FIRST_ANCHOR}.** Copy.\n"))
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 1)
        self.assertIn(FIRST_ANCHOR, result.stdout)
        self.assertIn("2 times", result.stdout)

    def test_empty_or_misplaced_anchor_rule_is_an_error(self):
        other = ANCHORS[1]
        broken = {
            "marker only": f"<!-- {FIRST_ANCHOR} -->\n",
            "empty rule": f"<!-- {FIRST_ANCHOR} -->\n**{FIRST_ANCHOR}.**\n",
            "wrong rule": f"<!-- {FIRST_ANCHOR} -->\n**{other}.** Something else.\n",
            "rule too far": f"<!-- {FIRST_ANCHOR} -->\nA\nB\nC\n**{FIRST_ANCHOR}.** Too far away.\n",
        }
        for label, replacement in broken.items():
            with self.subTest(label=label):
                self.write_canonical(anchor_text(omit=(FIRST_ANCHOR,)) + "\n" + replacement)
                result = run_lint(self.vault, "--check-anchors")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(FIRST_ANCHOR, result.stdout)
        self.write_canonical(
            anchor_text(omit=(FIRST_ANCHOR,))
            + f"\n<!-- {FIRST_ANCHOR} -->\n\nIntro line.\n\n**{FIRST_ANCHOR}.** Rule within three lines.\n"
        )
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_anchor_list_follows_vault_schema_value(self):
        self.write_canonical("# Hard invariants\n\n<!-- X-ONE-01 -->\n**X-ONE-01.** Custom rule.\n")
        with patch.object(vault_lint, "REQUIRED_ANCHORS", ["X-ONE-01"]):
            issues = vault_lint.lint_vault(self.vault, check_anchors=True)
        self.assertEqual(issues, [])
        with patch.object(vault_lint, "REQUIRED_ANCHORS", ["X-TWO-01"]):
            issues = vault_lint.lint_vault(self.vault, check_anchors=True)
        self.assertEqual([i.message for i in issues], ["required anchor is missing: X-TWO-01"])

    def test_canonical_file_with_crlf_and_bom_passes(self):
        text = anchor_text().replace("\n", "\r\n")
        write(self.vault / "04-Playbooks" / "Hard-Invariants.md", "﻿" + text)
        result = run_lint(self.vault, "--check-anchors")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class LineEndingTests(VaultCase):
    """Review Focus 3: CRLF and UTF-8 BOM checkouts lint identically to LF."""

    FIXTURES = {
        "clean.md": (
            "---\nlast_verified: 2026-02-20 # comment\ntags: [a, \"b # c\"]\nrework_needed: false\n---\n"
            "# Clean\n\nSee [[other]].\n\n```\n[[ignored]]\n```\n"
        ),
        "other.md": "---\ntags:\n  - one\n  - 'two'\n---\n# Other\n\n[[clean]]\n",
        "broken.md": "---\ndate: not-a-date\ntags: routing\n---\n# Broken\n\n[[nowhere]]\n",
        "parse.md": "---\ntitle: ok\ntags: [unfinished\n---\nBody\n",
    }

    def lint_variant(self, name, transform):
        vault = Path(self.temp.name) / name
        for filename, text in self.FIXTURES.items():
            write(vault / filename, transform(text))
        issues = vault_lint.lint_vault(vault)
        return sorted((i.severity, i.path, i.message, i.line) for i in issues)

    def test_crlf_and_bom_frontmatter_lints_same_as_lf(self):
        lf = self.lint_variant("lf", lambda text: text)
        crlf = self.lint_variant("crlf", lambda text: text.replace("\n", "\r\n"))
        bom_lf = self.lint_variant("bomlf", lambda text: "﻿" + text)
        bom_crlf = self.lint_variant("bomcrlf", lambda text: "﻿" + text.replace("\n", "\r\n"))
        self.assertTrue(any(item[1] == "broken.md" for item in lf), lf)
        self.assertTrue(any("parse error" in item[2] for item in lf), lf)
        self.assertEqual(crlf, lf)
        self.assertEqual(bom_lf, lf)
        self.assertEqual(bom_crlf, lf)

    def test_crlf_clean_note_with_bom_exits_zero_from_the_cli(self):
        write(self.vault / "note.md", "﻿---\r\ndate: 2026-02-21\r\ntags: [a]\r\n---\r\n# Note\r\n\r\n[[note]]\r\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_byte_cap_ignores_bom_and_crlf_overhead(self):
        pointer = self.vault / "04-Playbooks" / "global-pointer.md"
        lines = ["x" * 99] * 20  # 20 lines, 99 bytes each + LF = 2000 bytes
        write(pointer, "﻿" + "\r\n".join(lines) + "\r\n")
        self.assertEqual(run_lint(self.vault).returncode, 0)
        write(pointer, "\r\n".join(lines + ["y" * 48]) + "\r\n")
        result = run_lint(self.vault)
        self.assertEqual(result.returncode, 1)
        self.assertIn("2049 bytes", result.stdout)

    def test_frontmatter_line_numbers_match_between_crlf_and_lf(self):
        text = "---\ntitle: ok\nbad line\n---\n"
        write(self.vault / "lf.md", text)
        write(self.vault / "crlf.md", text.replace("\n", "\r\n"))
        issues = {i.path: i.line for i in vault_lint.lint_vault(self.vault)}
        self.assertEqual(issues["lf.md"], 3)
        self.assertEqual(issues["crlf.md"], 3)

    def test_crlf_anchor_file_and_fences(self):
        write(self.vault / "note.md", "```\r\n[[inside]]\r\n```\r\n[[outside]]\r\n")
        result = run_lint(self.vault)
        self.assertIn("outside", result.stdout)
        self.assertNotIn("inside", result.stdout)


class PathHandlingTests(unittest.TestCase):
    def test_runs_from_any_cwd_in_a_path_with_spaces_and_non_ascii(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory) / "my vault über ✓"
            write(vault / "note.md", "See [[nowhere]].\n")
            write(vault / "05 Notes" / "café plan.md", "# Plan\n")
            write(vault / "ok.md", "See [[café plan]].\n")
            elsewhere = Path(directory) / "cwd"
            elsewhere.mkdir()
            result = run_lint(vault, "--json", cwd=elsewhere)
            self.assertEqual(result.returncode, 1, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual([i["path"] for i in payload["issues"]], ["note.md"])

    def test_relative_vault_path(self):
        with tempfile.TemporaryDirectory() as directory:
            write(Path(directory) / "v" / "note.md", "# Note\n")
            result = subprocess.run(
                [sys.executable, str(LINTER), "v"], cwd=directory, capture_output=True, text=True, encoding="utf-8"
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_non_utf8_note_is_reported_not_crashed(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "bad.md").write_bytes(b"caf\xe9 \xff\xfe\n")
            result = run_lint(vault)
            self.assertEqual(result.returncode, 1)
            self.assertIn("cannot read UTF-8 Markdown", result.stdout)
            self.assertNotIn("Traceback", result.stderr)

    def test_main_returns_codes_in_process(self):
        with tempfile.TemporaryDirectory() as directory:
            write(Path(directory) / "note.md", "# Note\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(vault_lint.main([directory]), 0)
                write(Path(directory) / "bad.md", "[[x]]\n")
                self.assertEqual(vault_lint.main([directory]), 1)


if __name__ == "__main__":
    unittest.main()

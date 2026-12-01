"""Tests for hook_post_write: the Claude Code PostToolUse hook that lints one changed note."""

from __future__ import annotations

import io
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

import hook_post_write  # noqa: E402

HOOK = SCRIPTS / "hook_post_write.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def make_dir_link(testcase, link: Path, target: Path) -> None:
    """Create a directory junction (Windows) or symlink, skipping when the OS refuses."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if done.returncode == 0:
            return
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        testcase.skipTest("cannot create directory links here")


def make_file_link(testcase, link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        testcase.skipTest("cannot create file symlinks here")


def run_hook(vault, payload, *, raw=None, cwd=None, extra_env=None):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("AI_STACK_VAULT", None)
    if vault is not None:
        env["AI_STACK_VAULT"] = str(vault)
    env.update(extra_env or {})
    data = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return subprocess.run(
        [sys.executable, str(HOOK)], input=data, capture_output=True, env=env, cwd=cwd
    )


def event(path, tool="Write"):
    return {"tool_name": tool, "tool_input": {"file_path": str(path)}}


class HookCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.vault = self.base / "vault"
        self.vault.mkdir()

    def stderr_of(self, result):
        return result.stderr.decode("utf-8", errors="replace")


class LintingTests(HookCase):
    def test_handles_unicode_and_exits_two_only_for_lint_errors(self):
        note = self.vault / "note.md"
        write(note, "Safe Unicode — · ✅\n")
        clean = run_hook(self.vault, event(note))
        self.assertEqual((clean.returncode, clean.stderr), (0, b""))

        write(note, "See [[missing — · ✅]].\n")
        failed = run_hook(self.vault, event(note))
        self.assertEqual(failed.returncode, 2)
        self.assertIn("missing — · ✅", self.stderr_of(failed))
        self.assertIn("vault lint error: note.md", self.stderr_of(failed))

    def test_frontmatter_error_reports_the_line(self):
        note = self.vault / "note.md"
        write(note, "---\ntitle: ok\ntags: [unfinished\n---\n")
        result = run_hook(self.vault, event(note))
        self.assertEqual(result.returncode, 2)
        self.assertIn("note.md:3", self.stderr_of(result))

    def test_only_the_changed_note_is_linted(self):
        write(self.vault / "other.md", "[[broken]]\n")
        note = self.vault / "note.md"
        write(note, "# Fine\n")
        result = run_hook(self.vault, event(note))
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_warnings_do_not_block(self):
        note = self.vault / "large.md"
        write(note, "x" * 25601)
        result = run_hook(self.vault, event(note))
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_crlf_and_bom_note_lints_like_lf(self):
        note = self.vault / "note.md"
        write(note, "﻿---\r\ndate: 2026-02-21\r\ntags: [a]\r\n---\r\n# Note\r\n[[note]]\r\n")
        self.assertEqual(run_hook(self.vault, event(note)).returncode, 0)
        write(note, "﻿---\r\ndate: bogus\r\n---\r\n# Note\r\n")
        result = run_hook(self.vault, event(note))
        self.assertEqual(result.returncode, 2)
        self.assertIn("note.md:", self.stderr_of(result))

    def test_edit_and_multiedit_and_missing_tool_name_are_linted(self):
        note = self.vault / "note.md"
        write(note, "[[nowhere]]\n")
        for payload in (
            event(note, "Edit"),
            event(note, "MultiEdit"),
            {"tool_input": {"path": str(note)}},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(run_hook(self.vault, payload).returncode, 2)

    def test_other_tools_are_ignored(self):
        note = self.vault / "note.md"
        write(note, "[[nowhere]]\n")
        for tool in ("Read", "Bash", "Grep"):
            with self.subTest(tool=tool):
                self.assertEqual(run_hook(self.vault, event(note, tool)).returncode, 0)

    def test_vault_defaults_to_the_repo_root_of_the_script(self):
        self.assertEqual(
            hook_post_write._vault_root({}), Path(hook_post_write.__file__).resolve().parents[2]
        )
        self.assertEqual(hook_post_write._vault_root({"AI_STACK_VAULT": str(self.vault)}), self.vault)

    def test_path_with_spaces_and_non_ascii_from_any_cwd(self):
        vault = self.base / "my vault über ✓"
        note = vault / "sub dir" / "café note.md"
        write(note, "[[nowhere]]\n")
        elsewhere = self.base / "cwd"
        elsewhere.mkdir()
        result = run_hook(vault, event(note), cwd=elsewhere)
        self.assertEqual(result.returncode, 2)
        self.assertIn("café note.md", self.stderr_of(result))

    @unittest.skipUnless(os.name == "nt", "backslash paths are a Windows form")
    def test_windows_backslash_and_mixed_separator_paths(self):
        note = self.vault / "sub" / "note.md"
        write(note, "[[nowhere]]\n")
        backslashed = str(note).replace("/", "\\")
        mixed = str(self.vault) + "/sub\\note.md"
        for path in (backslashed, mixed):
            with self.subTest(path=path):
                result = run_hook(self.vault, {"tool_name": "Write", "tool_input": {"file_path": path}})
                self.assertEqual(result.returncode, 2, self.stderr_of(result))


class SkipTests(HookCase):
    def test_ignores_paths_outside_excluded_or_non_markdown(self):
        for path in (
            self.base / "outside.md",
            self.vault / "06-Raw" / "raw.md",
            self.vault / "99-Templates" / "template.md",
            self.vault / ".obsidian" / "private.md",
            self.vault / "image.png",
            self.vault / "notes.txt",
        ):
            with self.subTest(path=path.name):
                write(path, "[[broken]]\n") if path.suffix in (".md", ".txt") else None
                result = run_hook(self.vault, {"tool_input": {"path": str(path)}})
                self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_projects_subfolders_get_no_special_casing(self):
        note = self.vault / "03-Projects" / "Scratch" / "journal.md"
        write(note, "[[broken]]\n")
        self.assertFalse(hook_post_write._skip_path(note, self.vault))
        self.assertEqual(run_hook(self.vault, event(note)).returncode, 2)

    def test_skips_directory_links_and_resolved_excluded_targets(self):
        write(self.vault / "note.md", "Fine.\n")
        write(self.vault / "06-Raw" / "raw.md", "See [[missing]].\n")
        outside = self.base / "outside"
        write(outside / "escape.md", "See [[missing]].\n")
        self.assertFalse(hook_post_write._skip_path(self.vault / "note.md", self.vault))
        self.assertTrue(hook_post_write._skip_path(self.vault / "06-Raw" / "raw.md", self.vault))
        make_dir_link(self, self.vault / "escape", outside)
        self.assertTrue(hook_post_write._skip_path(self.vault / "escape" / "escape.md", self.vault))
        make_dir_link(self, self.vault / "alias", self.vault / "06-Raw")
        self.assertTrue(hook_post_write._skip_path(self.vault / "alias" / "raw.md", self.vault))
        for path in (self.vault / "escape" / "escape.md", self.vault / "alias" / "raw.md"):
            result = run_hook(self.vault, {"tool_input": {"file_path": str(path)}})
            self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_symlink_target_is_ignored_by_the_hook(self):
        target = self.vault / "note.md"
        write(target, "[[broken]]\n")
        link = self.vault / "linked.md"
        make_file_link(self, link, target)
        self.assertTrue(hook_post_write._skip_path(link, self.vault))
        result = run_hook(self.vault, event(link))
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_symlink_detection_without_needing_os_symlink_support(self):
        note = self.vault / "linked.md"
        write(note, "[[broken]]\n")
        self.assertFalse(hook_post_write._skip_path(note, self.vault))
        with patch.object(Path, "is_symlink", lambda self: self.name == "linked.md"):
            self.assertTrue(hook_post_write._skip_path(note, self.vault))
            self.assertIsNone(hook_post_write._resolved_target(note, self.vault))

    def test_junction_style_reparse_point_is_skipped_via_is_redirect(self):
        note = self.vault / "linked.md"
        write(note, "[[broken]]\n")
        with patch.object(hook_post_write, "is_redirect", lambda path: path.name == "linked.md"):
            self.assertTrue(hook_post_write._skip_path(note, self.vault))

    def test_case_variant_of_excluded_root_is_skipped(self):
        write(self.vault / "06-Raw" / "RAW.md", "[[missing]]\n")
        self.assertTrue(hook_post_write._skip_path(self.vault / "06-raw" / "RAW.md", self.vault))


class FailOpenTests(HookCase):
    def test_malformed_or_unexpected_stdin_fails_open(self):
        cases = {
            "empty": b"",
            "not json": b"{not json",
            "invalid utf-8": b"\xff\xfe\x00bad",
            "array": b"[1, 2]",
            "string": b'"text"',
            "tool_input not dict": json.dumps({"tool_name": "Write", "tool_input": "x"}).encode(),
            "no path": json.dumps({"tool_name": "Write", "tool_input": {}}).encode(),
            "path not string": json.dumps({"tool_name": "Write", "tool_input": {"file_path": 5}}).encode(),
            "empty path": json.dumps({"tool_name": "Write", "tool_input": {"file_path": ""}}).encode(),
            "null path bytes": json.dumps({"tool_name": "Write", "tool_input": {"file_path": "a\x00b.md"}}).encode(),
        }
        for label, raw in cases.items():
            with self.subTest(label=label):
                result = run_hook(self.vault, None, raw=raw)
                self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_lint_crash_fails_open(self):
        note = self.vault / "note.md"
        write(note, "[[broken]]\n")
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(event(note)).encode("utf-8")), encoding="utf-8")
        with patch("vault_lint.lint_vault", side_effect=RuntimeError("boom")), patch.dict(
            os.environ, {"AI_STACK_VAULT": str(self.vault)}
        ), patch("sys.stdin", stdin):
            self.assertEqual(hook_post_write.main(), 0)

    def test_missing_vault_folder_fails_open(self):
        result = run_hook(self.base / "no-such-vault", event(self.base / "no-such-vault" / "n.md"))
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_stdin_with_utf8_bom_is_accepted(self):
        note = self.vault / "note.md"
        write(note, "[[nowhere]]\n")
        raw = b"\xef\xbb\xbf" + json.dumps(event(note)).encode("utf-8")
        self.assertEqual(run_hook(self.vault, None, raw=raw).returncode, 2)


if __name__ == "__main__":
    unittest.main()

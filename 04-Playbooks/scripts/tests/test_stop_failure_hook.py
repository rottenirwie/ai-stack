"""Tests for hook_stop_failure: the Claude Code StopFailure hook that records a rate-limit breadcrumb.

The hook reads the event JSON on stdin and always exits 0. When the error text looks like a
provider rate or usage limit it appends one JSON line (UTC time, provider, plan role, event) to
a repo-local, gitignored state directory. It never persists the error text, working directory,
session id or any other field of the event.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parents[1]
STOP_FAILURE = SCRIPTS / "hook_stop_failure.py"

STATE_ENV = "AI_STACK_STATE_DIR"
LOG_NAME = "rate-limit-breadcrumbs.jsonl"
RECORD_KEYS = {"utc", "timestamp", "provider", "plan_role", "event"}


def run_hook(payload, state_dir=None, script=STOP_FAILURE, cwd=None, extra_env=None):
    """Run the hook as Claude Code does. ``state_dir=None`` leaves the default location in force."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop(STATE_ENV, None)
    if state_dir is not None:
        env[STATE_ENV] = str(state_dir)
    env.update(extra_env or {})
    if isinstance(payload, bytes):
        raw = payload
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return subprocess.run([sys.executable, str(script)], input=raw, capture_output=True, env=env, cwd=cwd)


def read_records(log: Path):
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


class StopFailureHookTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / "state"
        self.log = self.state / LOG_NAME

    def test_appends_unicode_jsonl_and_persists_routing_fields_only(self):
        details = "detail \u2014 \u00b7 \u2705 " + ("x" * 240)
        done = run_hook({
            "session_id": "session \u2014 \u2705",
            "cwd": "C:/work \u00b7 one",
            "error": "rate_limit",
            "error_details": details,
        }, self.state)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stderr, b"")
        text = self.log.read_text(encoding="utf-8")
        record = json.loads(text.splitlines()[0])
        self.assertEqual(record["event"], "rate_limit")
        self.assertEqual((record["provider"], record["plan_role"]), ("claude-code", "claude"))
        self.assertEqual(record["utc"], record["timestamp"])
        self.assertRegex(record["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        # Privacy contract: only minimal routing fields are persisted.
        self.assertEqual(set(record), RECORD_KEYS)
        for leaked in ("session", "C:/work", "detail", "xxxx", "one"):
            self.assertNotIn(leaked, text)

    def test_ignores_unrecognized_or_missing_errors(self):
        for payload in (
            {}, {"error": None}, {"error": 429}, {"error": ["rate_limit"]},
            {"error": "authentication_failed", "error_details": "bad key"},
            {"error_details": "rate limit"}, "not json", "[]",
        ):
            with self.subTest(payload=payload):
                self.assertEqual(run_hook(payload, self.state).returncode, 0)
                self.assertFalse(self.log.exists())
                self.assertFalse(self.state.exists())  # nothing is created when nothing is recorded

    def test_records_rate_limit_variants_with_safe_identifiers_only(self):
        for error in ("rate_limit", "Rate Limit exceeded", "HTTP 429", "HTTP/1.1 429 Too Many", "Too Many Requests",
                      "API quota exhausted"):
            done = run_hook({
                "error": error, "provider": "codex", "plan_role": "C:/Users/someone",
                "cwd": "C:/private", "session_id": "secret", "error_details": "raw text",
            }, self.state)
            self.assertEqual(done.returncode, 0)
        records = read_records(self.log)
        self.assertEqual(len(records), 6)
        for record in records:
            self.assertEqual(record["event"], "rate_limit")
            self.assertEqual((record["provider"], record["plan_role"]), ("codex", "claude"))
            self.assertEqual(set(record), RECORD_KEYS)

    def test_identifier_filtering_never_persists_personal_looking_values(self):
        hostile = (
            "someone@example.com", "C:/Users/someone", "C:\\Users\\someone\\proj", "/home/me/proj",
            "has space", "line\nbreak", "tab\there", "-leading-dash", "_leading", "x" * 65,
            "\u00e9\u00f1 unicode", "", " ", 7, None, ["codex"], {"a": 1}, "https://example.invalid/x",
            "name;rm -rf", "a.b", "a/b", "a\\b", "a:b",
            # filename-safe but not a known tool id: a key-shaped string or a person's name must not persist
            "sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789", "alicesmith", "a", "A1", "codex_2", "x" * 64,
            "CODEX", "Claude-Code", "someCamelCaseAgent",
        )
        for value in hostile:
            with self.subTest(value=value):
                done = run_hook({"error": "rate limit", "provider": value, "plan_role": value}, self.state)
                self.assertEqual(done.returncode, 0)
        records = read_records(self.log)
        self.assertEqual(len(records), len(hostile))
        for record in records:
            self.assertEqual((record["provider"], record["plan_role"]), ("claude-code", "claude"))
        text = self.log.read_text(encoding="utf-8")
        for needle in ("someone", "example", "/home", "rm -rf", "unicode", "\\\\"):
            self.assertNotIn(needle, text)
        for needle in ("sk-ant", "alicesmith", "codex_2"):
            self.assertNotIn(needle, text)
        # Only well-known tool identifiers pass through; anything else falls back to the defaults.
        providers = ("claude-code", "claude", "codex", "gemini", "copilot")
        roles = ("claude", "codex", "gemini", "copilot")
        for provider in providers:
            for role in roles:
                with self.subTest(provider=provider, role=role):
                    run_hook({"error": "rate limit", "provider": provider, "plan_role": role}, self.state)
        accepted = [(r["provider"], r["plan_role"]) for r in read_records(self.log)[len(hostile):]]
        self.assertEqual(accepted, [(p, r) for p in providers for r in roles])
        run_hook({"error": "rate limit", "provider": "codex", "plan_role": "claude-code"}, self.state)
        self.assertEqual(read_records(self.log)[-1]["plan_role"], "claude")

    def test_distinguishes_local_errors_from_provider_limits(self):
        for error in ("disk quota exceeded", "storage quota exceeded", "inode quota exhausted",
                      "filesystem quota exceeded", "quota exceeded", "HTTP 4290", "HTTP 429_file",
                      "file-429.txt"):
            with self.subTest(error=error):
                self.assertEqual(run_hook({"error": error}, self.state).returncode, 0)
                self.assertFalse(self.log.exists())
        for error in ("usage limit", "usage quota exceeded", "token_quota", "request-quota",
                      "quota API", "message quota", "rate quota"):
            with self.subTest(error=error):
                self.assertEqual(run_hook({"error": error}, self.state).returncode, 0)
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 7)

    # --- fail open -----------------------------------------------------------------------------

    def test_malformed_stdin_exits_zero_silently_and_records_nothing(self):
        for raw in (b"", b"  \n", b"{", b"not json", b"null", b"[]", b"123", b"\"rate_limit\"",
                    b"\xff\xfe\x00", b"\x80", b"[" * 100_000, b'{"error": "rate_limit"'):
            with self.subTest(raw=raw[:30]):
                done = run_hook(raw, self.state)
                self.assertEqual(done.returncode, 0)
                self.assertEqual(done.stdout, b"")
                self.assertEqual(done.stderr, b"")
                self.assertFalse(self.log.exists())

    def test_utf8_byte_order_mark_is_tolerated(self):
        raw = b"\xef\xbb\xbf" + json.dumps({"error": "rate_limit"}).encode("utf-8")
        self.assertEqual(run_hook(raw, self.state).returncode, 0)
        self.assertEqual(len(read_records(self.log)), 1)

    def test_unwritable_state_location_still_exits_zero_without_a_traceback(self):
        blocker = Path(self._tmp.name) / "a-file-not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        for state in (blocker, blocker / "nested"):
            with self.subTest(state=state):
                done = run_hook({"error": "rate_limit"}, state)
                self.assertEqual(done.returncode, 0)
                self.assertNotIn(b"Traceback", done.stderr)

    # --- repo-local default location (review focus 2) --------------------------------------------

    def test_default_location_is_repo_local_and_works_from_a_spaced_non_ascii_path_and_other_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "my repo \u00e9\u00f1 \u30c6\u30b9\u30c8"
            scripts = repo / "04-Playbooks" / "scripts"
            scripts.mkdir(parents=True)
            copied = scripts / "hook_stop_failure.py"
            shutil.copyfile(STOP_FAILURE, copied)  # standalone: no sibling imports needed
            elsewhere = Path(directory) / "other cwd"
            elsewhere.mkdir()
            fake_home = Path(directory) / "fake home"
            fake_home.mkdir()
            env = {"LOCALAPPDATA": str(fake_home), "HOME": str(fake_home), "USERPROFILE": str(fake_home),
                   "XDG_STATE_HOME": str(fake_home)}
            done = run_hook({"error": "HTTP 429"}, None, script=copied, cwd=elsewhere, extra_env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            log = repo / ".ai-stack-state" / LOG_NAME
            self.assertEqual(len(read_records(log)), 1)
            # Nothing is written outside the repo: not in the working directory, not in a home or app-data dir.
            self.assertEqual(list(elsewhere.iterdir()), [])
            self.assertEqual(list(fake_home.iterdir()), [])

    def test_state_directory_is_gitignored(self):
        lines = {line.strip() for line in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()}
        self.assertIn(".ai-stack-state/", lines)

    def test_source_is_generic_and_standalone(self):
        source = STOP_FAILURE.read_text(encoding="utf-8")
        for needle in ("LOCALAPPDATA", "someCamelCaseAgent"):
            self.assertNotIn(needle.casefold(), source.casefold(), needle)
        for sibling in ("vault_schema", "vault_lint", "log_run", "route_check"):
            self.assertNotIn(f"import {sibling}", source)
            self.assertNotIn(f"from {sibling}", source)


if __name__ == "__main__":
    unittest.main()

"""Tests for log_run: run-note writing, naming, atomic publishing, and path handling."""

from __future__ import annotations

import concurrent.futures
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import log_run  # noqa: E402
import vault_schema  # noqa: E402

CONFIG = {
    "machine_id": "test-box",
    "providers": {
        "codex": {"family": "codex", "instance_id": "codex-main"},
        "claude": {"family": "claude"},
    },
}


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def base_args(vault: Path | None = None) -> list[str]:
    args = ["--date", "2026-11-27", "--slug", "example",
            "--task-class", "implementation", "--plan-role", "codex", "--provider", "codex-main",
            "--requested-model", "requested-model", "--executed-model", "executed-model",
            "--effort", "high", "--outcome", "pass", "--rework", "false", "--speed", "fast",
            "--quota", "low", "--tokens", "0", "--worked", "Café mieux",
            "--notes", "確認\r\nsecond line"]
    if vault is not None:
        args += ["--vault", str(vault)]
    return args


class LogRunCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "providers.json"
        write_text(self.config, json.dumps(CONFIG))
        environ = patch.dict(os.environ, {vault_schema.CONFIG_ENV_VAR: str(self.config)})
        environ.start()
        self.addCleanup(environ.stop)
        self.vault = self.root / "vault"
        self.runs = self.vault / "01-Routing" / "Runs"
        self.destination = self.runs / "2026-11-27-test-box-example.md"

    def invoke(self, *options, args=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = log_run.main([*(base_args(self.vault) if args is None else args), *options])
            except SystemExit as error:
                code = error.code
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def read_note(self, path: Path | None = None):
        text = (path or self.destination).read_text(encoding="utf-8")
        return vault_schema.parse_frontmatter(text)


class WriteTests(LogRunCase):
    def test_writes_run_note_with_frontmatter(self):
        self.assertEqual(self.invoke("--leg", "fallback"), 0)
        # Compare file identity, not text: a temp dir may be spelled differently when printed
        # (Windows 8.3 short names such as RUNNER~1, or the macOS /var -> /private/var symlink).
        printed = self.out.strip()
        self.assertEqual(Path(printed).name, self.destination.name)
        self.assertTrue(os.path.samefile(printed, self.destination))
        raw = self.destination.read_bytes()
        self.assertNotIn(b"\r", raw)
        frontmatter, body, errors = vault_schema.parse_frontmatter(raw.decode("utf-8"))
        self.assertEqual(errors, [])
        expected = {
            "type": "run_log", "date": "2026-11-27", "machine": "test-box",
            "task_class": "implementation", "route_leg": "fallback", "plan_role": "codex",
            "provider_id": "codex-main", "requested_model": "requested-model",
            "executed_model": "executed-model", "effort": "high", "outcome": "pass",
            "rework_needed": False, "speed_rating": "fast", "quota_impact": "low",
            "tokens_est": 0, "verification": "unverified", "tags": ["routing/run"],
        }
        for key, value in expected.items():
            self.assertEqual(frontmatter[key], value, key)
        self.assertEqual(frontmatter["route"], "[[01-Routing/Routing-Playbook]]")
        vault_schema.parse_utc_timestamp(frontmatter["recorded_at"])
        self.assertIn("Café mieux", body)
        self.assertIn("確認\nsecond line", body)
        self.assertEqual(list(self.runs.glob("*.part")), [])

    def test_line_separator_characters_stay_escaped_in_frontmatter(self):
        args = base_args(self.vault)
        args[args.index("--effort") + 1] = "hix y z"
        self.assertEqual(self.invoke(args=args), 0)
        text = self.destination.read_text(encoding="utf-8")
        for char in ("", " ", " "):
            self.assertNotIn(char, text)
        self.assertEqual(self.read_note()[0]["effort"], "hix y z")

    def test_executed_model_defaults_unknown(self):
        args = base_args(self.vault)
        index = args.index("--executed-model")
        del args[index:index + 2]
        self.assertEqual(self.invoke(args=args), 0)
        self.assertEqual(self.read_note()[0]["executed_model"], "unknown")

    def test_provider_must_be_the_physical_instance_id(self):
        args = base_args(self.vault)
        args[args.index("--provider") + 1] = "codex"  # the role name, not the instance id
        self.assertNotEqual(self.invoke(args=args), 0)
        self.assertIn("'codex-main'", self.err)
        # A role whose instance_id defaults to the role name accepts it, case-insensitively.
        args = base_args(self.vault)
        args[args.index("--plan-role") + 1] = "Claude"
        args[args.index("--provider") + 1] = "CLAUDE"
        self.assertEqual(self.invoke(args=args), 0)
        note = self.read_note()[0]
        self.assertEqual((note["plan_role"], note["provider_id"]), ("claude", "claude"))

    def test_machine_id_comes_from_config_and_can_be_overridden(self):
        self.assertEqual(self.invoke("--machine", "other-box"), 0)
        self.assertTrue((self.runs / "2026-11-27-other-box-example.md").is_file())
        write_text(self.config, json.dumps({"providers": CONFIG["providers"]}))
        self.assertEqual(self.invoke(), 0)
        self.assertTrue((self.runs / "2026-11-27-local-example.md").is_file())

    def test_route_field_links_the_task_route_note_when_it_exists(self):
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.read_note()[0]["route"], "[[01-Routing/Routing-Playbook]]")
        write_text(self.vault / "01-Routing" / "Routes" / "route-implementation.md", "---\n---\n")
        self.assertEqual(self.invoke("--force"), 0)
        self.assertEqual(self.read_note()[0]["route"], "[[01-Routing/Routes/route-implementation]]")

    def test_vault_defaults_to_repo_root(self):
        self.assertEqual(log_run.REPO_ROOT, SCRIPTS.parents[1])
        args = [a for a in base_args(self.vault)]
        index = args.index("--vault")
        del args[index:index + 2]
        with patch.object(log_run, "REPO_ROOT", self.vault):
            self.assertEqual(self.invoke(args=args), 0)
        self.assertTrue(self.destination.is_file())


class NamingTests(LogRunCase):
    def test_duplicate_slug_without_seq_fails_and_seq_2_gets_suffix_02(self):
        self.assertEqual(self.invoke(), 0)
        first = self.destination.read_bytes()
        # A repeat without --seq must not clobber the first note.
        self.assertNotEqual(self.invoke("--worked", "replacement"), 0)
        self.assertIn("already exists", self.err)
        self.assertEqual(self.destination.read_bytes(), first)
        self.assertEqual(self.invoke("--seq", "2"), 0)
        second = self.runs / "2026-11-27-test-box-example-02.md"
        self.assertTrue(second.is_file())
        self.assertEqual(self.destination.read_bytes(), first)
        self.assertEqual(self.invoke("--worked", "replacement", "--force"), 0)
        self.assertIn(b"replacement", self.destination.read_bytes())
        self.assertEqual(list(self.runs.glob("*.part")), [])

    def test_invalid_arguments_leave_no_run_file(self):
        for option, value in (
            ("--slug", "../escape"), ("--task-class", ".."), ("--task-class", "nested/class"),
            ("--machine", "..\\outside"), ("--date", "2026-2-02"), ("--date", "2026-02-30"),
            ("--tokens", "-1"), ("--seq", "-1"), ("--seq", "0"), ("--provider", "example-agent"),
            ("--plan-role", "nobody"), ("--effort", ""),
        ):
            with self.subTest(option=option, value=value):
                args = base_args(self.vault)
                if option in args:
                    args[args.index(option) + 1] = value
                else:
                    args += [option, value]
                self.assertNotEqual(self.invoke(args=args), 0)
        self.assertFalse(self.runs.exists() and any(self.runs.iterdir()))

    def test_provider_must_match_plan_role(self):
        args = base_args(self.vault)
        args[args.index("--provider") + 1] = "claude"
        self.assertNotEqual(self.invoke(args=args), 0)
        self.assertIn("--provider must be", self.err)


class PublishTests(LogRunCase):
    def test_no_partial_file_on_error(self):
        self.runs.mkdir(parents=True)
        with patch.object(log_run.os, "fsync", side_effect=OSError("synthetic disk failure")):
            with self.assertRaisesRegex(OSError, "synthetic disk failure"):
                log_run.publish_run(self.destination, "unpublished\n", force=False)
        self.assertEqual(list(self.runs.iterdir()), [])
        # Through the CLI the failure is a one-line error, nonzero, and nothing is left behind.
        with patch.object(log_run.os, "fsync", side_effect=OSError("synthetic disk failure")):
            self.assertEqual(self.invoke(), 1)
        self.assertIn("synthetic disk failure", self.err)
        self.assertNotIn("Traceback", self.err)
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_concurrent_writers_publish_one_complete_run(self):
        def publish(number):
            try:
                log_run.publish_run(self.destination, f"writer {number}\n", force=False)
                return number
            except FileExistsError:
                return None

        self.runs.mkdir(parents=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as workers:
            winners = [winner for winner in workers.map(publish, range(8)) if winner is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.destination.read_bytes(), f"writer {winners[0]}\n".encode("utf-8"))
        self.assertEqual(list(self.runs.glob("*.part")), [])


class ConfigErrorTests(LogRunCase):
    def test_unsafe_machine_id_from_config_is_reported_as_config(self):
        write_text(self.config, json.dumps({"machine_id": "my box", "providers": CONFIG["providers"]}))
        self.assertNotEqual(self.invoke(), 0)
        self.assertIn("machine_id", self.err)
        self.assertNotIn("--machine", self.err)
        self.assertFalse(self.runs.exists())

    def test_missing_config_is_one_line_error_without_traceback(self):
        missing = self.root / "nope.json"
        with patch.dict(os.environ, {vault_schema.CONFIG_ENV_VAR: str(missing)}):
            code = self.invoke()
        self.assertNotEqual(code, 0)
        self.assertIn("providers.example.json", self.err)
        self.assertNotIn("Traceback", self.err)
        self.assertFalse(self.runs.exists())


class SubprocessTests(unittest.TestCase):
    def test_path_with_spaces_and_unicode(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "my répo こんにちは"
            scripts = repo / "04-Playbooks" / "scripts"
            scripts.mkdir(parents=True)
            for name in ("log_run.py", "vault_schema.py"):
                shutil.copy(SCRIPTS / name, scripts / name)
            write_text(repo / "config" / "providers.json", json.dumps(CONFIG))
            elsewhere = Path(temp) / "some other cwd"
            elsewhere.mkdir()
            env = {key: value for key, value in os.environ.items() if key != vault_schema.CONFIG_ENV_VAR}
            env["PYTHONIOENCODING"] = "utf-8"
            result = subprocess.run(
                [sys.executable, str(scripts / "log_run.py"), *base_args()],
                cwd=elsewhere, env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = repo / "01-Routing" / "Runs" / "2026-11-27-test-box-example.md"
            self.assertEqual(Path(result.stdout.strip()), expected.resolve())
            frontmatter, body, errors = vault_schema.parse_frontmatter(expected.read_text(encoding="utf-8"))
            self.assertEqual(errors, [])
            self.assertEqual(frontmatter["machine"], "test-box")
            self.assertIn("Café mieux", body)
            # An explicit --vault with spaces and non-ASCII characters works as well.
            vault = Path(temp) / "väult dir"
            result = subprocess.run(
                [sys.executable, str(scripts / "log_run.py"), *base_args(vault)],
                cwd=elsewhere, env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((vault / "01-Routing" / "Runs" / "2026-11-27-test-box-example.md").is_file())

    def test_stdout_not_utf8_with_non_ascii_vault_path_still_succeeds(self):
        # A narrow stdout encoding (here cp1252) must not turn a written note into a failure.
        with tempfile.TemporaryDirectory() as temp:
            vault = Path(temp) / "väult こんにちは"
            write_text(Path(temp) / "providers.json", json.dumps(CONFIG))
            env = {key: value for key, value in os.environ.items()
                   if key not in (vault_schema.CONFIG_ENV_VAR, "PYTHONUTF8")}
            env[vault_schema.CONFIG_ENV_VAR] = str(Path(temp) / "providers.json")
            env["PYTHONIOENCODING"] = "cp1252"
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "log_run.py"), *base_args(vault)],
                cwd=temp, env=env, capture_output=True,
            )
            stderr = result.stderr.decode("utf-8", "replace")
            self.assertEqual(result.returncode, 0, stderr)
            self.assertNotIn("Traceback", stderr)
            note = vault / "01-Routing" / "Runs" / "2026-11-27-test-box-example.md"
            self.assertTrue(note.is_file())
            self.assertIn("2026-11-27-test-box-example.md", result.stdout.decode("utf-8", "replace"))
            # A retry reports the existing note rather than a crash, proving the first run was complete.
            again = subprocess.run(
                [sys.executable, str(SCRIPTS / "log_run.py"), *base_args(vault)],
                cwd=temp, env=env, capture_output=True,
            )
            self.assertEqual(again.returncode, 1)

    def test_missing_config_exits_nonzero_with_one_line_error(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ)
            env[vault_schema.CONFIG_ENV_VAR] = str(Path(temp) / "missing.json")
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "log_run.py"), *base_args(Path(temp) / "v")],
                cwd=temp, env=env, capture_output=True, text=True, encoding="utf-8",
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("providers.example.json", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((Path(temp) / "v").exists())


if __name__ == "__main__":
    unittest.main()

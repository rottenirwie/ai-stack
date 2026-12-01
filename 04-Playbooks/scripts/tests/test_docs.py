"""Checks that the documentation is complete, link-clean, personal-data-free and runnable.

Run from the repo root: ``python -m unittest discover -s 04-Playbooks/scripts/tests -p "test_docs.py" -v``.
Standard library only.

Command blocks in the docs are tagged by an HTML comment on the line directly above the fence:

* ``<!-- verify -->``: every line is a command run with the repo root as cwd. Only safe forms are
  allowed (``--help``, ``vault_lint.py`` and read-only ``route_check.py``), and
  ``$AI_STACK_CONFIG`` points at ``config/providers.example.json`` so no local config is needed.
* ``<!-- verify exit=N -->``: same, but the expected exit status is N. A line of the form
  ``echo '<json>' | <python command>`` pipes the JSON to the command's stdin.
* ``<!-- verify-copy -->``: the commands change files (``cp``/``copy`` and ``log_run.py``), so they
  run in order, per document, inside a throwaway copy of the repo, never in the real one.
  ``verify-copy:win`` and ``verify-copy:posix`` blocks are the Windows-only and macOS/Linux-only
  forms of the same step; each document is replayed once per platform sequence in its own copy.

``py -3``, ``python3`` and ``python`` at the start of a command all run the current interpreter.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "04-Playbooks" / "scripts"
EXAMPLE_CONFIG = ROOT / "config" / "providers.example.json"

DOC_FILES = [
    "README.md",
    "CONTRIBUTING.md",
    "docs/getting-started.md",
    "docs/concepts.md",
    "docs/using-effectively.md",
    "docs/customizing.md",
    "docs/hooks.md",
    "docs/faq.md",
]

# Generic denylist: real home-directory paths and noreply addresses must never appear in the docs.
DENYLIST = [
    "C:/" + "Users",
    "/Us" + "ers/",
    "noreply.github.com",
]
# Claims the README must not make.
README_FORBIDDEN = re.compile(
    r"\b(grants?|stars?|adopt\w*|benchmarks?|downloads?|trusted by|used by|in production at)\b", re.IGNORECASE
)
VERIFY_TAG = re.compile(r"^<!--\s*(verify(?:-copy(?::(?:win|posix))?)?)(?:\s+exit=(\d+))?\s*-->\s*$")
SAFE_ROUTE_FLAGS_DENIED = ("--mark-exhausted", "--clear-exhausted")
KNOWN_SCRIPTS = {"route_check.py", "log_run.py", "vault_lint.py", "hook_pre_tool_guard.py",
                 "hook_post_write.py", "hook_stop_failure.py"}
READ_ONLY_HOOK_SCRIPTS = {"hook_pre_tool_guard.py", "hook_post_write.py"}
GENERATED = {"config/providers.json"}
PATH_RE = re.compile(
    r"(?<![\w/.\-])((?:00-Bases|01-Routing|02-Memory|03-Projects|04-Playbooks|05-Wiki|99-Templates|"
    r"config|examples|docs|tests)/[A-Za-z0-9_./\-]*\.(?:md|py|json|base))"
)
FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})")


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def strip_code(text):
    """Remove fenced blocks and inline code spans, keeping line structure irrelevant."""
    kept, fence = [], None
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if fence is None and match:
            fence = match.group(2)[0] * len(match.group(2))
            continue
        if fence is not None:
            if match and match.group(2).startswith(fence) and line.strip().strip(fence[0]) == "":
                fence = None
            continue
        kept.append(re.sub(r"`[^`]*`", "", line))
    return "\n".join(kept)


def strip_headings_source(path):
    """Return the file text without fenced code, so ``# comment`` lines are not mistaken for headings."""
    kept, fence = [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        match = FENCE_RE.match(line)
        if match:
            marker = match.group(2)[0] * len(match.group(2))
            if fence is None:
                fence = marker
            elif marker.startswith(fence):
                fence = None
            continue
        if fence is None:
            kept.append(line)
    return "\n".join(kept)


def extract_blocks(text):
    """Yield ``(tag, expected_exit, [command lines], first_line_number)`` for each tagged block."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = VERIFY_TAG.match(lines[index].strip())
        if not match:
            index += 1
            continue
        tag, code = match.group(1), match.group(2)
        index += 1
        if index >= len(lines) or not FENCE_RE.match(lines[index]):
            raise AssertionError(f"line {index}: verify tag is not directly followed by a code fence")
        fence = FENCE_RE.match(lines[index]).group(2)
        start = index + 1
        index += 1
        commands = []
        while index < len(lines) and not lines[index].strip().startswith(fence[0] * len(fence)):
            stripped = lines[index].strip()
            if stripped and not stripped.startswith("#"):
                commands.append(stripped)
            index += 1
        yield tag, int(code) if code is not None else 0, commands, start
        index += 1


def interpreter_command(tokens):
    """Map ``py -3 ...`` / ``python3 ...`` / ``python ...`` onto the current interpreter."""
    if tokens[0] == "py":
        tokens = tokens[1:]
        if tokens and re.fullmatch(r"-3(\.\d+)?", tokens[0]):
            tokens = tokens[1:]
    elif tokens[0] in ("python", "python3"):
        tokens = tokens[1:]
    else:
        return None
    return [sys.executable, "-B", *tokens]


def split_command(line):
    """Return ``(argv tokens, stdin text or None)`` for a doc command line."""
    stdin = None
    match = re.fullmatch(r"echo\s+'(.*)'\s*\|\s*(.+)", line)
    if match:
        stdin, line = match.group(1), match.group(2)
    return shlex.split(line, posix=True), stdin


def script_of(argv):
    for token in argv:
        name = Path(token.replace("\\", "/")).name
        if name in KNOWN_SCRIPTS:
            return name
    return None


def base_env(config_path):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["AI_STACK_CONFIG"] = str(config_path)
    for name in ("AI_STACK_VAULT", "AI_STACK_STATE_DIR", "AI_STACK_RUNNING_PROVIDERS"):
        env.pop(name, None)
    return env


def run_line(line, cwd, env, check_safe):
    tokens, stdin = split_command(line)
    command = interpreter_command(tokens)
    if command is None:
        raise AssertionError(f"not a python command: {line}")
    script = script_of(command)
    if script is None:
        raise AssertionError(f"command does not run a known script: {line}")
    if check_safe:
        flags = set(command)
        help_only = "--help" in flags or "-h" in flags
        if not help_only:
            if script == "log_run.py" or any(flag in flags for flag in SAFE_ROUTE_FLAGS_DENIED):
                raise AssertionError(f"command changes files and needs verify-copy: {line}")
            if script in {"hook_stop_failure.py"}:
                raise AssertionError(f"command writes state and needs verify-copy: {line}")
    return subprocess.run(
        command, cwd=cwd, env=env, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=120
    )


def copy_repo(destination):
    def ignore(directory, names):
        skipped = {".git", "__pycache__", ".ai-stack-state", "providers.json"}
        if Path(directory).name == "Runs":
            skipped |= {name for name in names if name.endswith(".md")}
        return [name for name in names if name in skipped]

    shutil.copytree(ROOT, destination, ignore=ignore)


class DocFilesTests(unittest.TestCase):
    def test_every_required_doc_exists_and_is_nonempty(self):
        for relative in DOC_FILES:
            path = ROOT / relative
            self.assertTrue(path.is_file(), f"missing {relative}")
            self.assertGreater(len(path.read_text(encoding="utf-8").strip()), 200, relative)

    def test_no_denylisted_strings(self):
        for relative in DOC_FILES + ["examples/README.md"]:
            text = read(relative).casefold()
            for needle in DENYLIST:
                self.assertNotIn(needle.casefold(), text, f"{relative} contains {needle!r}")

    def test_readme_structure_and_no_unsupported_claims(self):
        text = read("README.md")
        for heading in ("Quickstart", "Layout", "Status", "License"):
            self.assertRegex(text, rf"(?m)^#+ .*{heading}", heading)
        self.assertRegex(text, r"early / v0\.1")
        self.assertIn("MIT", text)
        self.assertIsNone(README_FORBIDDEN.search(strip_code(text)), README_FORBIDDEN.search(text))
        self.assertIn("py -3", text)
        self.assertIn("python3", text)

    def test_child_rules_path_is_lowercase(self):
        for relative in DOC_FILES:
            for match in re.finditer(r"(?i)04-Playbooks/(child-rules)\.md", read(relative)):
                self.assertEqual(match.group(0), "04-Playbooks/child-rules.md", relative)

    def test_hooks_doc_states_the_limits_and_how_to_verify(self):
        text = read("docs/hooks.md")
        for phrase in ("Claude Code only", "not a security boundary", "backstop for honest mistakes",
                       "fails open", "AI_STACK_VAULT", "AI_STACK_STATE_DIR",
                       "claude-settings.example.json", "residual"):
            self.assertIn(phrase.casefold(), text.casefold(), phrase)
        self.assertRegex(text.casefold(), r"not (yet )?exercised .{0,40}live (claude code )?session")

    def test_faq_covers_the_known_edge_cases(self):
        text = read("docs/faq.md")
        for phrase in ("os.link", "FAT", "--seq", "3.13", "3.14", "see the CI workflow", "AGENTS.md"):
            self.assertIn(phrase, text, phrase)

    def test_customizing_covers_config_fields(self):
        text = read("docs/customizing.md")
        for phrase in ("unmetered_ready", "strict", "threshold_pct", "failover_to", "exhausted_until",
                       "REQUIRED_ANCHORS", "quota_updated_at", "stale_quota_hours"):
            self.assertIn(phrase, text, phrase)

    def test_customizing_quota_example_is_copy_paste_safe(self):
        text = read("docs/customizing.md")
        self.assertNotRegex(text, r'"quota_updated_at":\s*"\d{4}-', "hard-coded timestamp in the example")
        self.assertIn("datetime.now(timezone.utc)", text)
        self.assertRegex(text.casefold(), r"stale or missing")
        self.assertNotRegex(text, r"--until \d{4}-", "a hard-coded --until date is unsafe to copy")
        self.assertNotIn("makes every provider hot", text)

    def test_getting_started_does_not_tell_readers_to_delete_providers(self):
        text = read("docs/getting-started.md")
        self.assertNotRegex(text.casefold(), r"delete the providers")
        self.assertIn('"quota_policy": "strict"', text)
        self.assertIn("keep all three", text.casefold())

    def test_delegate_target_is_described_accurately(self):
        for relative in ("docs/getting-started.md", "docs/concepts.md", "docs/using-effectively.md"):
            for line in read(relative).splitlines():
                if "delegate_target" in line:
                    self.assertIn("--json", line, f"{relative}: {line}")

    def test_time_claims_are_labelled_as_estimates(self):
        for relative in DOC_FILES:
            for line in read(relative).splitlines():
                if re.search(r"\d+\s+minutes|\d+-minute", line):
                    self.assertRegex(line.casefold(), r"estimat|roughly|about", f"{relative}: {line}")
        self.assertRegex(read("docs/getting-started.md"), r"estimate, not a measurement")

    def test_contributing_covers_tests_and_personal_data(self):
        text = read("CONTRIBUTING.md")
        for phrase in ("unittest discover", "personal data", "tests/test_skeleton.py", "test_docs.py"):
            self.assertIn(phrase, text, phrase)


class LinkTests(unittest.TestCase):
    def _markdown_files(self):
        return [ROOT / relative for relative in DOC_FILES]

    def _wikilink_exists(self, target):
        target = target.strip().replace("\\", "/")
        if "/" in target:
            wanted = os.path.normpath(target).replace("\\", "/")
            return any((ROOT / candidate).is_file() for candidate in (wanted, wanted + ".md"))
        found = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts
                 and (p.name.casefold() == target.casefold() or p.stem.casefold() == target.casefold())]
        return len(found) == 1

    def test_relative_markdown_links_and_wikilinks_resolve(self):
        link_re = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
        wiki_re = re.compile(r"!?\[\[([^\]]+)\]\]")
        problems = []
        for path in self._markdown_files():
            text = path.read_text(encoding="utf-8")
            visible = strip_code(text)
            for match in link_re.finditer(visible):
                target = match.group(1).split("#", 1)[0]
                if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE):
                    continue
                if not (path.parent / target).resolve().exists():
                    problems.append(f"{path.relative_to(ROOT)}: broken link ({target})")
            # Wikilinks count even inside HTML comments (they feed the Obsidian graph), not in code.
            for match in wiki_re.finditer(visible):
                target = match.group(1).split("|", 1)[0].split("#", 1)[0]
                if target and not self._wikilink_exists(target):
                    problems.append(f"{path.relative_to(ROOT)}: broken wikilink [[{target}]]")
        self.assertEqual(problems, [])

    def test_every_repo_path_mentioned_in_the_docs_exists(self):
        problems = []
        for relative in DOC_FILES:
            for match in PATH_RE.finditer(read(relative)):
                mentioned = match.group(1)
                if mentioned in GENERATED or mentioned.startswith("01-Routing/Runs/"):
                    continue
                if not (ROOT / mentioned).exists():
                    problems.append(f"{relative}: {mentioned}")
        self.assertEqual(problems, [])

    def test_examples_readme_is_linked_from_the_hooks_doc(self):
        self.assertIn("](../examples/README.md)", read("docs/hooks.md"))

    def test_no_hidden_wikilinks_in_html_comments(self):
        for relative in DOC_FILES:
            for comment in re.findall(r"<!--.*?-->", read(relative), re.DOTALL):
                self.assertNotIn("[[", comment, f"{relative} hides a wikilink in an HTML comment")

    def test_home_and_moc_link_to_every_doc_visibly(self):
        wanted = ["docs/getting-started", "docs/concepts", "docs/using-effectively", "docs/customizing",
                  "docs/hooks", "docs/faq", "examples/README", "CONTRIBUTING", "./README"]
        for relative in ("Home.md", "05-Wiki/MOCs/MOC-AI-Stack.md"):
            text = read(relative)
            self.assertRegex(text, r"(?m)^## Documentation", relative)
            visible = strip_code(re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL))
            for target in wanted:
                self.assertRegex(visible, r"\[\[" + re.escape(target) + r"(\||\]\])", f"{relative} -> {target}")

    def test_heading_anchors_in_links_exist(self):
        def slug(heading):
            heading = re.sub(r"`", "", heading.strip().lower())
            heading = re.sub(r"[^\w\- ]", "", heading)
            return heading.replace(" ", "-")

        link_re = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s#]*)#([^)\s]+)\)")
        problems = []
        for relative in DOC_FILES:
            path = ROOT / relative
            for match in link_re.finditer(strip_code(path.read_text(encoding="utf-8"))):
                target = (path.parent / match.group(1)).resolve() if match.group(1) else path
                if not target.is_file():
                    continue
                headings = {slug(m.group(1)) for m in re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$",
                                                                  strip_headings_source(target))}
                if match.group(2) not in headings:
                    problems.append(f"{relative}: #{match.group(2)} not in {target.name}")
        self.assertEqual(problems, [])

    def test_orphan_check_has_no_warnings(self):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "vault_lint.py"), str(ROOT), "--check-anchors", "--orphans"],
            capture_output=True, text=True, encoding="utf-8", cwd=tempfile.gettempdir(),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("WARNING", result.stdout, result.stdout)
        self.assertNotIn("ERROR", result.stdout, result.stdout)


class RunnableCommandTests(unittest.TestCase):
    def test_tagged_blocks_exist_in_the_key_docs(self):
        for relative in ("README.md", "docs/getting-started.md", "docs/hooks.md"):
            blocks = list(extract_blocks(read(relative)))
            self.assertTrue(blocks, f"{relative} has no <!-- verify --> blocks")

    def test_verify_blocks_run_against_the_repo(self):
        env = base_env(EXAMPLE_CONFIG)
        ran = 0
        for relative in DOC_FILES:
            for tag, expected, commands, start in extract_blocks(read(relative)):
                if tag != "verify":
                    continue
                for line in commands:
                    with self.subTest(doc=relative, line=line):
                        result = run_line(line, ROOT, env, check_safe=True)
                        self.assertEqual(result.returncode, expected, f"{line}\n{result.stdout}\n{result.stderr}")
                        self.assertNotIn("Traceback", result.stderr)
                        ran += 1
        self.assertGreaterEqual(ran, 8)

    def test_verify_copy_blocks_run_in_a_throwaway_copy(self):
        for relative in DOC_FILES:
            all_blocks = [block for block in extract_blocks(read(relative)) if block[0].startswith("verify-copy")]
            for platform in ("win", "posix"):
                blocks = [b for b in all_blocks if b[0] in ("verify-copy", f"verify-copy:{platform}")]
                if not blocks:
                    continue
                with self.subTest(doc=relative, platform=platform), \
                        tempfile.TemporaryDirectory(prefix="ai stack docs ") as temp:
                    repo = Path(temp) / "repo copy"
                    copy_repo(repo)
                    env = base_env(repo / "config" / "providers.json")
                    env.pop("AI_STACK_CONFIG")
                    before = {p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts}
                    for _tag, expected, commands, _start in blocks:
                        for line in commands:
                            if line.split()[0] in ("cp", "copy"):
                                tokens = line.split()  # no shell: keep Windows backslashes intact
                                source = repo / tokens[1].replace("\\", "/")
                                target = repo / tokens[2].replace("\\", "/")
                                shutil.copyfile(source, target)
                                continue
                            result = run_line(line, repo, env, check_safe=False)
                            detail = "\n".join([line, result.stdout, result.stderr])
                            self.assertEqual(result.returncode, expected, detail)
                            self.assertNotIn("Traceback", result.stderr)
                    after = {p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts}
                    self.assertEqual(before, after, "a doc command wrote into the real repo")

    def test_getting_started_ends_with_a_logged_run_and_clean_lint(self):
        text = read("docs/getting-started.md")
        for needle in ("log_run.py", "vault_lint.py", "route_check.py", "providers.example.json",
                       "Subagent-Brief-Template"):
            self.assertIn(needle, text, needle)
        copy_blocks = [b for b in extract_blocks(text) if b[0] in ("verify-copy", "verify-copy:posix")]
        joined = "\n".join(line for block in copy_blocks for line in block[2])
        for needle in ("providers.example.json", "route_check.py --all", "log_run.py", "vault_lint.py"):
            self.assertIn(needle, joined, needle)
        self.assertLess(joined.index("log_run.py"), joined.index("vault_lint.py"))


if __name__ == "__main__":
    unittest.main()

"""Lint working Markdown notes in an AI vault.

Usage: ``python vault_lint.py <vault> [--json] [--file NOTE] [--check-anchors]
[--check-file-links] [--orphans]``. Exit status is 0 when there are no errors, 1 when
there is at least one error, and 2 for a usage problem (for example a missing vault).
Warnings never change the exit status.

Standard library only. Relies on Python 3.9+ (``str.removeprefix``, via ``vault_schema``).
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

# Single source of truth for the byte caps, the required invariant anchors and the frontmatter
# parser lives in vault_schema (a second copy here could silently drift from the routing scripts).
from vault_schema import BYTE_CAPS, REQUIRED_ANCHORS, is_task_class_list, parse_frontmatter  # noqa: E402

DOT_FOLDERS = {".git", ".obsidian", ".trash", ".agents", ".claude"}
EXCLUDED_ROOTS = {"06-Raw", "99-Templates"}
ANCHOR_FILE = ("04-Playbooks", "Hard-Invariants.md")
# Lowercased vault-relative path -> BYTE_CAPS key.
CAPPED_FILES = {
    "agents.md": "agents_md",
    "04-playbooks/global-pointer.md": "global_pointer",
    "04-playbooks/child-rules.md": "child_rules_md",
    "02-memory/hot.md": "hot_md",
    "02-memory/learnings.md": "learnings_md",
}
ORPHAN_EXEMPT_NAMES = {"Home.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md"}
TEXT_LINK_RE = re.compile(r"!?\[\[([^\]]+)\]\]")
FILE_URL_RE = re.compile(r"""file://[^\s)>'"]+""", re.IGNORECASE)
FRONTMATTER_ERROR_RE = re.compile(r"<frontmatter>:(\d+): (.*)", re.DOTALL)


@dataclass
class Issue:
    severity: str
    path: str
    message: str
    line: int | None = None


def _frontmatter(text):
    """Return ``(fields or None, [(line, message)])``; ``None`` fields mean no frontmatter block."""
    first = text.removeprefix("﻿").split("\n", 1)[0]
    if first.strip() != "---":
        return None, []
    fields, _, errors = parse_frontmatter(text)
    parsed = []
    for error in errors:
        match = FRONTMATTER_ERROR_RE.fullmatch(error)
        parsed.append((int(match.group(1)), match.group(2)) if match else (1, error))
    return fields, parsed


def _strip_code(text):
    kept = []
    fence_character = None
    fence_length = 0
    for line in text.splitlines():
        fence = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})", line)
        if fence:
            marker = fence.group(1)
            if fence_character is None:
                fence_character, fence_length = marker[0], len(marker)
            elif marker[0] == fence_character and len(marker) >= fence_length:
                fence_character, fence_length = None, 0
            continue
        if fence_character is None:
            kept.append(line)
    text = "\n".join(kept)
    return re.sub(r"(`+)(.*?)\1", lambda match: " " * len(match.group(0)), text, flags=re.DOTALL)


def _is_excluded(relative):
    parts = relative.parts
    if any(part.startswith(".") for part in parts[:-1]):
        return True
    return bool(parts) and parts[0].casefold() in {name.casefold() for name in EXCLUDED_ROOTS}


def _is_dot_index_excluded(relative):
    return any(part in DOT_FOLDERS or part.startswith(".") for part in relative.parts[:-1])


def _under_vault_files(root):
    files = []
    for base, directories, names in os.walk(root):
        directories[:] = sorted(
            name for name in directories if name not in DOT_FOLDERS and not name.startswith(".")
        )
        base_path = Path(base)
        for name in names:
            path = base_path / name
            relative = path.relative_to(root)
            if not _is_dot_index_excluded(relative):
                files.append(path)
    return sorted(files, key=lambda path: path.as_posix().casefold())


def _working_markdown(root, all_files):
    return [
        path
        for path in all_files
        if path.suffix.casefold() == ".md" and not _is_excluded(path.relative_to(root))
    ]


def _matches_link(target, root, indexed_files):
    target = target.strip().replace("\\", "/")
    if not target:
        return []
    if "/" in target:
        wanted = posixpath.normpath(target).casefold()
        exact = []
        md_match = []
        for path in indexed_files:
            relative = path.relative_to(root).as_posix().casefold()
            if relative == wanted:
                exact.append(path)
            elif relative == f"{wanted}.md":
                md_match.append(path)
        return exact or md_match

    wanted = target.casefold()
    exact_name = [path for path in indexed_files if path.name.casefold() == wanted]
    if exact_name:
        return exact_name
    return [path for path in indexed_files if path.stem.casefold() == wanted]


def _valid_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _read_text(path):
    with path.open("r", encoding="utf-8-sig", newline=None) as handle:
        return handle.read()


def _link_targets(text):
    for match in TEXT_LINK_RE.finditer(_strip_code(text)):
        raw_link = match.group(1).replace("\\|", "|")
        target = raw_link.split("|", 1)[0].split("#", 1)[0].strip()
        if target:
            yield target


def _file_url_path(url, root):
    decoded = unquote(urlsplit(url).path)
    if os.name == "nt" and re.match(r"^/[A-Za-z]:/", decoded):
        decoded = decoded[1:]
    candidate = Path(decoded)
    if not candidate.is_absolute():
        candidate = root / decoded.lstrip("/\\")
    return candidate


def _check_frontmatter(metadata, report):
    for field in ("last_verified", "date"):
        if field in metadata and not _valid_date(metadata[field]):
            report("error", f"frontmatter {field} must be a YYYY-MM-DD date")
    if "tags" in metadata and not isinstance(metadata["tags"], list):
        report("error", "frontmatter tags must be a list")
    if "allowed_task_classes" in metadata and not is_task_class_list(metadata["allowed_task_classes"]):
        report("error", "frontmatter allowed_task_classes must be a list of task classes")
    if "rework_needed" in metadata and not isinstance(metadata["rework_needed"], bool):
        report("error", "frontmatter rework_needed must be a boolean")
    if "effort_option" in metadata and not isinstance(metadata["effort_option"], str):
        report("error", "frontmatter effort_option must be a string")
    if "verification" in metadata and metadata["verification"] not in ("verified", "unverified"):
        report("error", "frontmatter verification must be verified or unverified")


def _check_anchors(root, report):
    canonical = root.joinpath(*ANCHOR_FILE)
    try:
        anchor_text = _read_text(canonical) if canonical.is_file() else None
    except (OSError, UnicodeError) as error:
        report("error", f"cannot read UTF-8 Markdown for anchor check: {error}", path=canonical)
        return
    if anchor_text is None:
        report("error", f"canonical anchor file is missing: {'/'.join(ANCHOR_FILE)}")
        return
    anchor_lines = anchor_text.splitlines()
    for anchor in REQUIRED_ANCHORS:
        marker = f"<!-- {anchor} -->"
        count = anchor_text.count(marker)
        if count == 0:
            report("error", f"required anchor is missing: {anchor}")
            continue
        if count > 1:
            report("error", f"required anchor appears {count} times, expected once: {anchor}", path=canonical)
            continue
        start = next(index for index, line in enumerate(anchor_lines) if marker in line)
        following = [line.strip() for line in anchor_lines[start + 1:] if line.strip()][:3]
        prefix = f"**{anchor}."
        if not any(line.startswith(prefix) and line[len(prefix):].lstrip("* \t") for line in following):
            report("error", f"required anchor has no non-empty rule line: {anchor}", path=canonical, line=start + 1)


def lint_vault(vault, files=None, check_anchors=False, check_file_links=False, orphans=False):
    """Return the list of ``Issue`` found in ``vault``; ``files`` limits which notes are scanned."""
    root = Path(vault).resolve()
    issues = []
    all_files = _under_vault_files(root)
    working = _working_markdown(root, all_files)
    scan_files = working
    if files is not None:
        selected = {Path(path).resolve() for path in files}
        scan_files = [path for path in working if path.resolve() in selected]

    working_set = set(working)
    inbound = {path: 0 for path in working}

    def issue_reporter(default_path=None):
        def report(severity, message, path=default_path, line=None):
            shown = path.relative_to(root).as_posix() if path else ""
            issues.append(Issue(severity, shown, message, line))

        return report

    for path in scan_files:
        relative = path.relative_to(root)
        report = issue_reporter(path)
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig")
        except (OSError, UnicodeError) as error:
            report("error", f"cannot read UTF-8 Markdown: {error}")
            continue
        # Measure what an LF checkout would hold, so CRLF line endings and a BOM never change a verdict.
        size = len(text.replace("\r\n", "\n").encode("utf-8"))

        cap_key = CAPPED_FILES.get(relative.as_posix().casefold())
        cap = BYTE_CAPS[cap_key] if cap_key else None
        if cap is not None and size > cap:
            report("error", f"file is {size} bytes; maximum is {cap}")
        if (
            size > BYTE_CAPS["living_note_warn"]
            and "attachments" not in {part.casefold() for part in relative.parts}
        ):
            report("warning", f"living note is {size} bytes; warning threshold is {BYTE_CAPS['living_note_warn']}")

        metadata, parse_errors = _frontmatter(text)
        for line, message in parse_errors:
            report("error", f"frontmatter parse error: {message}", line=line)
        if metadata is not None:
            _check_frontmatter(metadata, report)

        for target in _link_targets(text):
            matches = _matches_link(target, root, all_files)
            working_matches = [candidate for candidate in matches if candidate in working_set]
            if "/" not in target and len(working_matches) > 1:
                report("error", f"ambiguous bare-basename wikilink [[{target}]]")
                continue
            if not matches:
                report("error", f"wikilink target [[{target}]] does not exist")
                continue
            for candidate in working_matches:
                inbound[candidate] += 1

        if check_file_links:
            for match in FILE_URL_RE.finditer(_strip_code(text)):
                url = match.group(0).rstrip(".,;:!?")
                if not _file_url_path(url, root).exists():
                    report("error", f"file URL target does not exist: {unquote(url)}")

    if check_anchors:
        _check_anchors(root, issue_reporter())

    if orphans:
        if files is not None:
            scanned = set(scan_files)
            for path in working:
                if path in scanned:
                    continue
                try:
                    other_text = _read_text(path)
                except (OSError, UnicodeError):
                    continue
                for target in _link_targets(other_text):
                    for candidate in _matches_link(target, root, all_files):
                        if candidate in working_set:
                            inbound[candidate] += 1
        for path in working:
            relative = path.relative_to(root)
            if (
                path.name in ORPHAN_EXEMPT_NAMES
                or relative.as_posix().casefold().startswith("01-routing/runs/")
                or inbound[path] > 0
            ):
                continue
            issue_reporter(path)("warning", "working note has no inbound wikilinks")

    return issues


def _selected_file(vault, value):
    path = Path(value)
    if not path.is_absolute():
        path = Path(vault) / path
    return path.resolve()


def _fail(message):
    print(f"vault_lint.py: error: {message}", file=sys.stderr)
    return 2


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("vault", type=Path, help="vault folder to lint")
    parser.add_argument("--all", action="store_true", help="scan all working Markdown notes (the default)")
    parser.add_argument("--file", help="scan only this note (path relative to the vault, or absolute)")
    parser.add_argument("--check-anchors", action="store_true", help="verify the required invariant anchors")
    parser.add_argument("--check-file-links", action="store_true", help="verify file:// links exist")
    parser.add_argument("--orphans", action="store_true", help="warn about notes with no inbound wikilinks")
    parser.add_argument("--json", action="store_true", dest="json_output", help="print machine-readable output")
    args = parser.parse_args(argv)
    if not args.vault.is_dir():
        return _fail(f"vault folder not found: {args.vault}")
    files = None
    if args.file:
        chosen = _selected_file(args.vault, args.file)
        if not chosen.is_file():
            return _fail(f"--file does not exist: {chosen}")
        files = [chosen]
    issues = lint_vault(
        args.vault,
        files=files,
        check_anchors=args.check_anchors,
        check_file_links=args.check_file_links,
        orphans=args.orphans,
    )
    errors = sum(issue.severity == "error" for issue in issues)
    warnings = sum(issue.severity == "warning" for issue in issues)
    if args.json_output:
        print(
            json.dumps(
                {"issues": [asdict(issue) for issue in issues], "errors": errors, "warnings": warnings},
                ensure_ascii=False,
            )
        )
    else:
        for issue in issues:
            location = issue.path or "<vault>"
            if issue.line is not None:
                location += f":{issue.line}"
            print(f"{issue.severity.upper()}: {location}: {issue.message}")
        print(f"vault lint: {errors} error(s), {warnings} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

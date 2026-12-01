"""Claude Code PostToolUse hook: lint the one Markdown note that a Write/Edit/MultiEdit changed.

Reads the hook event JSON on stdin. Exit 2 (stderr is shown to the model) only when the
changed note has lint errors; every other outcome, including malformed input, exits 0 so a
hook problem never blocks work. The vault is ``$AI_STACK_VAULT`` or, when unset, the repo
root that contains this script. Claude Code only; other tools do not call this hook.

Standard library only.
"""

import json
import os
import sys
from pathlib import Path

from vault_schema import is_redirect

EXCLUDED_FOLDERS = {"06-Raw", "99-Templates"}
VAULT_ENV_VAR = "AI_STACK_VAULT"
LINTED_TOOLS = {"Write", "Edit", "MultiEdit"}


def _configure_streams():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def _vault_root(environ=None):
    environ = os.environ if environ is None else environ
    configured = environ.get(VAULT_ENV_VAR)
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[2]


def _resolved_target(path, root):
    """Return the real target path when it is a non-redirect file inside the real vault, else None."""
    try:
        lexical = Path(os.path.abspath(os.fspath(path)))
        if lexical.is_symlink() or is_redirect(lexical):
            return None
        target = lexical.resolve(strict=False)
        target.relative_to(Path(root).resolve(strict=False))
    except (OSError, RuntimeError, ValueError):
        return None
    return target


def _skip_path(path, root):
    target = _resolved_target(path, root)
    if target is None:
        return True
    if target.suffix.casefold() != ".md":
        return True
    try:
        relative = target.relative_to(Path(root).resolve(strict=False))
    except (OSError, RuntimeError, ValueError):
        return True
    excluded = {folder.casefold() for folder in EXCLUDED_FOLDERS}
    return any(part.casefold() in excluded or part.startswith(".") for part in relative.parts[:-1])


def main():
    try:
        _configure_streams()
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(event, dict):
            return 0
        tool_name = event.get("tool_name") or event.get("name")
        if tool_name and tool_name not in LINTED_TOOLS:
            return 0
        tool_input = event.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            return 0
        file_path = tool_input.get("file_path") or tool_input.get("path")
        if not isinstance(file_path, str) or not file_path:
            return 0

        vault = _vault_root()
        if _skip_path(file_path, vault):
            return 0

        from vault_lint import lint_vault

        target = _resolved_target(file_path, vault)
        if target is None:
            return 0
        issues = lint_vault(vault, files=[target])
        errors = [issue for issue in issues if issue.severity == "error"]
        for issue in errors:
            location = issue.path or target.name
            if issue.line is not None:
                location += f":{issue.line}"
            print(f"vault lint error: {location}: {issue.message}", file=sys.stderr)
        return 2 if errors else 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())

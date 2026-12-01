"""Claude Code StopFailure hook that records a rate-limit breadcrumb.

Reads the hook event JSON on stdin. When the ``error`` text looks like a provider rate or usage
limit, one JSON line is appended to ``<repo>/.ai-stack-state/rate-limit-breadcrumbs.jsonl`` (a
gitignored, repo-local directory; set ``$AI_STACK_STATE_DIR`` to use another directory). Feed
that file to ``route_check.py --breadcrumbs`` so a recently rate-limited provider is skipped for
the cooldown window.

Privacy: only ``utc``, ``timestamp``, ``provider``, ``plan_role`` and ``event`` are written. The
error text, working directory, session id and every other field of the event are discarded, and
``provider``/``plan_role`` are kept only when they are one of a few well-known tool names
(``KNOWN_PROVIDERS``/``KNOWN_ROLES``); anything else, including key-shaped strings or names, is
replaced by the default, so the file cannot carry personal data.

The hook always exits 0 (a hook problem must never block the host), including on malformed
stdin and on write errors. Claude Code only. Standard library only (Python 3.8+ syntax).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys


STATE_ENV_VAR = "AI_STACK_STATE_DIR"
STATE_DIR_NAME = ".ai-stack-state"
LOG_NAME = "rate-limit-breadcrumbs.jsonl"

_QUOTA_CONTEXT = r"(?:api|usage|rate|tokens?|messages?|requests?)"
RATE_LIMIT = re.compile(
    r"(?<![a-z0-9])(?:rate[\s_-]*limit(?:ed|ing)?|http(?:/[0-9.]+)?[\s_-]+429\b|too many requests|"
    rf"usage[\s_-]+limit|{_QUOTA_CONTEXT}[\s_-]+quota|quota[\s_-]+{_QUOTA_CONTEXT})(?![a-z0-9])",
    re.IGNORECASE,
)
# Claude Code does not send these fields; if another caller does, only these exact values are kept.
KNOWN_PROVIDERS = frozenset({"claude-code", "claude", "codex", "gemini", "copilot"})
KNOWN_ROLES = frozenset({"claude", "codex", "gemini", "copilot"})
DEFAULT_PROVIDER = "claude-code"
DEFAULT_ROLE = "claude"


def _identifier(value, known, default):
    """Keep only well-known routing IDs; any other string could carry private data."""
    return value if isinstance(value, str) and value in known else default


def _log_path(environ=None):
    environ = os.environ if environ is None else environ
    configured = environ.get(STATE_ENV_VAR)
    if configured:
        return Path(configured) / LOG_NAME
    return Path(__file__).resolve().parents[2] / STATE_DIR_NAME / LOG_NAME


def main():
    try:
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure:
                reconfigure(encoding="utf-8", errors="replace")
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(payload, dict):
            return 0
        error = payload.get("error")
        if not isinstance(error, str) or not RATE_LIMIT.search(error):
            return 0
        utc_now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        # Persist routing fields only: never cwd, session IDs, or raw error text.
        record = {
            "utc": utc_now,
            "timestamp": utc_now,
            "provider": _identifier(payload.get("provider"), KNOWN_PROVIDERS, DEFAULT_PROVIDER),
            "plan_role": _identifier(payload.get("plan_role"), KNOWN_ROLES, DEFAULT_ROLE),
            "event": "rate_limit",
        }
        log = _log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Publish one Markdown run log without exposing a partially written file.

Writes ``01-Routing/Runs/<date>-<machine>-<slug>[-NN].md`` under the vault (default: this repo).
The machine id comes from ``machine_id`` in the provider config unless ``--machine`` is given.

Standard library only; relies on Python 3.9+ (``Path.unlink(missing_ok=True)`` needs 3.8).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from vault_schema import DATE_PATTERN, SAFE_ID, TASK_SLUG, load_config, resolve_role_or_provider

REPO_ROOT = Path(__file__).resolve().parents[2]
_LOG_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*")


def _validate_date(value: str) -> str:
    if not DATE_PATTERN.fullmatch(value):
        raise argparse.ArgumentTypeError("expected a YYYY-MM-DD date")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a valid calendar date") from exc
    return value


def _nonnegative(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("expected a non-negative integer")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", required=True, type=_validate_date)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--task-class", required=True)
    parser.add_argument("--machine", help="override machine_id from the config")
    parser.add_argument("--plan-role", required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--requested-model", required=True)
    parser.add_argument("--executed-model", default="unknown")
    parser.add_argument("--effort", required=True)
    parser.add_argument("--outcome", choices=("pass", "partial", "fail"), required=True)
    parser.add_argument("--rework", choices=("true", "false"), required=True)
    parser.add_argument("--speed", choices=("fast", "medium", "slow"), required=True)
    parser.add_argument("--quota", choices=("free", "low", "medium", "high"), required=True)
    parser.add_argument("--tokens", type=_nonnegative, default=0)
    parser.add_argument("--worked", required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--verification", choices=("unverified", "verified"), default="unverified")
    parser.add_argument("--leg", choices=("primary", "fallback", "critical-panel", "standin", "manual"),
                        default="primary")
    parser.add_argument("--seq", type=_nonnegative, help="positive run number; adds a -NN filename suffix")
    parser.add_argument("--force", action="store_true", help="replace an existing run log")
    parser.add_argument("--vault", type=Path, help="vault root (default: the repo root)")
    parser.add_argument("--config", type=Path,
                        help="provider config (default: $AI_STACK_CONFIG or config/providers.json)")
    return parser


def run_path(vault: Path, day: str, machine: str, slug: str, seq: int | None) -> Path:
    """Construct a filename and reject redirects outside the expected Runs directory."""
    _validate_date(day)
    if not _LOG_SLUG.fullmatch(slug):
        raise ValueError("--slug must contain only letters, digits, and dashes and start with a letter or digit")
    if not SAFE_ID.fullmatch(machine):
        raise ValueError("--machine must be a filename-safe ID")
    if seq is not None and seq < 1:
        raise ValueError("--seq must be a positive integer")
    root = vault.expanduser().resolve()
    runs = root / "01-Routing" / "Runs"
    suffix = "" if seq is None else f"-{seq:02d}"
    output = runs / f"{day}-{machine}-{slug}{suffix}.md"
    if runs.resolve() != runs or output.resolve().parent != runs:
        raise ValueError("run log must be contained in the vault's 01-Routing/Runs directory")
    return output


def _route_link(vault: Path, task_class: str) -> str:
    """Link the task's route note when it exists, else the Routing Playbook."""
    if (vault.expanduser() / "01-Routing" / "Routes" / f"route-{task_class}.md").is_file():
        return f"[[01-Routing/Routes/route-{task_class}]]"
    return "[[01-Routing/Routing-Playbook]]"


_LINE_SEPARATORS = {chr(code): "%su%04x" % (chr(92), code) for code in (0x85, 0x2028, 0x2029)}


def _dump(value) -> str:
    """JSON-encode a frontmatter value, keeping Unicode line separators escaped on one line."""
    text = json.dumps(value, ensure_ascii=False)
    for char, escaped in _LINE_SEPARATORS.items():
        text = text.replace(char, escaped)
    return text


def _print_path(path: Path) -> None:
    """Print the published path; a narrow stdout encoding must not fail an already-written run."""
    try:
        print(path)
    except UnicodeEncodeError:
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is None:
            print(str(path).encode("ascii", "backslashreplace").decode("ascii"))
        else:
            sys.stdout.flush()
            buffer.write((str(path) + "\n").encode("utf-8"))
            buffer.flush()


def _log_text(args, machine: str, role: str, instance: str, vault: Path) -> str:
    fields = {
        "type": "run_log",
        "date": args.date,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "machine": machine,
        "task_class": args.task_class,
        "route": _route_link(vault, args.task_class),
        "route_leg": args.leg,
        "plan_role": role,
        "provider_id": instance,
        "requested_model": args.requested_model,
        "executed_model": args.executed_model,
        "effort": args.effort,
        "outcome": args.outcome,
        "rework_needed": args.rework == "true",
        "speed_rating": args.speed,
        "quota_impact": args.quota,
        "tokens_est": args.tokens,
        "verification": args.verification,
        "tags": ["routing/run"],
    }
    frontmatter = "\n".join(f"{key}: {_dump(value)}" for key, value in fields.items())
    body = (
        f"# Run Log: {args.date} · {args.slug}\n\n"
        f"## What Worked\n\n{args.worked}\n\n"
        f"## Routing Takeaway\n\n{args.notes}\n"
    )
    return f"---\n{frontmatter}\n---\n\n{body}".replace("\r\n", "\n").replace("\r", "\n")


def publish_run(output: Path, text: str, *, force: bool) -> None:
    """Write and sync a sibling temporary file before publishing it atomically."""
    output = output.expanduser()
    temporary = output.parent / f".tmp-{os.getpid()}-{uuid4().hex}.part"
    handle = temporary.open("x", encoding="utf-8", newline="\n")
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if force:
            os.replace(temporary, output)
        else:
            os.link(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def _fail(message: str) -> int:
    print(f"log_run.py: error: {' '.join(str(message).split())}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        machine = config["machine_id"] if args.machine is None else args.machine
        if not SAFE_ID.fullmatch(machine):
            source = "--machine" if args.machine is not None else "machine_id in the config"
            raise ValueError(f"{source} must be a filename-safe ID (letters, digits, '_' or '-')")
        if not TASK_SLUG.fullmatch(args.task_class):
            raise ValueError("--task-class must be a lowercase dash-separated slug")
        role, instance, _ = resolve_role_or_provider(config, args.plan_role)
        if role.casefold() != args.plan_role.strip().casefold():
            raise ValueError("--plan-role must name a logical plan role")
        if args.provider.strip().casefold() != instance.casefold():
            raise ValueError(f"--provider must be {instance!r} for plan role {role!r}")
        for name in ("requested_model", "executed_model", "effort"):
            if not getattr(args, name).strip():
                raise ValueError(f"--{name.replace('_', '-')} must be non-empty")
        vault = args.vault or REPO_ROOT
        output = run_path(vault, args.date, machine, args.slug, args.seq)
    except (OSError, ValueError) as exc:
        return _fail(exc)

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        publish_run(output, _log_text(args, machine, role, instance, vault), force=args.force)
    except FileExistsError:
        print(f"Run log already exists at {output}. Use --seq for a new run or --force to replace it.",
              file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Could not publish run log: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    _print_path(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())

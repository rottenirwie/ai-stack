"""Shared defaults, frontmatter parsing, and provider configuration for the stack.

Standard library only. Relies on Python 3.9+ (``str.removeprefix``, ``dict |``).
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

BYTE_CAPS = {
    "global_pointer": 2048,
    "agents_md": 5120,
    "child_rules_md": 3072,
    "hot_md": 2048,
    "learnings_md": 4096,
    "living_note_warn": 25600,
}
REQUIRED_ANCHORS = [
    "R-CLAIM-01", "R-CLAIM-02", "R-CLAIM-03", "R-CLAIM-04",
    "R-REVIEW-01", "R-REVIEW-02", "R-REVIEW-03", "R-REVIEW-04",
    "R-SECRET-01", "R-RESEARCH-01", "R-MODEL-01", "R-CONT-01", "R-CONT-02", "R-LIVE-01",
]

CONFIG_ENV_VAR = "AI_STACK_CONFIG"
EXAMPLE_CONFIG = "config/providers.example.json"
FAMILIES = ("claude", "codex", "gemini", "other")
QUOTA_POLICIES = ("strict", "unmetered_ready")

SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
TASK_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_FIELD = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*))?")
_ITEM = re.compile(r"( *)-(?:[ \t]+(.*)|$)")
_INTEGER = re.compile(r"[+-]?[0-9]+")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_SINGLE_QUOTED = re.compile(r"'(?:[^']|'')*'")
_TIMESTAMP = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]+))?(Z|[+-][0-9]{2}:[0-9]{2})"
)


def _unquoted_punctuation(text: str, punctuation: str):
    """Yield separators outside quoted scalars, raising on unterminated quotes."""
    index = 0
    quote = None
    at_value_start = True
    while index < len(text):
        char = text[index]
        if quote == '"':
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif quote == "'":
            if char == quote:
                if text[index:index + 2] == "''":
                    index += 2
                    continue
                quote = None
        elif char in punctuation and (char != "#" or index == 0 or text[index - 1].isspace()):
            yield index
            at_value_start = True
        elif char == "-" and at_value_start and text[index + 1:index + 2] in (" ", "\t"):
            pass
        elif char in "'\"" and at_value_start:
            quote = char
            at_value_start = False
        elif char in ":,[{":
            at_value_start = True
        elif not char.isspace():
            at_value_start = False
        index += 1
    if quote:
        raise ValueError("unterminated quoted string")


def _parse_scalar(value: str):
    if not value or value in ("null", "~"):
        return None
    if value.startswith('"'):
        decoded = json.loads(value)
        if not isinstance(decoded, str):
            raise ValueError("expected a JSON string")
        return decoded
    if value.startswith("'"):
        if not _SINGLE_QUOTED.fullmatch(value):
            raise ValueError("invalid single-quoted string")
        return value[1:-1].replace("''", "'")
    if value in ("true", "false"):
        return value == "true"
    if DATE_PATTERN.fullmatch(value):
        return value
    if _INTEGER.fullmatch(value):
        return int(value)
    if _DECIMAL.fullmatch(value):
        number = float(value)
        if math.isfinite(number):
            return number
        raise ValueError("number must be finite")
    if value.lower().lstrip("+-") in {"nan", ".nan", "inf", ".inf", "infinity", ".infinity"}:
        raise ValueError("number must be finite")
    if (
        value[0] in "[]{}&*!|>@\x60"
        or value == "-"
        or value.startswith(("- ", "? ", ": "))
        or value.endswith(":")
        or re.search(r":[ \t]", value)
    ):
        raise ValueError("unsupported YAML value")
    return value


def _parse_value(value: str):
    if not value.startswith("["):
        return _parse_scalar(value)
    if not value.endswith("]"):
        raise ValueError("unterminated inline list")
    inner = value[1:-1]
    if not inner.strip():
        return []
    stops = list(_unquoted_punctuation(inner, ",[]{}"))
    if any(inner[stop] != "," for stop in stops):
        raise ValueError("unsupported nested collection or unmatched bracket")
    if not stops or inner[stops[-1] + 1:].strip():
        stops.append(len(inner))
    start = 0
    items = []
    for stop in stops:
        item = inner[start:stop].strip()
        if not item:
            raise ValueError("empty inline list item")
        items.append(_parse_scalar(item))
        start = stop + 1
    return items


def parse_frontmatter(text: str, source: str = "") -> tuple[dict, str, list[str]]:
    """Parse one flat Markdown frontmatter block and return fields, body, and errors."""
    lines = StringIO(text.removeprefix("\ufeff"), newline="").readlines()
    location = source or "<frontmatter>"
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text, [f"{location}:1: expected opening --- delimiter"]
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if end is None:
        return {}, text, [f"{location}:{len(lines)}: missing closing --- delimiter"]

    fields = {}
    errors = []
    list_key = None
    list_indent = None
    for line_number, raw in enumerate(lines[1:end], start=2):
        try:
            line = raw[:next(_unquoted_punctuation(raw, "#"), len(raw))].rstrip()
            if not line:
                continue
            item = _ITEM.fullmatch(line)
            if item:
                indent, value = item.groups()
                if list_key is None or (list_indent is not None and indent != list_indent):
                    raise ValueError("unexpected block list item or indentation")
                if not value or not value.strip():
                    raise ValueError("empty block list item")
                parsed = _parse_scalar(value.strip())
                if fields[list_key] is None:
                    fields[list_key] = []
                    list_indent = indent
                fields[list_key].append(parsed)
                continue

            list_key = list_indent = None
            field = _FIELD.fullmatch(line)
            if field is None:
                raise ValueError("expected a top-level key: value or a block list")
            key, value = field.groups()
            if key in fields:
                raise ValueError(f"duplicate key {key!r}")
            fields[key] = _parse_value(value or "")
            if not value:
                list_key = key
        except ValueError as exc:
            errors.append(f"{location}:{line_number}: {exc}")
    return fields, "".join(lines[end + 1:]), errors


def _reject_json_constant(value: str):
    raise ValueError(f"non-finite JSON number {value}")


def parse_extra_options(raw: str | dict | None) -> dict:
    """Accept a JSON object, a dict, or an absent options field."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}
    data = json.loads(raw, parse_constant=_reject_json_constant) if isinstance(raw, str) else raw
    if not isinstance(data, dict) or any(not isinstance(key, str) for key in data):
        raise ValueError("extra_options must be a JSON object")
    try:
        json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("extra_options must contain finite JSON values") from exc
    return dict(data)


def is_bounded_number(value, minimum: float, maximum: float) -> bool:
    """Check JSON numeric input without accepting booleans or non-finite values."""
    return type(value) in (int, float) and minimum <= value <= maximum and (
        isinstance(value, int) or math.isfinite(value)
    )


def is_task_class_list(value) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(task, str) and TASK_SLUG.fullmatch(task) for task in value
    )


def is_redirect(path: Path) -> bool:
    """Check for a symlink or Windows reparse point without following it."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(info, "st_file_attributes", 0) & reparse)


def parse_utc_timestamp(value: str) -> datetime:
    """Parse an ISO 8601 date-time with a ``Z`` or numeric offset and return it in UTC.

    Fractional seconds of any length are accepted (older Pythons only take 3 or 6 digits).
    Naive timestamps raise ``ValueError`` so a missing timezone is never guessed.
    """
    match = _TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError("expected an ISO 8601 UTC timestamp such as 2026-01-31T12:00:00Z")
    day, clock, fraction, zone = match.groups()
    micro = f".{(fraction + '000000')[:6]}" if fraction else ""
    parsed = datetime.fromisoformat(f"{day}T{clock}{micro}{'+00:00' if zone == 'Z' else zone}")
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError as exc:  # e.g. 9999-12-31T23:59:59-05:00 is past the end of UTC datetime range
        raise ValueError("timestamp is outside the supported date range once converted to UTC") from exc


def default_config_path() -> Path:
    """``$AI_STACK_CONFIG`` when set and non-empty, else ``<repo>/config/providers.json``."""
    configured = os.environ.get(CONFIG_ENV_VAR)
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "config" / "providers.json"


def _one_line(text: object) -> str:
    return " ".join(str(text).split())


def _validate_provider(role: str, supplied: object, where: str) -> dict:
    if not isinstance(supplied, dict):
        raise ValueError(f"{where}: providers.{role} must be a JSON object")
    entry = {"instance_id": role, "quota_policy": "strict", "effort_key": "effort", "expected_models": []}
    entry.update(supplied)
    prefix = f"{where}: providers.{role}"
    if entry.get("family") not in FAMILIES:
        raise ValueError(f"{prefix}.family must be one of {', '.join(FAMILIES)}")
    if not isinstance(entry["instance_id"], str) or not SAFE_ID.fullmatch(entry["instance_id"]):
        raise ValueError(f"{prefix}.instance_id must be a safe id (letters, digits, '_' or '-')")
    if entry["quota_policy"] not in QUOTA_POLICIES:
        raise ValueError(f"{prefix}.quota_policy must be one of {', '.join(QUOTA_POLICIES)}")
    if not isinstance(entry["effort_key"], str) or not entry["effort_key"]:
        raise ValueError(f"{prefix}.effort_key must be a non-empty string")
    models = entry["expected_models"]
    if not isinstance(models, list) or any(not isinstance(model, str) or not model for model in models):
        raise ValueError(f"{prefix}.expected_models must be a list of non-empty strings")
    if "threshold_pct" in entry and not is_bounded_number(entry["threshold_pct"], 0, 100):
        raise ValueError(f"{prefix}.threshold_pct must be finite and between 0 and 100")
    if entry.get("quota_used_pct") is not None and not is_bounded_number(entry["quota_used_pct"], 0, 100):
        raise ValueError(f"{prefix}.quota_used_pct must be finite and between 0 and 100")
    for key in ("quota_updated_at", "exhausted_until"):
        if entry.get(key) is not None:
            try:
                parse_utc_timestamp(entry[key])
            except ValueError as exc:
                raise ValueError(f"{prefix}.{key} is not a valid UTC timestamp: {_one_line(exc)}") from exc
    if entry.get("failover_to") is not None and (
        not isinstance(entry["failover_to"], str) or not entry["failover_to"]
    ):
        raise ValueError(f"{prefix}.failover_to must be a role id")
    return entry


def _validate_failover(providers: dict, where: str) -> None:
    for role, entry in providers.items():
        target = entry.get("failover_to")
        if target is not None and target not in providers:
            raise ValueError(f"{where}: providers.{role}.failover_to refers to unknown role {target!r}")
    for start in providers:
        chain = [start]
        while (target := providers[chain[-1]].get("failover_to")) is not None:
            if target in chain:
                loop = " -> ".join([*chain[chain.index(target):], target])
                raise ValueError(f"{where}: failover cycle {loop}")
            chain.append(target)


def _no_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def load_config(path: Path | None = None) -> dict:
    """Load and validate the provider configuration, applying defaults.

    ``path`` wins over ``$AI_STACK_CONFIG``, which wins over ``<repo>/config/providers.json``.
    Every failure is a ``ValueError`` with a single-line message that names the file and
    points at ``config/providers.example.json``.
    """
    config_path = Path(path).expanduser() if path is not None else default_config_path()
    try:
        return _load_config(config_path)
    except ValueError as exc:
        message = _one_line(exc)
        if EXAMPLE_CONFIG not in message:
            message += f" (see {EXAMPLE_CONFIG} for the expected format)"
        raise ValueError(message) from exc


def _load_config(config_path: Path) -> dict:
    if not config_path.is_file():
        raise ValueError(
            f"config file not found: {config_path} "
            f"(copy {EXAMPLE_CONFIG} to config/providers.json, or set {CONFIG_ENV_VAR})"
        )
    # Defer rejecting non-finite constants so provider fields can report their own field path first.
    non_finite = []

    def keep_non_finite(constant: str) -> float:
        non_finite.append(constant)
        return float(constant.replace("Infinity", "inf"))

    try:
        user_config = json.loads(config_path.read_text(encoding="utf-8-sig"),
                                 parse_constant=keep_non_finite, object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError, RecursionError) as exc:  # RecursionError: absurdly nested JSON
        raise ValueError(f"could not read config {config_path}: {_one_line(exc)}") from exc
    where = str(config_path)
    if not isinstance(user_config, dict):
        raise ValueError(f"{where}: config must be a JSON object")
    config = {
        "schema_version": 1,
        "machine_id": "local",
        "default_threshold_pct": 75,
        "stale_quota_hours": 6,
        "cooldown_hours": 2,
        "providers": {},
    } | user_config

    if type(config["schema_version"]) is not int or config["schema_version"] != 1:
        raise ValueError(f"{where}: unsupported schema_version {config['schema_version']!r} (expected 1)")
    if not isinstance(config["machine_id"], str) or not config["machine_id"]:
        raise ValueError(f"{where}: machine_id must be a non-empty string")
    if not is_bounded_number(config["default_threshold_pct"], 0, 100):
        raise ValueError(f"{where}: default_threshold_pct must be finite and between 0 and 100")
    for key in ("stale_quota_hours", "cooldown_hours"):
        if not is_bounded_number(config[key], 0, float("inf")):
            raise ValueError(f"{where}: {key} must be finite and non-negative")
    configured = config["providers"]
    if not isinstance(configured, dict):
        raise ValueError(f"{where}: providers must be a JSON object")

    providers = {}
    roles_seen = {}
    instances_seen = {}
    for role, supplied in configured.items():
        if not SAFE_ID.fullmatch(role):
            raise ValueError(f"{where}: invalid role id {role!r} (letters, digits, '_' or '-')")
        if role.casefold() in roles_seen:
            raise ValueError(f"{where}: duplicate role {role!r} (collides with {roles_seen[role.casefold()]!r})")
        roles_seen[role.casefold()] = role
        entry = _validate_provider(role, supplied, where)
        instance = entry["instance_id"].casefold()
        if instance in instances_seen:
            raise ValueError(f"{where}: duplicate provider instance_id for {role} (also used by {instances_seen[instance]})")
        instances_seen[instance] = role
        providers[role] = entry
    for role, entry in providers.items():
        owner = roles_seen.get(entry["instance_id"].casefold())
        if owner is not None and owner != role:
            raise ValueError(f"{where}: providers.{role}.instance_id {entry['instance_id']!r} collides with role {owner!r}")
    _validate_failover(providers, where)

    if non_finite:
        raise ValueError(f"could not read config {config_path}: non-finite JSON number {non_finite[0]}")
    config["providers"] = providers
    return config


def resolve_role_or_provider(cfg: dict, value: str) -> tuple[str, str, dict]:
    """Return the logical role, physical ID, and provider settings for either name."""
    normalized = value.strip().casefold() if isinstance(value, str) else ""
    providers = cfg["providers"]
    for role, provider in providers.items():
        if role.casefold() == normalized:
            return role, provider["instance_id"], provider
    for role, provider in providers.items():
        if provider["instance_id"].casefold() == normalized:
            return role, provider["instance_id"], provider
    raise ValueError(f"unknown role or provider {value!r}")

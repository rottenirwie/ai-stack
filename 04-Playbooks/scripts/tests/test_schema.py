"""Tests for vault_schema: config loading/validation and the frontmatter parser."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))

import vault_schema  # noqa: E402


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def provider(**overrides) -> dict:
    base = {
        "family": "claude",
        "instance_id": "inst-a",
        "quota_policy": "strict",
        "effort_key": "effort",
        "expected_models": ["placeholder-model"],
    }
    return base | overrides


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)

    def load(self, config, name="providers.json"):
        path = self.dir / name
        write_text(path, config if isinstance(config, str) else json.dumps(config))
        return vault_schema.load_config(path)

    def load_providers(self, providers, **top):
        return self.load({"providers": providers} | top)


class ConfigPathTests(ConfigTestCase):
    def test_missing_config_names_example_file(self):
        with self.assertRaises(ValueError) as caught:
            vault_schema.load_config(self.dir / "absent.json")
        message = str(caught.exception)
        self.assertIn("providers.example.json", message)
        self.assertNotIn("\n", message)

    def test_missing_config_from_env_names_example_file(self):
        with patch.dict(os.environ, {"AI_STACK_CONFIG": str(self.dir / "nope.json")}):
            with self.assertRaises(ValueError) as caught:
                vault_schema.load_config()
        self.assertIn("providers.example.json", str(caught.exception))
        self.assertIn("nope.json", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_directory_instead_of_file_is_a_clear_error(self):
        with self.assertRaises(ValueError) as caught:
            vault_schema.load_config(self.dir)
        self.assertIn("providers.example.json", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_env_override(self):
        path = self.dir / "elsewhere.json"
        write_text(path, json.dumps({"machine_id": "from-env", "providers": {}}))
        with patch.dict(os.environ, {"AI_STACK_CONFIG": str(path)}):
            self.assertEqual(vault_schema.load_config()["machine_id"], "from-env")

    def test_explicit_path_beats_env(self):
        env_path = self.dir / "env.json"
        arg_path = self.dir / "arg.json"
        write_text(env_path, json.dumps({"machine_id": "env", "providers": {}}))
        write_text(arg_path, json.dumps({"machine_id": "arg", "providers": {}}))
        with patch.dict(os.environ, {"AI_STACK_CONFIG": str(env_path)}):
            self.assertEqual(vault_schema.load_config(arg_path)["machine_id"], "arg")

    def test_default_path_is_repo_config_providers_json(self):
        with patch.dict(os.environ):
            os.environ.pop("AI_STACK_CONFIG", None)
            self.assertEqual(vault_schema.default_config_path(), REPO / "config" / "providers.json")
        with patch.dict(os.environ, {"AI_STACK_CONFIG": ""}):
            self.assertEqual(vault_schema.default_config_path(), REPO / "config" / "providers.json")

    def test_loads_from_a_path_with_spaces_and_non_ascii(self):
        odd = self.dir / "my repo é ü" / "config"
        path = odd / "providers.json"
        write_text(path, json.dumps({"providers": {"claude": provider()}}))
        self.assertEqual(vault_schema.load_config(path)["providers"]["claude"]["family"], "claude")

    def test_loads_from_any_current_directory(self):
        path = self.dir / "providers.json"
        write_text(path, json.dumps({"providers": {"claude": provider()}}))
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        original = os.getcwd()
        self.addCleanup(os.chdir, original)
        os.chdir(elsewhere.name)
        self.assertIn("claude", vault_schema.load_config(path)["providers"])

    def test_bom_and_crlf_are_accepted(self):
        text = "\ufeff" + json.dumps({"providers": {"claude": provider()}}, indent=2).replace("\n", "\r\n")
        path = self.dir / "crlf.json"
        path.write_bytes(text.encode("utf-8"))
        self.assertIn("claude", vault_schema.load_config(path)["providers"])

    def test_malformed_json_is_a_one_line_value_error(self):
        for text in ("{not json", "", "[]", '"text"', '{"providers": {"a": NaN}}'):
            with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                self.load(text)
            self.assertNotIn("\n", str(caught.exception))
            self.assertIn("providers.json", str(caught.exception))
            self.assertIn("providers.example.json", str(caught.exception))

    def test_every_validation_error_names_the_example_file_on_one_line(self):
        bad_configs = (
            {"providers": {"a": {"family": "nope"}}},
            {"providers": []},
            {"schema_version": 7, "providers": {}},
            {"providers": {"a": provider(failover_to="ghost")}},
            {"providers": {"a": provider(exhausted_until="9999-12-31T23:59:59-05:00")}},
            [],
        )
        for config in bad_configs:
            with self.subTest(config=config), self.assertRaises(ValueError) as caught:
                self.load(config)
            self.assertIn("providers.example.json", str(caught.exception))
            self.assertNotIn("\n", str(caught.exception))

    def test_non_object_config_names_the_example_file(self):
        for text in ("[]", "3", "null", '"x"'):
            with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                self.load(text)
            self.assertIn("must be a JSON object", str(caught.exception))
            self.assertIn("providers.example.json", str(caught.exception))

    def test_invalid_utf8_names_the_example_file(self):
        path = self.dir / "bad-bytes.json"
        path.write_bytes(b'{"machine_id": "\xff\xfe"}')
        with self.assertRaises(ValueError) as caught:
            vault_schema.load_config(path)
        self.assertIn("providers.example.json", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_deeply_nested_json_is_a_value_error_not_a_traceback(self):
        with self.assertRaises(ValueError) as caught:
            self.load("[" * 200000)
        self.assertIn("providers.example.json", str(caught.exception))

    def test_duplicate_json_keys_are_rejected(self):
        text = '{"providers": {"a": {"family": "claude"}, "a": {"family": "codex"}}}'
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            self.load(text)
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            self.load('{"machine_id": "x", "machine_id": "y", "providers": {}}')

    def test_timestamp_overflow_in_a_config_is_a_value_error(self):
        for stamp in ("9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(ValueError, r"providers\.a\.exhausted_until"):
                self.load({"providers": {"a": provider(exhausted_until=stamp)}})

    def test_source_has_no_invisible_bom_literal(self):
        self.assertNotIn(b"\xef\xbb\xbf", (SCRIPTS / "vault_schema.py").read_bytes())

    def test_example_config_loads_and_has_three_placeholder_roles(self):
        config = vault_schema.load_config(REPO / "config" / "providers.example.json")
        self.assertEqual(set(config["providers"]), {"claude", "codex", "gemini"})
        self.assertEqual({p["family"] for p in config["providers"].values()}, {"claude", "codex", "gemini"})
        for role, entry in config["providers"].items():
            with self.subTest(role=role):
                self.assertTrue(entry["expected_models"])
                self.assertTrue(all("example" in model or "placeholder" in model
                                    for model in entry["expected_models"]))


class DefaultsAndTopLevelTests(ConfigTestCase):
    def test_defaults_applied(self):
        config = self.load({"providers": {"claude": {"family": "claude"}}})
        self.assertEqual(config["schema_version"], 1)
        self.assertEqual(config["machine_id"], "local")
        self.assertEqual(config["default_threshold_pct"], 75)
        self.assertEqual(config["stale_quota_hours"], 6)
        self.assertEqual(config["cooldown_hours"], 2)
        entry = config["providers"]["claude"]
        self.assertEqual(entry["instance_id"], "claude")
        self.assertEqual(entry["quota_policy"], "strict")
        self.assertEqual(entry["effort_key"], "effort")
        self.assertEqual(entry["expected_models"], [])
        for optional in ("threshold_pct", "quota_used_pct", "quota_updated_at", "exhausted_until", "failover_to"):
            self.assertNotIn(optional, entry)

    def test_supplied_values_override_defaults(self):
        config = self.load({"schema_version": 1, "machine_id": "box-1", "default_threshold_pct": 60,
                            "stale_quota_hours": 12, "cooldown_hours": 0.5, "providers": {}})
        self.assertEqual(
            (config["machine_id"], config["default_threshold_pct"], config["stale_quota_hours"],
             config["cooldown_hours"]), ("box-1", 60, 12, 0.5))

    def test_no_default_roles_are_invented(self):
        self.assertEqual(self.load({})["providers"], {})
        self.assertEqual(self.load({"providers": {"only-one": provider()}})["providers"].keys(), {"only-one"})

    def test_unknown_keys_are_preserved(self):
        config = self.load({"future": {"x": 1}, "providers": {"claude": provider(future_setting={"v": 100})}})
        self.assertEqual(config["future"], {"x": 1})
        self.assertEqual(config["providers"]["claude"]["future_setting"], {"v": 100})

    def test_rejects_bad_top_level_fields(self):
        for field, value in (("schema_version", 2), ("schema_version", "1"), ("schema_version", True),
                             ("machine_id", ""), ("machine_id", 5), ("providers", []), ("providers", "x")):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                self.load({field: value})

    def test_threshold_bounds(self):
        for field in ("default_threshold_pct",):
            for value in (-1, 101, "75", True, None, float("nan"), float("inf")):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        self.load({field: value, "providers": {}})
            for value in (0, 100, 74.5):
                self.assertEqual(self.load({field: value, "providers": {}})[field], value)
        for field in ("stale_quota_hours", "cooldown_hours"):
            for value in (-0.1, "2", True, None, float("inf")):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    self.load({field: value, "providers": {}})
            self.assertEqual(self.load({field: 0, "providers": {}})[field], 0)

    def test_provider_threshold_bounds(self):
        for value in (-1, 101, "100", True, float("nan"), float("inf"), None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r"providers\.codex\.threshold_pct"):
                self.load_providers({"codex": provider(family="codex", threshold_pct=value)})
        for value in (0, 100, 62.5):
            config = self.load_providers({"codex": provider(family="codex", threshold_pct=value)})
            self.assertEqual(config["providers"]["codex"]["threshold_pct"], value)


class ProviderValidationTests(ConfigTestCase):
    def test_rejects_unknown_family(self):
        for family in ("vendor-x", "Claude", "", None, 3, "claude "):
            with self.subTest(family=family), self.assertRaisesRegex(ValueError, r"providers\.a\.family"):
                self.load_providers({"a": provider(family=family)})

    def test_accepts_every_documented_family(self):
        for family in ("claude", "codex", "gemini", "other"):
            config = self.load_providers({"a": provider(family=family)})
            self.assertEqual(config["providers"]["a"]["family"], family)

    def test_family_is_required(self):
        entry = provider()
        del entry["family"]
        with self.assertRaisesRegex(ValueError, r"providers\.a\.family"):
            self.load_providers({"a": entry})

    def test_rejects_unsafe_role_ids(self):
        for role in ("has space", "../up", "-lead", "a/b", "", "é"):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "role"):
                self.load_providers({role: provider()})

    def test_rejects_roles_that_collide_ignoring_case(self):
        with self.assertRaisesRegex(ValueError, "duplicate role"):
            self.load_providers({"Alpha": provider(instance_id="i1"), "alpha": provider(instance_id="i2")})

    def test_rejects_bad_provider_objects_and_fields(self):
        with self.assertRaisesRegex(ValueError, r"providers\.a must be a JSON object"):
            self.load_providers({"a": "claude"})
        cases = (
            ("instance_id", "bad id"), ("instance_id", ""), ("instance_id", 4),
            ("quota_policy", "lenient"), ("quota_policy", None),
            ("effort_key", 3), ("effort_key", None),
            ("expected_models", "model"), ("expected_models", [""]), ("expected_models", [1]),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, rf"providers\.a\.{field}"):
                self.load_providers({"a": provider(**{field: value})})

    def test_accepts_both_quota_policies(self):
        for policy in ("strict", "unmetered_ready"):
            self.assertEqual(self.load_providers({"a": provider(quota_policy=policy)})
                             ["providers"]["a"]["quota_policy"], policy)

    def test_rejects_duplicate_instance_ids_ignoring_case(self):
        with self.assertRaisesRegex(ValueError, "duplicate provider instance_id"):
            self.load_providers({"a": provider(instance_id="Same"), "b": provider(instance_id="same")})

    def test_rejects_instance_id_that_shadows_another_role(self):
        with self.assertRaisesRegex(ValueError, "instance_id"):
            self.load_providers({"a": provider(instance_id="b"), "b": provider(instance_id="b-real")})
        # A role may reuse its own name as the instance id.
        self.load_providers({"a": provider(instance_id="a")})

    def test_quota_used_pct_bounds(self):
        for value in (-1, 100.5, "50", True, float("nan")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r"providers\.a\.quota_used_pct"):
                self.load_providers({"a": provider(quota_used_pct=value)})
        for value in (0, 100, 33.3, None):
            self.assertEqual(self.load_providers({"a": provider(quota_used_pct=value)})
                             ["providers"]["a"]["quota_used_pct"], value)

    def test_timestamp_fields_require_timezone_aware_iso(self):
        for field in ("quota_updated_at", "exhausted_until"):
            for value in ("2026-11-27T19:30:00", "yesterday", 5, True, "", "2026-13-01T00:00:00Z",
                          "2026-11-27", "2026-11-27T19:30:00+25:00"):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, rf"providers\.a\.{field}"):
                        self.load_providers({"a": provider(**{field: value})})
            for value in ("2026-11-27T19:30:00Z", "2026-11-27T19:30:00+00:00", "2026-11-27T21:30:00.5+02:00",
                          "2026-11-27T19:30:00.123456789Z", None):
                with self.subTest(field=field, accepted=value):
                    entry = self.load_providers({"a": provider(**{field: value})})["providers"]["a"]
                    self.assertEqual(entry[field], value)

    def test_rejects_non_finite_json_constants_anywhere(self):
        with self.assertRaisesRegex(ValueError, "non-finite JSON number"):
            self.load('{"providers": {"a": {"family": "claude", "future": Infinity}}}')


class FailoverTests(ConfigTestCase):
    def test_accepts_a_valid_chain(self):
        config = self.load_providers({
            "a": provider(instance_id="i1", failover_to="b"),
            "b": provider(instance_id="i2", failover_to="c"),
            "c": provider(instance_id="i3"),
        })
        self.assertEqual(config["providers"]["a"]["failover_to"], "b")

    def test_rejects_failover_cycle_and_unknown_target(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.load_providers({"a": provider(instance_id="i1", failover_to="b"),
                                 "b": provider(instance_id="i2", failover_to="a")})
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.load_providers({"a": provider(instance_id="i1", failover_to="b"),
                                 "b": provider(instance_id="i2", failover_to="c"),
                                 "c": provider(instance_id="i3", failover_to="a")})
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.load_providers({"a": provider(failover_to="a")})
        with self.assertRaisesRegex(ValueError, r"providers\.a\.failover_to.*ghost"):
            self.load_providers({"a": provider(failover_to="ghost")})

    def test_cycle_not_reachable_from_start_is_still_found(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.load_providers({"a": provider(instance_id="i1", failover_to="b"),
                                 "b": provider(instance_id="i2", failover_to="c"),
                                 "c": provider(instance_id="i3", failover_to="b")})

    def test_rejects_non_string_failover_target(self):
        for value in (3, "", ["b"]):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r"providers\.a\.failover_to"):
                self.load_providers({"a": provider(instance_id="i1", failover_to=value),
                                     "b": provider(instance_id="i2")})

    def test_null_failover_means_no_failover(self):
        config = self.load_providers({"a": provider(instance_id="i1", failover_to=None),
                                      "b": provider(instance_id="i2", failover_to="a")})
        self.assertIsNone(config["providers"]["a"]["failover_to"])


class ResolveTests(ConfigTestCase):
    def test_resolves_role_or_instance_case_insensitively(self):
        config = self.load_providers({
            "primary": provider(instance_id="Slot-Two"),
            "backup": provider(instance_id="slot-one"),
        })
        role, instance, entry = vault_schema.resolve_role_or_provider(config, "slot-two")
        self.assertEqual((role, instance), ("primary", "Slot-Two"))
        self.assertIs(entry, config["providers"]["primary"])
        self.assertEqual(vault_schema.resolve_role_or_provider(config, "  BACKUP ")[:2], ("backup", "slot-one"))

    def test_unknown_name_is_a_value_error(self):
        config = self.load_providers({"a": provider()})
        for value in ("missing", "", "  ", None, 3):
            with self.subTest(value=value), self.assertRaises(ValueError):
                vault_schema.resolve_role_or_provider(config, value)

    def test_mixed_case_role_key_resolves_by_role_name(self):
        config = self.load_providers({"MixedCase": provider(instance_id="inst-x")})
        self.assertEqual(vault_schema.resolve_role_or_provider(config, "mixedcase")[:2],
                         ("MixedCase", "inst-x"))


class AnchorAndCapTests(unittest.TestCase):
    def test_required_anchors_are_the_generic_set(self):
        self.assertEqual(vault_schema.REQUIRED_ANCHORS, [
            "R-CLAIM-01", "R-CLAIM-02", "R-CLAIM-03", "R-CLAIM-04",
            "R-REVIEW-01", "R-REVIEW-02", "R-REVIEW-03", "R-REVIEW-04",
            "R-SECRET-01", "R-RESEARCH-01", "R-MODEL-01", "R-CONT-01", "R-CONT-02", "R-LIVE-01",
        ])

    def test_byte_caps(self):
        self.assertEqual(vault_schema.BYTE_CAPS, {
            "global_pointer": 2048, "agents_md": 5120, "child_rules_md": 3072,
            "hot_md": 2048, "learnings_md": 4096, "living_note_warn": 25600,
        })



class HelperTests(unittest.TestCase):
    def test_is_bounded_number(self):
        self.assertTrue(vault_schema.is_bounded_number(0, 0, 100))
        self.assertTrue(vault_schema.is_bounded_number(100.0, 0, 100))
        self.assertTrue(vault_schema.is_bounded_number(5, 0, float("inf")))
        for value in (True, False, None, "5", float("nan"), float("inf"), -0.1, 100.1):
            with self.subTest(value=value):
                self.assertFalse(vault_schema.is_bounded_number(value, 0, 100))

    def test_is_task_class_list(self):
        self.assertTrue(vault_schema.is_task_class_list(["small", "deep-dive"]))
        for value in ([], "small", ["Small"], ["a b"], [1], None, ["ok", ""]):
            with self.subTest(value=value):
                self.assertFalse(vault_schema.is_task_class_list(value))

    def test_is_redirect_detects_windows_reparse_point_attributes(self):
        # Portable: simulates what os.lstat reports on Windows, so it needs no privileges and runs everywhere.
        def fake_lstat(mode, attributes=None):
            fields = {"st_mode": mode}
            if attributes is not None:
                fields["st_file_attributes"] = attributes
            return SimpleNamespace(**fields)

        directory = stat.S_IFDIR | 0o755
        cases = (  # 0x10 = FILE_ATTRIBUTE_DIRECTORY, 0x400 = FILE_ATTRIBUTE_REPARSE_POINT
            ("junction", fake_lstat(directory, 0x10 | 0x400), True),
            ("reparse point", fake_lstat(directory, 0x400), True),
            ("plain directory", fake_lstat(directory, 0x10), False),
            ("posix directory (no attributes)", fake_lstat(directory), False),
            ("symlink", fake_lstat(stat.S_IFLNK | 0o777, 0), True),
        )
        for name, result, expected in cases:
            with self.subTest(case=name), patch.object(vault_schema.os, "lstat", return_value=result):
                self.assertIs(vault_schema.is_redirect(Path("anything")), expected)

    def test_is_redirect_plain_and_missing_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            plain = Path(temp) / "plain.txt"
            plain.write_text("x", encoding="utf-8")
            self.assertFalse(vault_schema.is_redirect(plain))
            self.assertFalse(vault_schema.is_redirect(Path(temp)))
            self.assertFalse(vault_schema.is_redirect(Path(temp) / "missing"))
            self.assertFalse(vault_schema.is_redirect(plain / "child"))

    def test_is_redirect_real_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            plain = Path(temp) / "plain.txt"
            plain.write_text("x", encoding="utf-8")
            link = Path(temp) / "link.txt"
            try:
                link.symlink_to(plain)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"cannot create symlinks here: {exc}")
            self.assertTrue(vault_schema.is_redirect(link))

    def test_parse_utc_timestamp_normalises_to_utc(self):
        parsed = vault_schema.parse_utc_timestamp("2026-11-27T21:30:00.5+02:00")
        self.assertEqual(parsed, datetime(2026, 11, 27, 19, 30, 0, 500000, tzinfo=timezone.utc))
        self.assertEqual(parsed.utcoffset(), timedelta(0))
        self.assertEqual(vault_schema.parse_utc_timestamp("2026-11-27T19:30:00Z"),
                         datetime(2026, 11, 27, 19, 30, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            vault_schema.parse_utc_timestamp("2026-11-27T19:30:00")

    def test_parse_utc_timestamp_overflow_is_a_value_error(self):
        for stamp in ("9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                vault_schema.parse_utc_timestamp(stamp)
        # A boundary value that still fits is accepted.
        self.assertEqual(vault_schema.parse_utc_timestamp("9999-12-31T23:59:59Z").year, 9999)


class FrontmatterTests(unittest.TestCase):
    def test_frontmatter_supported_scalars_lists_and_bom(self):
        data, body, errors = vault_schema.parse_frontmatter(
            "\ufeff---\nname: \"Café #1\\nline\" # inline comment\n"
            "owner: 'It''s # notes'\ndate: 2026-11-27\n"
            "list: [true, false, null, ~, -3, 1.5e2, 'a,b', \"x#y\"]\n"
            "tags:\n  - routing/model # comment\n  - \"work\"\n---\n# Body\n"
        )
        self.assertEqual(errors, [])
        self.assertEqual(body, "# Body\n")
        self.assertEqual(data, {
            "name": "Café #1\nline", "owner": "It's # notes", "date": "2026-11-27",
            "list": [True, False, None, None, -3, 150.0, "a,b", "x#y"],
            "tags": ["routing/model", "work"],
        })

    def test_frontmatter_reports_invalid_lines_and_unsupported_yaml(self):
        examples = (
            "map:\n  nested: value", "map: {child: value}", "bogus",
            "a: [1,,2]", "a: [1, [2]]", "a: \"missing", "a: - list item",
            "a: .inf", "a: NaN", "a: 1e999", "a: x\na: y", "a:\n  - x: y",
            "a: value\n  - unexpected", "a: &alias thing", "a: |\n  line",
            "a:no-space", "a: [extra-bracket]]",
        )
        for example in examples:
            with self.subTest(example=example):
                _, _, errors = vault_schema.parse_frontmatter(f"---\n{example}\n---\n", "sample.md")
                self.assertTrue(errors)
                self.assertTrue(all("sample.md:" in error for error in errors))

    def test_frontmatter_requires_both_delimiters(self):
        for invalid in ("# body", "prefix\n---\nx: 3\n---", "---\nx: 3", "--- \nx: 3\n---"):
            with self.subTest(invalid=invalid):
                self.assertTrue(vault_schema.parse_frontmatter(invalid)[2])

    def test_frontmatter_quoted_block_items_and_plain_hashes(self):
        data, _, errors = vault_schema.parse_frontmatter(
            '---\na:\n  - "a # b"\n  - \'c # d\' # comment\n'
            'url: https://example.org/path#part # comment\nunicode: "a\u2028b"\n---\n'
        )
        self.assertEqual(errors, [])
        self.assertEqual(data, {"a": ["a # b", "c # d"], "url": "https://example.org/path#part",
                                "unicode": "a\u2028b"})

    def test_frontmatter_crlf_and_bom_parse_like_lf(self):
        lf = "---\nname: Sample\ntags:\n  - one\n  - two\nflag: true\n---\n# Title\n\nBody line\n"
        expected_data, expected_body, expected_errors = vault_schema.parse_frontmatter(lf)
        self.assertEqual(expected_errors, [])
        for variant in (lf.replace("\n", "\r\n"), "\ufeff" + lf, "\ufeff" + lf.replace("\n", "\r\n")):
            with self.subTest(variant=repr(variant[:12])):
                data, body, errors = vault_schema.parse_frontmatter(variant)
                self.assertEqual((data, errors), (expected_data, []))
                self.assertEqual(body.replace("\r\n", "\n"), expected_body)

    def test_extra_options_requires_an_object(self):
        self.assertEqual(vault_schema.parse_extra_options(None), {})
        self.assertEqual(vault_schema.parse_extra_options("  "), {})
        self.assertEqual(vault_schema.parse_extra_options('{"allow_all": true}'), {"allow_all": True})
        self.assertEqual(vault_schema.parse_extra_options({"mode": "agent"}), {"mode": "agent"})
        for invalid in ("[]", "true", "{oops}", '{"foo": NaN}', '{"foo": 1e999}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                vault_schema.parse_extra_options(invalid)


if __name__ == "__main__":
    unittest.main()

import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import config

SCRIPT = Path(config.__file__).resolve()

DEFAULTS = {
    "version": 1,
    "mode": "dry-run",
    "trigger": {
        "branches": ["main", "release/**", "releases/**"],
        "conventional_types": ["fix", "revert"],
        "bug_labels": ["bug", "regression"],
        "linked_issue_labels": ["bug"],
        "branch_prefixes": ["fix/", "hotfix/", "bugfix/"],
        "title_keywords": [],
        "skip_scopes": ["deps", "release"],
        "skip_authors": ["dependabot[bot]", "renovate[bot]"],
        "ignore_paths": ["docs/**", "**/*.md", "CHANGELOG*"],
        "skip_label": "no-postmortem",
    },
    "context": {"files": ["AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md"]},
    "verification": {"checks": [], "ci_workflows": []},
    "prevention": {"prefer": ["type", "lint", "test"]},
    "proposals": {
        "promote_labels": ["postmortem", "prevention"],
        "max_open_proposals": 5,
        "assignee": ["rotation", "author", "merger"],
        "approvers": {"associations": ["OWNER", "MEMBER"], "min_permission": "write", "rotation": []},
        "remind_after_days": 14,
        "expire_after_days": 21,
        "annotate_recurrences": True,
        "comment_on_no_lesson": False,
    },
    "format": {"vale_config": ".vale/issue.ini", "fail_on": "warning", "rewrite_attempts": 1},
    "budget": {
        "model": "claude-opus-5-5",
        "effort": "high",
        "max_runs_per_day": 10,
        "max_turns": 40,
        "timeout_minutes": 20,
    },
}


def from_yaml(text):
    return config.validate(config.parse_yaml(textwrap.dedent(text)))


def error_paths(text):
    with unittest.TestCase().assertRaises(config.ConfigError) as caught:
        from_yaml(text)
    return [path for path, _ in caught.exception.errors]


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, text):
        path = self.dir / "postmortem.yml"
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        return path


class MissingConfig(TempDirTest):
    def test_missing_file_yields_every_default_in_dry_run(self):
        loaded = config.load(self.dir / "absent.yml")
        self.assertEqual(loaded, DEFAULTS)
        self.assertEqual(loaded["mode"], "dry-run")

    def test_empty_file_yields_every_default(self):
        self.assertEqual(config.load(self.write("")), DEFAULTS)
        self.assertEqual(config.load(self.write("# nothing set yet\n")), DEFAULTS)
        for text in ("null\n", "~\n", "!!null ''\n", "---\n"):
            self.assertEqual(config.load(self.write(text)), DEFAULTS, text)

    def test_schema_defaults_are_themselves_valid(self):
        self.assertEqual(config.validate(DEFAULTS), DEFAULTS)


class Merging(unittest.TestCase):
    def test_a_set_key_replaces_only_its_own_default(self):
        loaded = from_yaml("""
            mode: live
            proposals:
              max_open_proposals: 3
              approvers:
                rotation: [octo-one, octo-two]
            """)
        self.assertEqual(loaded["mode"], "live")
        self.assertEqual(loaded["proposals"]["max_open_proposals"], 3)
        self.assertEqual(loaded["proposals"]["approvers"],
                         {"associations": ["OWNER", "MEMBER"], "min_permission": "write",
                          "rotation": ["octo-one", "octo-two"]})
        self.assertEqual(loaded["proposals"]["remind_after_days"], 14)
        self.assertEqual(loaded["trigger"], DEFAULTS["trigger"])

    def test_a_set_list_replaces_the_default_list(self):
        loaded = from_yaml("trigger: {branches: [develop]}")
        self.assertEqual(loaded["trigger"]["branches"], ["develop"])

    def test_list_item_defaults_are_filled(self):
        loaded = from_yaml("""
            verification:
              checks:
                - {name: unit, command: make test}
            """)
        self.assertEqual(loaded["verification"]["checks"],
                         [{"name": "unit", "command": "make test", "config": []}])


class BranchGlobs(unittest.TestCase):
    def test_default_branches(self):
        defaults = config.validate({})
        for branch in ("main", "release/9.1", "releases/9.x/hotfix"):
            self.assertTrue(config.branch_matches(branch, defaults), branch)
        for branch in ("feature/release-notes", "release", "mainline", "fix/main"):
            self.assertFalse(config.branch_matches(branch, defaults), branch)

    def test_single_star_stops_at_slash(self):
        self.assertTrue(config.matches("release/9.1", ["release/*"]))
        self.assertFalse(config.matches("release/9.1/rc", ["release/*"]))
        self.assertTrue(config.matches("release/9.1/rc", ["release/**"]))

    def test_double_star_slash_also_matches_the_top_level(self):
        self.assertTrue(config.matches("README.md", ["**/*.md"]))
        self.assertTrue(config.matches("docs/guide/intro.md", ["**/*.md"]))
        self.assertFalse(config.matches("README.mdx", ["**/*.md"]))

    def test_question_plus_and_classes(self):
        self.assertTrue(config.matches("v1", ["vv?[0-9]+"]))
        self.assertTrue(config.matches("vv123", ["vv?[0-9]+"]))
        self.assertFalse(config.matches("v", ["vv?[0-9]+"]))
        self.assertTrue(config.matches("a*b", ["a\\*b"]))
        self.assertFalse(config.matches("axb", ["a\\*b"]))

    def test_dot_is_literal(self):
        self.assertFalse(config.matches("release/9x1", ["release/9.1"]))

    def test_the_last_matching_pattern_decides(self):
        patterns = ["release/**", "!release/**-alpha", "release/9.0-alpha"]
        self.assertTrue(config.matches("release/9.1", patterns))
        self.assertFalse(config.matches("release/9.1-alpha", patterns))
        self.assertTrue(config.matches("release/9.0-alpha", patterns))

    def test_bad_glob_fails_with_its_path(self):
        self.assertEqual(error_paths("trigger: {branches: [main, 'release/[9']}"),
                         ["trigger.branches[1]"])
        self.assertEqual(error_paths("trigger: {ignore_paths: ['+docs']}"),
                         ["trigger.ignore_paths[0]"])

    def test_reversed_range_fails_with_its_path(self):
        self.assertEqual(error_paths("trigger: {branches: [main, 'release/[9-0]']}"),
                         ["trigger.branches[1]"])
        self.assertEqual(error_paths("trigger: {ignore_paths: ['docs/[z-a]*']}"),
                         ["trigger.ignore_paths[0]"])
        with self.assertRaises(config.ConfigError) as caught:
            config.matches("main", ["main", "[z-a]"], "trigger.branches")
        self.assertEqual([p for p, _ in caught.exception.errors], ["trigger.branches[1]"])

    def test_only_negated_branches_fail(self):
        self.assertEqual(error_paths("trigger: {branches: ['!main']}"), ["trigger.branches"])


class UnknownKeys(unittest.TestCase):
    def test_unknown_key_fails_with_its_dotted_path(self):
        self.assertEqual(error_paths("proposals: {max_open_proposal: 3}"),
                         ["proposals.max_open_proposal"])

    def test_unknown_keys_at_every_level(self):
        paths = error_paths("""
            modes: live
            budget: {modle: x}
            proposals:
              approvers: {min_permissions: admin}
            verification:
              checks:
                - {name: unit, command: make test, args: [-v]}
            """)
        self.assertEqual(sorted(paths), sorted([
            "modes", "budget.modle", "proposals.approvers.min_permissions",
            "verification.checks[0].args",
        ]))

    def test_unquoted_on_as_a_key_is_reported(self):
        self.assertEqual(error_paths("on: push"), ["True"])


class WrongValues(unittest.TestCase):
    def assertFailsAt(self, text, path, fragment):
        with self.assertRaises(config.ConfigError) as caught:
            from_yaml(text)
        self.assertEqual([p for p, _ in caught.exception.errors], [path])
        self.assertIn(fragment, caught.exception.errors[0][1])

    def test_mode_on_is_a_boolean_not_a_mode(self):
        self.assertFailsAt("mode: on", "mode", "quote the value")

    def test_mode_outside_its_enum(self):
        self.assertFailsAt("mode: dryrun", "mode", '"dry-run", "live"')

    def test_expire_must_follow_remind(self):
        self.assertFailsAt("proposals: {remind_after_days: 14, expire_after_days: 14}",
                           "proposals.expire_after_days", "greater than proposals.remind_after_days")
        self.assertFailsAt("proposals: {expire_after_days: 10}",
                           "proposals.expire_after_days", "(14)")
        self.assertFailsAt("proposals: {remind_after_days: 30}",
                           "proposals.expire_after_days", "(30)")

    def test_rewrite_attempts_at_most_one(self):
        self.assertFailsAt("format: {rewrite_attempts: 2}", "format.rewrite_attempts", "at most 1")
        self.assertEqual(from_yaml("format: {rewrite_attempts: 0}")["format"]["rewrite_attempts"], 0)

    def test_type_mismatches(self):
        self.assertFailsAt("budget: {max_turns: '40'}", "budget.max_turns", "expected integer")
        self.assertFailsAt("budget: {max_turns: 40.5}", "budget.max_turns", "expected integer")
        self.assertFailsAt("budget: {max_turns: true}", "budget.max_turns", "expected integer")
        self.assertFailsAt("proposals: {annotate_recurrences: 'yes'}",
                           "proposals.annotate_recurrences", "expected boolean")
        self.assertFailsAt("trigger: {branches: main}", "trigger.branches", "expected array")
        self.assertFailsAt("trigger: {bug_labels: [bug, 7]}", "trigger.bug_labels[1]", "expected string")
        self.assertFailsAt("budget: null", "budget", "expected object")

    def test_out_of_range_and_enum_items(self):
        self.assertFailsAt("budget: {timeout_minutes: 0}", "budget.timeout_minutes", "at least 1")
        self.assertFailsAt("budget: {timeout_minutes: 361}", "budget.timeout_minutes", "at most 360")
        self.assertFailsAt("version: 2", "version", "must be one of 1")
        self.assertFailsAt("prevention: {prefer: [type, docs]}", "prevention.prefer[1]", "must be one of")
        self.assertFailsAt("proposals: {assignee: []}", "proposals.assignee", "at least 1")
        self.assertFailsAt("trigger: {bug_labels: [bug, bug]}", "trigger.bug_labels[1]", "repeats")
        self.assertFailsAt("trigger: {skip_label: ''}", "trigger.skip_label", "must not be empty")
        self.assertFailsAt("proposals: {approvers: {rotation: ['@octo']}}",
                           "proposals.approvers.rotation[0]", "does not match")
        self.assertFailsAt("verification: {checks: [{name: unit}]}",
                           "verification.checks[0].command", "is required")

    def test_every_problem_is_reported_at_once(self):
        paths = error_paths("""
            mode: on
            format: {rewrite_attempts: 3}
            proposals: {max_open_proposal: 1}
            """)
        self.assertEqual(sorted(paths), ["format.rewrite_attempts", "mode", "proposals.max_open_proposal"])

    def test_top_level_must_be_a_mapping(self):
        self.assertEqual(error_paths("- mode: live"), [config.ROOT])

    def test_duplicate_keys_fail(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.parse_yaml("mode: live\nmode: dry-run\n")
        self.assertIn("line 2: duplicate key 'mode'", str(caught.exception))

    def test_pattern_must_match_the_whole_value(self):
        self.assertFailsAt("trigger:\n  conventional_types:\n    - |\n      fix\n",
                           "trigger.conventional_types[0]", "does not match")
        self.assertFailsAt("proposals: {approvers: {rotation: [\"octo-one\\n\"]}}",
                           "proposals.approvers.rotation[0]", "does not match")

    def test_merge_keys_may_be_overridden(self):
        doc = config.parse_yaml(textwrap.dedent("""
            proposals:
              <<: [&short {remind_after_days: 7, expire_after_days: 10}, {expire_after_days: 12, max_open_proposals: 2}]
              expire_after_days: 30
            budget:
              <<: {max_turns: 10}
              max_turns: 20
            """))
        loaded = config.validate(doc)
        self.assertEqual(loaded["proposals"]["remind_after_days"], 7)
        self.assertEqual(loaded["proposals"]["expire_after_days"], 30)
        self.assertEqual(loaded["proposals"]["max_open_proposals"], 2)
        self.assertEqual(loaded["budget"]["max_turns"], 20)

    def test_duplicate_explicit_key_beside_a_merge_fails(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.parse_yaml("proposals:\n  <<: {max_open_proposals: 2}\n  remind_after_days: 7\n  remind_after_days: 8\n")
        self.assertIn("line 4: duplicate key 'remind_after_days'", str(caught.exception))

    def test_an_anchored_mapping_with_an_override_may_be_merged_again(self):
        doc = config.parse_yaml(textwrap.dedent("""
            x-budget: &budget
              <<: {max_turns: 1}
              max_turns: 2
            budget:
              <<: *budget
            """))
        self.assertEqual(doc["budget"], {"max_turns": 2})

    def test_duplicate_key_inside_a_merge_source_fails(self):
        for text in ("<<: {mode: live, mode: dry-run}\n",
                     "<<: [{budget: {}}, {mode: live, mode: dry-run}]\n"):
            with self.assertRaises(config.ConfigError) as caught:
                config.parse_yaml(text)
            self.assertIn("duplicate key 'mode'", str(caught.exception))

    def test_malformed_yaml_fails(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.parse_yaml("mode: [live\n")
        self.assertEqual(caught.exception.errors[0][0], config.FILE)


class CommandLine(TempDirTest):
    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, check=False)

    def test_prints_the_merged_config_as_json(self):
        result = self.run_script(str(self.write("mode: live\nbudget: {max_turns: 12}\n")))
        self.assertEqual(result.returncode, 0, result.stderr)
        printed = json.loads(result.stdout)
        expected = json.loads(json.dumps(DEFAULTS))
        expected["mode"] = "live"
        expected["budget"]["max_turns"] = 12
        self.assertEqual(printed, expected)

    def test_missing_file_prints_the_defaults(self):
        result = self.run_script(str(self.dir / "absent.yml"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), DEFAULTS)

    def test_invalid_config_exits_nonzero_naming_each_path(self):
        result = self.run_script(str(self.write("proposals: {max_open_proposal: 3}\nmode: on\n")))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("proposals.max_open_proposal: unknown key", result.stderr)
        self.assertIn("mode: expected string", result.stderr)

    def test_wrong_argument_count_is_a_usage_error(self):
        self.assertEqual(self.run_script().returncode, 2)


class Schema(unittest.TestCase):
    def walk(self, node, path="schema"):
        yield path, node
        for key, sub in node.get("properties", {}).items():
            yield from self.walk(sub, f"{path}.{key}")
        if "items" in node:
            yield from self.walk(node["items"], f"{path}[]")

    def test_uses_only_keywords_the_validator_enforces(self):
        for path, node in self.walk(config.load_schema()):
            self.assertLessEqual(set(node), config.SUPPORTED_KEYWORDS, path)

    def test_every_object_rejects_unknown_keys(self):
        for path, node in self.walk(config.load_schema()):
            if node.get("type") == "object":
                self.assertIs(node.get("additionalProperties"), False, path)


if __name__ == "__main__":
    unittest.main()

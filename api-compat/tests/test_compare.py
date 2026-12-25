import json
import re
import sys

from tests.fixture import RepositoryTest


class ExitCodes(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.release("v1.0.0", "get: f()\nlist: ?f()\n")
        self.old = self.commit("get: f()\nlist: ?f()\n")

    def compare_to(self, api, *flags):
        return self.compare("--from", self.old, "--to", self.commit(api), "--baseline", "v1.0.0", *flags)

    def test_breaking_row_fails_only_when_gated_and_unacknowledged(self):
        broken = "list: ?f()\n"
        self.assertEqual(self.compare_to(broken), 0)
        self.assertIn("### Breaking (1)", self.summary.read_text())
        self.assertEqual(self.compare_to(broken, "--fail-on-breaking"), 1)
        self.assertEqual(self.compare_to(broken, "--fail-on-breaking", "--acknowledged"), 0)
        summary = self.summary.read_text()
        self.assertIn("### Breaking (0)", summary)
        self.assertRegex(summary, r"### Acknowledged \(1\)\n\n.*\n.*\n\| <code>get</code>")

    def test_review_and_compatible_rows_never_fail(self):
        self.assertEqual(self.compare_to("get: f()\nlist: ?f(a)\nput: f()\n", "--fail-on-breaking"), 0)
        self.assertEqual(self.rows(), [("list", "changed", "review"), ("put", "added", "compatible")])

    def test_clean_run_lists_what_it_cannot_see(self):
        self.configure(extra='cannot_see = ["Files imported <directly>."]\n')
        self.assertEqual(self.compare_to("get: f()\nlist: ?f()\n"), 0)
        blind_spots = self.summary.read_text().split("### What this check can't see")[1]
        self.assertIn("retries", blind_spots)
        self.assertIn("&#60;directly&#62;", blind_spots)

    def test_tree_that_does_not_compile_leaves_no_clean_report(self):
        self.assertEqual(self.compare_to("get: f()\nlist: ?f()\n"), 0)
        self.assertEqual(self.compare_to("get !\n"), 2)
        summary = self.summary.read_text()
        self.assertIn("couldn't run", summary)
        self.assertIn("new/api.txt&#58; syntax error", summary)
        self.assertNotIn("What this check can't see", summary)
        self.assertFalse(self.json.exists())

    def test_engine_text_cannot_be_a_workflow_command(self):
        self.compare_to("get !\n")
        self.assertIn("forged by the tree", self.log)
        self.assertNotRegex(self.log, re.compile(r"^\s*::", re.MULTILINE))

    def test_engine_output_that_is_not_rows_cannot_pass(self):
        row = {"name": "n", "rule": "r", "class": "breaking", "old": "", "new": "", "detail": ""}
        outputs = {
            "nothing": "",
            "not JSON": "ok",
            "not a list": "{}",
            "missing key": json.dumps([{key: row[key] for key in row if key != "class"}]),
            "unknown key": json.dumps([row | {"extra": ""}]),
            "unknown class": json.dumps([row | {"class": "Breaking"}]),
            "number for text": json.dumps([row | {"old": 1}]),
            "no name": json.dumps([row | {"name": ""}]),
            "position outside the tree": json.dumps([row | {"new_position": {"file": "../a", "line": 1}}]),
            "absolute position": json.dumps([row | {"old_position": {"file": "/a", "line": 1}}]),
            "line zero": json.dumps([row | {"old_position": {"file": "a", "line": 0}}]),
            "true for a line": json.dumps([row | {"old_position": {"file": "a", "line": True}}]),
            "position without a line": json.dumps([row | {"old_position": {"file": "a"}}]),
        }
        for label, output in outputs.items():
            with self.subTest(label):
                self.configure(engine=(sys.executable, "-c", f"print({output!r})"))
                self.assertEqual(self.compare_to(""), 2)
                self.assertRegex(self.log, "engine row|engine's output")
                self.assertNotIn("bug in the driver", self.log)

    def test_engine_that_fails_after_printing_rows_cannot_pass(self):
        self.configure(engine=(sys.executable, "-c", "print('[]'); raise SystemExit(1)"))
        self.assertEqual(self.compare_to(""), 2)

    def test_missing_engine(self):
        self.configure(engine=("scripts/engine.sh",))
        self.assertEqual(self.compare_to(""), 2)
        self.assertIn("can't start the engine", self.log)

    def test_bad_config(self):
        for label, extra in {"unknown key": 'engin = ["x"]\n', "not TOML": "=\n"}.items():
            with self.subTest(label):
                self.configure(extra=extra)
                self.assertEqual(self.compare_to(""), 2)

    def test_bad_arguments(self):
        self.assertEqual(self.compare("--from", self.old), 2)
        for option in ("--line", "--release-version", "--accepted"):
            with self.subTest(option):
                self.assertEqual(self.compare_to("get: f()\nlist: ?f()\n", option, ""), 2)

    def test_unwritable_report(self):
        self.summary = self.directory / "missing/summary.md"
        self.assertEqual(self.compare_to("get: f()\nlist: ?f()\n"), 2)
        self.assertFalse(self.json.exists())

    def test_long_failure_stays_under_githubs_limit(self):
        script = "import sys; sys.exit('first\\n' + ('<' * 290 + '\\n') * 4000 + 'last')"
        self.configure(engine=(sys.executable, "-c", script))
        self.assertEqual(self.compare_to(""), 2)
        summary = self.summary.read_text()
        self.assertLess(len(summary.encode()), 1024 * 1024)
        self.assertIn("first\n", summary)
        self.assertIn("The rest doesn't fit here", summary)
        self.assertIn("last", self.log)


class Baseline(RepositoryTest):
    def test_tags_missing_from_the_clone_come_from_the_publishing_repository(self):
        first = self.release("v1.0.0", "get: f()\n")
        self.release("v1.1.0", "get: f()\nput: f()\n")
        self.assertEqual(self.compare("--from", "v1.0.0", "--to", "v1.1.0", "--baseline", "v1.0.0"), 0)
        self.assertEqual(self.rows(), [("put", "added", "compatible")])
        document = json.loads(self.json.read_text())
        self.assertEqual(document["old"], {"name": "v1.0.0", "commit": first})
        self.assertEqual(self.git("tag"), "")

    def test_published_tag_wins_over_a_local_one(self):
        published = self.release("v1.0.0", "get: f()\n")
        self.commit("")
        self.git("tag", "v1.0.0", "main")
        self.compare("--from", "v1.0.0", "--to", "main", "--baseline", "v1.0.0")
        self.assertEqual(json.loads(self.json.read_text())["baseline"]["commit"], published)
        self.assertEqual(self.rows(), [("get", "removed", "breaking")])

    def test_unpublished_baseline_cannot_run(self):
        self.release("v1.0.0", "get: f()\n")
        self.commit("get: f()\n")
        self.git("tag", "v1.1.0", "main")
        self.assertEqual(self.compare("--from", "main", "--to", "main", "--baseline", "v1.1.0"), 2)
        self.assertIn("has no tag v1.1.0", self.log)

    def test_unknown_revision_cannot_run(self):
        self.release("v1.0.0", "get: f()\n")
        self.assertEqual(self.compare("--from", "nope", "--to", "v1.0.0", "--baseline", "v1.0.0"), 2)

    def test_never_released_name_is_dropped_once_gone_and_for_review_until_then(self):
        self.release("v1.0.0", "get: f()\n")
        old = self.commit("get: f()\nput: f()\nlist: f()\n")
        new = self.commit("get: f()\nlist: f(a)\n")
        self.assertEqual(self.compare("--from", old, "--to", new, "--baseline", "v1.0.0", "--fail-on-breaking"), 0)
        self.assertEqual(self.rows(), [("list", "changed", "review")])
        self.assertIn("1 more row was dropped", self.summary.read_text())

    def test_break_is_kept_when_its_rule_differs_against_the_release(self):
        self.release("v1.0.0", "get: f()\n")
        old = self.commit("get: f(a=1)\n")
        new = self.commit("get: f(a)\n")
        self.assertEqual(self.compare("--from", old, "--to", new, "--baseline", "v1.0.0", "--fail-on-breaking"), 1)
        self.assertEqual(self.rows(), [("get", "now-required", "breaking")])

    def test_break_that_is_compatible_with_the_release_is_for_review(self):
        self.release("v1.0.0", "get: f()\n")
        old = self.commit("get: f(a=1|2)\n")
        new = self.commit("get: f(a=1)\n")
        self.assertEqual(self.compare("--from", old, "--to", new, "--baseline", "v1.0.0", "--fail-on-breaking"), 0)
        self.assertEqual(self.rows(), [("get", "changed", "review")])
        self.assertIn("### Review (1)", self.summary.read_text())

    def test_shallow_and_partial_clones_can_fetch_a_tag_from_their_own_history(self):
        self.release("v1.0.0", {"api.txt": "get: f()\n", "same": "same\n"})
        self.commit({"api.txt": "get: f(a)\n", "same": "same\n"}, self.published)
        self.commit({"api.txt": "get: f(b)\n", "same": "same\n"}, self.published)
        self.git("config", "uploadpack.allowFilter", "true", repository=self.published)
        for option in ("--depth=1", "--depth=2", "--filter=blob:none"):
            with self.subTest(option):
                self.clone = self.directory / option
                url = "https://github.com/acme/widgets.git"
                self.git("clone", "--quiet", "--no-tags", option, url, str(self.clone), repository=self.directory)
                self.configure()
                code = self.compare("--from", "v1.0.0", "--to", "HEAD", "--baseline", "v1.0.0")
                self.assertEqual(code, 0, self.log)
                self.assertEqual(self.rows(), [("get", "changed", "breaking")])

    def test_name_back_at_its_released_declaration_is_dropped(self):
        self.release("v1.0.0", "get: f()\n")
        old = self.commit("get: f(a)\n")
        new = self.commit("get: f()\nput: f()\n")
        self.compare("--from", old, "--to", new, "--baseline", "v1.0.0")
        self.assertEqual(self.rows(), [("put", "added", "compatible")])
        self.assertEqual(json.loads(self.json.read_text())["dropped"], 1)
        self.assertIn("1 more row was dropped, because its name doesn't differ", self.summary.read_text())
        self.assertIn("1 dropped because the name doesn't differ", self.log)


class Report(RepositoryTest):
    def test_two_runs_are_byte_identical(self):
        self.release("v1.0.0", "".join(f"n{i}: f()\n" for i in range(20)))
        new = self.commit("".join(f"n{i}: f(a)\n" for i in range(5, 25)))
        outputs = []
        for _ in range(2):
            self.compare("--from", "v1.0.0", "--to", new, "--baseline", "v1.0.0")
            outputs.append((self.summary.read_bytes(), self.json.read_bytes()))
        self.assertEqual(*outputs)

    def test_names_and_declarations_are_plain_text(self):
        hostile = r"<img src=x> [a](//b) `c` **d** \| e @team #12 www.example.com " + "\u202e"
        self.release("v1.0.0", f"{hostile}: {hostile}\n")
        self.compare("--from", "v1.0.0", "--to", self.commit(""), "--baseline", "v1.0.0")
        self.assertEqual(json.loads(self.json.read_text())["rows"][0]["old"], hostile.rstrip("\n"))
        summary = self.summary.read_text()
        line = next(line for line in summary.splitlines() if "img" in line)
        self.assertEqual(line.count("|"), 6)
        self.assertRegex(line, r"^(\| (<code>[^<]*</code>)? )+\|$")
        cells = line.replace("<code>", "").replace("</code>", "").replace("|", "")
        self.assertNotRegex(re.sub(r"&#\d+;", "", cells), r"[&<>`*\[\]\\@#\u202e]|www\.")
        self.assertIn("&#92;u202e", line)

    def test_report_stays_under_githubs_limit(self):
        self.release("v1.0.0", "".join(f"n{i}: {'<' * 290}\n" for i in range(700)))
        self.compare("--from", "v1.0.0", "--to", self.commit(""), "--baseline", "v1.0.0")
        summary = self.summary.read_text()
        self.assertLess(len(summary.encode()), 1024 * 1024)
        self.assertIn("### Breaking (700)", summary)
        shown = summary.count("\n| <code>n")
        self.assertIn(f"{700 - shown} more rows don't fit here", summary)
        self.assertEqual(len(self.rows()), 700)

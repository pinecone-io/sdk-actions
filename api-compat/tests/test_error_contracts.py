import tempfile
import unittest
from pathlib import Path

from driver import error_contracts
from driver.engine import BREAKING, Row
from driver.errors import CannotRun
from tests.fixture import RepositoryTest

GET = "Client.get [no arguments] :: ArgumentError > WidgetError > Error\n"
LIST = "Client.list [no arguments] :: unguarded\n"
STATUS = "http 404 :: NotFoundError > WidgetError > Error\n"


class Compare(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "errors.txt").write_text(text)
            return error_contracts.load(Path(directory), "errors.txt")

    def rows(self, old, new, removed=()):
        engine_rows = [Row(name, "removed", BREAKING, "declaration", "", "") for name in removed]
        found = error_contracts.compare("errors.txt", self.load(old), self.load(new), engine_rows)
        return [(row.name, row.rule.removeprefix("error-contract/"), row.classification) for row in found]

    def test_changed_line(self):
        cases = {
            "Client.get [no arguments] :: WidgetError > Error\n": "breaking",
            "Client.get [no arguments] :: unguarded\n": "breaking",
            "Client.get [no arguments] :: NewError > ArgumentError > WidgetError > Error\n": "compatible",
        }
        for new, kind in cases.items():
            with self.subTest(new):
                self.assertEqual(self.rows(GET + LIST, new + LIST), [("Client.get [no arguments]", "changed", kind)])

    def test_unguarded_line_can_become_anything(self):
        changed = "Client.list [no arguments] :: ArgumentError\n"
        self.assertEqual(self.rows(LIST, changed), [("Client.list [no arguments]", "changed", "compatible")])
        self.assertEqual(self.rows(LIST, ""), [("Client.list [no arguments]", "removed", "compatible")])

    def test_new_and_unchanged_lines(self):
        self.assertEqual(self.rows(GET, "# note\n\n" + LIST + GET), [("Client.list [no arguments]", "added", "compatible")])

    def test_deleted_line_is_breaking_while_the_method_remains(self):
        expected = [("Client.get [no arguments]", "removed", "breaking")]
        for removed in ([], ["Client.list"], ["Client.get_all"], ["OtherClient"], ["get"], ["Client.get.id"]):
            with self.subTest(removed):
                self.assertEqual(self.rows(GET, "", removed), expected)

    def test_removed_method_covers_its_line(self):
        for removed in ("Client.get", "widgets.Client.get", "Client", "widgets.Client"):
            with self.subTest(removed):
                self.assertEqual(self.rows(GET, "", [removed]), [])
        overload = "Client.get(a.b.Id) [null arguments] :: Error\n"
        self.assertEqual(self.rows(overload, "", ["Client.get(a.b.Id)"]), [])
        self.assertEqual(len(self.rows(overload, "", ["Client.get(a.b.Name)"])), 1)

    def test_deleted_line_that_names_no_method_is_always_breaking(self):
        self.assertEqual(self.rows(STATUS, "", ["Client.get"]), [("http 404", "removed", "breaking")])
        self.assertEqual(self.rows("timeout :: Error\n", "", ["Client.timeout"]), [("timeout", "removed", "breaking")])

    def test_unreadable_line_cannot_run(self):
        for text in ("Client.get\n", "Client.get :: \n", " :: Error\n", "Client.get :: A >  > B\n", GET + GET):
            with self.subTest(text), self.assertRaises(CannotRun):
                self.load(text)


class Report(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.configure(extra='error_contracts = "errors.txt"\n')

    def compare_files(self, old, new, *flags):
        old, new = self.commit(old), self.commit(new)
        return self.compare("--from", old, "--to", new, "--baseline", "v1.0.0", "--annotations", *flags)

    def test_error_rows_join_the_others(self):
        api = "Client.get: f()\nClient.list: f()\n"
        old = {"api.txt": api, "errors.txt": GET + STATUS}
        self.release("v1.0.0", old)
        self.assertEqual(self.compare_files(old, {"api.txt": "Client.get: f()\n", "errors.txt": STATUS}, "--fail-on-breaking"), 1)
        self.assertEqual(
            self.rows(),
            [
                ("Client.get [no arguments]", "error-contract/removed", "breaking"),
                ("Client.list", "removed", "breaking"),
            ],
        )
        self.assertIn("::error file=errors.txt,line=1,", self.annotations[0])
        summary = self.summary.read_text()
        self.assertIn("### Breaking (2)", summary)
        self.assertIn("An error that no line of errors.txt records.", summary)

    def test_deleting_the_whole_file_is_breaking(self):
        old = {"api.txt": "Client.get: f()\n", "errors.txt": GET + STATUS}
        self.release("v1.0.0", old)
        self.compare_files(old, {"api.txt": "Client.get: f()\n"})
        self.assertEqual({(rule, kind) for _, rule, kind in self.rows()}, {("error-contract/removed", "breaking")})
        self.assertEqual(len(self.rows()), 2)

    def test_baseline_without_the_file_gives_a_note_and_no_rows(self):
        self.release("v1.0.0", "Client.get: f()\n")
        old = {"api.txt": "Client.get: f()\n", "errors.txt": GET}
        self.assertEqual(self.compare_files(old, "Client.get: f()\n", "--fail-on-breaking"), 0)
        self.assertEqual(self.rows(), [])
        self.assertIn("v1.0.0 has no errors.txt, so", self.summary.read_text())

    def test_path_outside_the_repo_cannot_run(self):
        self.release("v1.0.0", "Client.get: f()\n")
        for path in ("../errors.txt", "/errors.txt", ""):
            with self.subTest(path):
                self.configure(extra=f'error_contracts = "{path}"\n')
                self.assertEqual(self.compare("--from", "v1.0.0", "--to", "v1.0.0", "--baseline", "v1.0.0"), 2)

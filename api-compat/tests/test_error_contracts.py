import tempfile
import unittest
from pathlib import Path

from driver import error_contracts
from driver.engine import BREAKING, COMPATIBLE, REVIEW, Row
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

    def rows(self, old, new, removed=(), kind=BREAKING):
        engine_rows = [Row(name, "removed", kind, "declaration", "", "") for name in removed]
        found = error_contracts.compare("errors.txt", self.load(old), self.load(new), engine_rows)
        return [(row.name, row.rule.removeprefix("error-contract/"), row.classification) for row in found]

    def test_changed_line(self):
        cases = {
            "Client.get [no arguments] :: WidgetError > Error\n": ("lost", "breaking"),
            "Client.get [no arguments] :: unguarded\n": ("lost", "breaking"),
            "Client.get [no arguments] :: NewError > ArgumentError > WidgetError > Error\n": ("changed", "compatible"),
        }
        for new, expected in cases.items():
            with self.subTest(new):
                self.assertEqual(self.rows(GET + LIST, new + LIST), [("Client.get [no arguments]", *expected)])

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

    def test_removed_method_or_holder_covers_its_line(self):
        cases = {
            "Client.get [x]": ("Client.get", "Client"),
            "widgets.Client.get [x]": ("widgets.Client.get", "widgets.Client"),
            "Client.get(a.b.Id) [x]": ("Client.get(a.b.Id)", "Client"),
            "widgets.Store#fetch(List) [null arguments]": ("widgets.Store#fetch(List)", "widgets.Store"),
            "Client.pair(x: [a, b]) [x]": ("Client.pair(x: [a, b])",),
            "NewClient [no key]": ("NewClient",),
        }
        for probe, names in cases.items():
            for removed in names:
                for kind in (BREAKING, REVIEW):
                    with self.subTest(probe, removed=removed, kind=kind):
                        self.assertEqual(self.rows(f"{probe} :: Error\n", "", [removed], kind), [])

    def test_another_removed_name_does_not_cover_a_line(self):
        cases = {
            "Index.query [x]": ("Pinecone.Index",),
            "Client.get [x]": ("widgets.Client.get", "widgets.Client"),
            "Client.get(a.b.Id) [x]": ("Client.get(a.b.Name)", "Client.get(a", "Client.get(a.b"),
            "widgets.Store#fetch(List) [null arguments]": ("widgets.Sto", "widgets.Other", "widgets.Store#fetch"),
            "NewClient [no key]": ("widgets.NewClient",),
        }
        for probe, names in cases.items():
            for removed in names:
                with self.subTest(probe, removed=removed):
                    self.assertEqual(self.rows(f"{probe} :: Error\n", "", [removed]), [(probe, "removed", "breaking")])

    def test_compatible_removal_does_not_cover_a_line(self):
        for removed in ("Client.get", "Client"):
            with self.subTest(removed):
                expected = [("Client.get [no arguments]", "removed", "breaking")]
                self.assertEqual(self.rows(GET, "", [removed], COMPATIBLE), expected)

    def test_deleted_line_that_names_no_method_is_always_breaking(self):
        self.assertEqual(self.rows(STATUS, "", ["Client.get"]), [("http 404", "removed", "breaking")])
        rows = self.rows("timeout [slow server] :: Error\n", "", ["Client.timeout"])
        self.assertEqual(rows, [("timeout [slow server]", "removed", "breaking")])

    def test_byte_order_mark_changes_nothing(self):
        self.assertEqual(self.rows("\ufeff" + GET, GET), [])
        self.assertEqual(self.rows(GET, "\ufeff" + GET), [])

    def test_unreadable_line_cannot_run(self):
        for text in ("Client.get [x]\n", " :: Error\n", ":: Error :: A\n"):
            with self.subTest(text), self.assertRaisesRegex(CannotRun, "write a probe as"):
                self.load(text)
        for contract in ("", "A >  > B", "A > > B", "A > ", "> A", ">", "A :: B"):
            with self.subTest(contract), self.assertRaisesRegex(CannotRun, "write a probe as"):
                self.load(f"Client.get [x] :: {contract}\n")
        with self.assertRaisesRegex(CannotRun, "listed twice"):
            self.load(GET + GET)

    def test_name_an_engine_could_print_cannot_run(self):
        for name in (
            "Client.get",
            "fetch(List, String)",
            "fetch((a, b) => c, d)",
            "Map<K, V>.get",
            "Store<K, V>#put(K, V)",
            "type Client struct",
            "Client.get [404] -",
            "Client.get [ ]",
            "404",
        ):
            with self.subTest(name), self.assertRaisesRegex(CannotRun, "add a situation in square brackets"):
                self.load(f"{name} :: Error\n")
        for name in ("Client.get [no arguments]", "http 404", "Store.put(Map<K, V>) [null arguments]"):
            with self.subTest(name):
                self.assertEqual(list(self.load(f"{name} :: Error\n")), [name])

    def test_name_that_no_accepted_entry_can_spell_cannot_run(self):
        for name in ("Client.get [404 - empty body]", "http 404 -"):
            with self.subTest(name), self.assertRaisesRegex(CannotRun, "accepted-breaks file"):
                self.load(f"{name} :: Error\n")
        self.assertEqual(self.load("  # Client.get [x] :: Error\n"), {})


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

    def test_unusable_probe_name_exits_2(self):
        files = {"api.txt": "Client.get: f()\n", "errors.txt": GET}
        self.release("v1.0.0", files)
        for name in ("Client.get", "Client.get [404 - empty body]"):
            with self.subTest(name):
                self.assertEqual(self.compare_files(files, files | {"errors.txt": f"{name} :: Error\n"}), 2)

    def test_first_version_of_the_file_is_read(self):
        api = {"api.txt": "Client.get: f()\n"}
        self.release("v1.0.0", api)
        self.assertEqual(self.compare_files(api, api | {"errors.txt": GET}), 0)
        self.assertEqual(self.rows(), [])
        self.assertIn("v1.0.0 has no errors.txt, so", self.summary.read_text())
        self.assertEqual(self.compare_files(api, api | {"errors.txt": GET + GET}), 2)
        self.assertIn("listed twice", self.log)

    def test_path_outside_the_repo_cannot_run(self):
        self.release("v1.0.0", "Client.get: f()\n")
        for path in ("../errors.txt", "/errors.txt", ""):
            with self.subTest(path):
                self.configure(extra=f'error_contracts = "{path}"\n')
                self.assertEqual(self.compare("--from", "v1.0.0", "--to", "v1.0.0", "--baseline", "v1.0.0"), 2)

import json
import sys
import unittest

from driver import annotations
from driver.comparison import Comparison, Revision
from driver.engine import BREAKING, Position, Row
from driver.judgment import judge_change
from tests.fixture import RepositoryTest


class Annotations(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.release("v1.0.0", "get: f()\nlist: ?f()\nput: f()\n")
        self.old = self.commit("get: f()\nlist: ?f()\nput: f()\n")

    def annotate(self, api, *flags):
        new = self.commit(api)
        return self.compare("--annotations", "--from", self.old, "--to", new, "--baseline", "v1.0.0", *flags)

    def test_each_row_points_at_its_line(self):
        self.annotate("\n\nlist: ?f(a)\nget: f(a)\nadded: f()\n")
        self.assertEqual(
            self.annotations,
            [
                "::warning file=api.txt,line=4,title=API compatibility%3A breaking::get: get changed",
                "::warning file=api.txt,line=3,title=API compatibility%3A breaking::"
                f"put: put removed (declared here in the old commit, {self.old})",
                "::warning file=api.txt,line=3,title=API compatibility%3A review::list: list changed",
            ],
        )

    def test_only_failing_rows_are_errors(self):
        def levels():
            return [line.split()[0] for line in self.annotations]

        self.assertEqual(self.annotate("list: ?f(a)\nput: f()\n", "--fail-on-breaking"), 1)
        self.assertEqual(levels(), ["::error", "::warning"])
        self.annotate("list: ?f(a)\nput: f()\n", "--fail-on-breaking", "--acknowledged")
        self.assertEqual(levels(), ["::warning", "::warning"])

    def test_moved_declaration_gives_no_row(self):
        self.annotate("\n\nput: f()\nget: f()\n\nlist: ?f()\n")
        self.assertEqual((self.rows(), self.annotations), ([], []))

    def test_declaration_in_two_files_gives_one_row(self):
        def row(file):
            texts = {"name": "get", "rule": "removed", "class": "breaking", "old": "f()", "new": "", "detail": ""}
            return texts | {"old_position": {"file": file, "line": 1}}

        for files in (["a.txt", "b.txt"], ["b.txt", "a.txt"]):
            with self.subTest(files):
                output = json.dumps([row(file) for file in files])
                self.configure(engine=(sys.executable, "-c", f"print({output!r})"))
                self.annotate("")
                self.assertEqual(self.rows(), [("get", "removed", "breaking")])
                self.assertIn("file=a.txt,", self.annotations[0])

    def test_nothing_is_printed_unless_asked(self):
        self.compare("--from", self.old, "--to", self.commit(""), "--baseline", "v1.0.0")
        self.assertEqual(self.annotations, [])


class Escaping(unittest.TestCase):
    def annotation(self, **values):
        row = Row(**{"name": "n", "rule": "r", "classification": BREAKING, "old": "", "new": "", "detail": ""} | values)
        side = Revision("v", "c")
        [line] = annotations.lines(Comparison(side, side, side, (row,)), judge_change((row,), False, False))
        return line

    def test_text_cannot_end_the_command_or_start_another(self):
        file = "a,line=9::x\n::error::y%0A"
        line = self.annotation(name="n\n::error::forged\r%0A", new_position=Position(file, 1))
        self.assertEqual(
            line,
            "::warning file=a%2Cline=9%3A%3Ax\\u000a%3A%3Aerror%3A%3Ay%250A,line=1,title=API compatibility%3A breaking"
            "::n ::error::forged %250A: r",
        )

    def test_changed_row_never_points_at_its_old_line(self):
        line = self.annotation(old="f()", new="f(a)", old_position=Position("a.txt", 9))
        self.assertEqual(line, "::warning title=API compatibility%3A breaking::n: r")

    def test_row_without_a_position_is_still_annotated(self):
        self.assertEqual(self.annotation(), "::warning title=API compatibility%3A breaking::n: r")

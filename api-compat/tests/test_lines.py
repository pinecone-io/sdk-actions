import unittest

from driver import lines
from driver.errors import CannotRun


class Baseline(unittest.TestCase):
    def baseline(self, line, *tags):
        return lines.baseline(line, {"4.x": {}, "5.x": {}, "0.x": {}}, tags)

    def test_highest_final_tag_of_the_major_version(self):
        others = ("v4.11.0-rc.1", "v4.12.0rc1", "x/v4.13.0", "4.14.0", "v4.15", "v04.16.0", "v40.0.0", "v5.0.0")
        self.assertEqual(self.baseline("4.x", "v4.9.0", "v4.10.0", "v4.9.12", *others), "v4.10.0")

    def test_new_line_uses_the_previous_major_version(self):
        self.assertEqual(self.baseline("5.x", "v5.0.0-rc.1", "v4.2.0", "v3.9.0"), "v4.2.0")

    def test_no_baseline_cannot_run(self):
        for line, tags in (("5.x", ["v3.0.0"]), ("0.x", ["v1.0.0"]), ("4.x", []), ("6.x", ["v6.0.0"])):
            with self.subTest(line), self.assertRaises(CannotRun):
                self.baseline(line, *tags)


class Versions(unittest.TestCase):
    def test_suffix_is_ignored(self):
        for version in ("5.0.0", "5.0.0-rc.1", "5.0.0rc1", "5.10.12+build"):
            self.assertEqual(lines.major_of_version(version), 5)

    def test_anything_else_cannot_run(self):
        for version in ("v5.0.0", "5.0", "5", "", "five"):
            with self.subTest(version), self.assertRaises(CannotRun):
                lines.major_of_version(version)

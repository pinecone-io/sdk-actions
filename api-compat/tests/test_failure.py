import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from driver.failure import guard


class Guard(unittest.TestCase):
    def test_crash_reads_as_could_not_run(self):
        with tempfile.NamedTemporaryFile() as file, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(guard(lambda: 1 // 0, Path(file.name)), 2)
            self.assertIn("ZeroDivisionError", Path(file.name).read_text())

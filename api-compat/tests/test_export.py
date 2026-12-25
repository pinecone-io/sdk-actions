import binascii
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from driver import engine
from driver.errors import CannotRun
from driver.repository import Repository
from driver.unpack import unpack
from tests.fixture import RepositoryTest

LINK = object()


class Unpack(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.outside = Path(directory.name)

    def unpack(self, *members):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name, content, *target in members:
                member = tarfile.TarInfo(name)
                if content is LINK:
                    member.type, member.linkname = tarfile.SYMTYPE, target[0]
                    archive.addfile(member)
                else:
                    member.size, member.mode = len(content), 0o755
                    archive.addfile(member, io.BytesIO(content))
        stream.seek(0)
        tree = Path(tempfile.mkdtemp(dir=self.outside)) / "tree"
        tree.mkdir()
        unpack(stream, tree)
        return tree

    def assert_refused(self, *members):
        with self.assertRaises((CannotRun, OSError)):
            self.unpack(*members)
        self.assertEqual([path for path in self.outside.rglob("escaped") if "tree" not in path.parts], [])

    def test_unsafe_paths(self):
        for name in ("../escaped", "a/../../escaped", f"{self.outside}/escaped", ".git/config", "a/.GIT/config"):
            with self.subTest(name):
                self.assert_refused((name, b"x"))

    def test_links_that_leave_the_tree(self):
        cases = {
            "absolute": [("a", LINK, "/etc/hosts")],
            "relative": [("a", LINK, "../../x")],
            "missing target": [("a", LINK, "../no/such/file")],
            "through another link": [("d/up", LINK, "."), ("a", LINK, "d/up/../..")],
            "itself": [("a", LINK, "a")],
        }
        for label, members in cases.items():
            with self.subTest(label):
                self.assert_refused(*members)

    def test_file_is_never_written_through_a_link(self):
        self.assert_refused(("a", LINK, ".."), ("a/escaped", b"x"))

    def test_links_inside_the_tree_are_kept(self):
        tree = self.unpack(("a", LINK, "d/file"), ("d/file", b"text"))
        self.assertEqual((tree / "a").read_text(), "text")

    def test_stream_is_read_to_its_end(self):
        stream = io.BytesIO(bytes(3 * tarfile.RECORDSIZE))
        tree = self.outside / "tree"
        tree.mkdir()
        unpack(stream, tree)
        self.assertEqual(stream.read(), b"")

    def test_nothing_is_executable(self):
        self.assertFalse((self.unpack(("run", b"#!/bin/sh\n")) / "run").stat().st_mode & 0o111)


class Export(RepositoryTest):
    def export(self, commit):
        destination = self.directory / "tree"
        with mock.patch.dict(os.environ, self.environment, clear=True):
            Repository(self.clone, "acme/widgets", self.directory / "scratch.git").export(commit, destination)
        return destination

    def commit_raw(self, mode, name, target):
        """Commit a tree that git itself would refuse to make."""
        entry = f"{mode} {name}".encode() + b"\0" + binascii.unhexlify(target)
        return self.commit_tree(self.git("hash-object", "-t", "tree", "-w", "--literally", "--stdin", data=entry))

    def test_attributes_cannot_hide_rewrite_or_filter(self):
        ran = self.directory / "ran"
        self.git("config", "--global", "filter.f.smudge", f"touch {ran}; cat")
        attributes = "a export-ignore\nd export-ignore\nb export-subst\nc filter=f text eol=crlf\n"
        files = {"a": "a\n", "d/e": "e\n", "b": "$Format:%H$\n", "c": "c\n", ".gitattributes": attributes}
        tree = self.export(self.commit(files))
        self.assertEqual({path: (tree / path).read_bytes().decode() for path in files}, files)
        self.assertFalse(ran.exists())

    def test_link_out_of_the_tree_is_an_error(self):
        target = self.git("hash-object", "-w", "--stdin", data=b"/etc/hosts")
        with self.assertRaisesRegex(CannotRun, "points outside the tree"):
            self.export(self.commit_raw("120000", "a", target))

    def test_missing_object_is_an_error(self):
        with self.assertRaises(CannotRun):
            self.export(self.commit_raw("100644", "a", "0" * 39 + "1"))


class EngineEnvironment(unittest.TestCase):
    def test_credentials_are_withheld(self):
        script = "import json, os, sys; sys.exit(json.dumps(sorted(os.environ)))"
        withheld = {"GITHUB_TOKEN", "GH_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "INPUT_TOKEN"}
        with mock.patch.dict(os.environ, dict.fromkeys(withheld | {"KEPT"}, "x")):
            with self.assertRaises(CannotRun) as raised:
                engine.run((sys.executable, "-c", script), Path.cwd(), Path("/t/old"), Path("/t/new"))
        seen = set(json.loads(str(raised.exception).split("\n", 1)[1]))
        self.assertIn("KEPT", seen)
        self.assertEqual(seen & withheld, set())

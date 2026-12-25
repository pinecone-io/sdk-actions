"""A clone and its publishing repository, both throwaway."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

COMPARE = Path(__file__).parents[1] / "compare.py"
FAKE_ENGINE = Path(__file__).with_name("fake_engine.py")

_IDENTITY = {
    f"GIT_{who}_{what}": value
    for who in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "t"), ("EMAIL", "t@example.com"), ("DATE", "2020-01-01T00:00:00Z"))
}


class RepositoryTest(unittest.TestCase):
    """Gives each test `self.published`, with tags, and `self.clone`, without them."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.published = self.directory / "published"
        self.clone = self.directory / "clone"
        self.summary = self.directory / "summary.md"
        self.json = self.directory / "rows.json"

        git_config = self.directory / "gitconfig"
        git_config.write_text(
            f'[url "file://{self.published}"]\n\tinsteadOf = https://github.com/acme/widgets.git\n'
            "[init]\n\tdefaultBranch = main\n"
        )
        self.environment = os.environ | _IDENTITY | {
            "GIT_CONFIG_GLOBAL": str(git_config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for repository in (self.published, self.clone):
            repository.mkdir()
            self.git("init", "--quiet", repository=repository)
        self.configure()

    def git(self, *arguments, repository=None, data=None):
        result = subprocess.run(
            ["git", *arguments], cwd=repository or self.clone, env=self.environment, input=data, capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return result.stdout.decode().strip()

    def configure(self, engine=(sys.executable, str(FAKE_ENGINE)), extra=""):
        path = self.clone / "api-compat/config.toml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            f'engine = {json.dumps(list(engine))}\npublishing_repository = "acme/widgets"\n{extra}', encoding="utf-8"
        )

    def commit(self, files, repository=None, subject="change"):
        """Commit exactly `files`, a mapping of path to text, or an `api.txt` given as text."""
        repository = repository or self.clone
        files = {"api.txt": files} if isinstance(files, str) else files
        parent = self.head(repository)
        stream = [
            "commit refs/heads/main\ncommitter t <t@example.com> 1577836800 +0000\n",
            _data(subject),
            f"from {parent}\n" if parent else "",
            "deleteall\n",
            *(f"M 100644 inline {path}\n{_data(text)}" for path, text in files.items()),
        ]
        self.git("fast-import", "--quiet", repository=repository, data="".join(stream).encode())
        return self.head(repository)

    def head(self, repository):
        return self.git("for-each-ref", "--format=%(objectname)", "refs/heads/main", repository=repository)

    def commit_tree(self, tree, repository=None, subject="change"):
        repository = repository or self.clone
        parent = self.head(repository)
        commit = self.git(
            "commit-tree", tree, "-m", subject, *(("-p", parent) if parent else ()), repository=repository
        )
        self.git("update-ref", "refs/heads/main", commit, repository=repository)
        return commit

    def release(self, tag, files):
        commit = self.commit(files, self.published)
        self.git("tag", "-a", "-m", tag, tag, repository=self.published)
        return commit

    def compare(self, *arguments):
        """Run the command. Returns its exit code and leaves its log in `self.log`."""
        result = subprocess.run(
            [sys.executable, str(COMPARE), "--summary", str(self.summary), "--json", str(self.json), *arguments],
            cwd=self.clone,
            env=self.environment,
            capture_output=True,
        )
        self.log = result.stderr.decode()
        self.annotations = result.stdout.decode().splitlines()
        return result.returncode

    def rows(self):
        return [(row["name"], row["rule"], row["class"]) for row in json.loads(self.json.read_text())["rows"]]


def _data(text):
    return f"data {len(text.encode())}\n{text}\n"

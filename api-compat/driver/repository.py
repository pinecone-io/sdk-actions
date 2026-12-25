"""Finds revisions and exports their files."""

import os
import subprocess
import tarfile
import tempfile
from collections.abc import Mapping
from functools import cached_property
from pathlib import Path

from driver.attribution import Commit
from driver.errors import CannotRun
from driver.unpack import unpack

_REPOSITORY_VARIABLES = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_WORK_TREE",
}

# A revision's own .gitattributes could otherwise hide files from the export,
# rewrite them, or run a filter that the machine has configured.
_NEUTRAL_ATTRIBUTES = "* -export-ignore -export-subst -filter -ident -text -eol -working-tree-encoding\n"


class Repository:
    """The repo being checked, with the release tags of its publishing repository.

    Tags are fetched to a repository of their own, which shares nothing with the
    clone. Exports run in a scratch repository that borrows the objects of both,
    so the clone and its refs never change.
    """

    def __init__(self, root: Path, publishing_repository: str, scratch: Path, with_history: bool = False):
        if with_history and git(root, "rev-parse", "--is-shallow-repository") == "true":
            raise CannotRun("this clone is shallow, so its history can't say which commit made a change")
        self._depth = () if with_history else ("--depth=1",)
        self.root = root
        self._publishing_url = f"https://github.com/{publishing_repository}.git"
        self._scratch = scratch
        self._releases = scratch.with_name("releases.git")
        for repository in (self._releases, scratch):
            git(root, "init", "--quiet", "--bare", str(repository))
        objects = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")
        alternates = f"{objects}\n{self._releases.absolute() / 'objects'}\n"
        (scratch / "objects/info/alternates").write_text(alternates, encoding="utf-8")
        (scratch / "info").mkdir(exist_ok=True)
        (scratch / "info/attributes").write_text(_NEUTRAL_ATTRIBUTES, encoding="utf-8")

    @cached_property
    def release_tags(self) -> frozenset[str]:
        """The tags in the publishing repository."""
        listing = git(self.root, "ls-remote", "--tags", "--refs", self._publishing_url)
        return frozenset(line.split("\trefs/tags/", 1)[1] for line in listing.splitlines())

    def commit(self, revision: str) -> str:
        """The commit a revision names. A published tag wins over a local ref of the same name."""
        if revision in self.release_tags:
            return self.released_commit(revision)
        try:
            return git(self.root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{revision}^{{commit}}")
        except CannotRun:
            raise CannotRun(f"{revision} is neither a commit in this clone nor a published tag") from None

    def released_commit(self, tag: str) -> str:
        if tag not in self.release_tags:
            raise CannotRun(f"{self._publishing_url} has no tag {tag}")
        ref = f"refs/tags/{tag}"
        git(self._releases, "fetch", "--quiet", "--no-tags", *self._depth, self._publishing_url, f"+{ref}:{ref}")
        return git(self._releases, "rev-parse", "--verify", f"{ref}^{{commit}}")

    def history(self, baseline: str, commit: str) -> tuple[str | None, list[Commit]]:
        """The first-parent commits since `commit` left the baseline's history, oldest first.

        They come with the commit they start from, or None if the two share no history.
        """
        options = ("--first-parent", "--reverse", "--no-commit-header", "--format=%H%x00%P%x00%s")
        listing = git(self._scratch, "rev-list", *options, commit, f"^{baseline}")
        entries = [line.split("\0", 2) for line in listing.split("\n") if line]
        if not entries:
            return commit, []
        start = entries[0][1].partition(" ")[0]
        return start or None, [Commit(id, subject) for id, _, subject in entries]

    def export(self, commit: str, destination: Path) -> None:
        destination.mkdir()
        command = ["git", "archive", "--format=tar", commit]
        problems = []
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(
                command, cwd=self._scratch, env=_environment(), stdout=subprocess.PIPE, stderr=errors
            ) as archive:
                try:
                    unpack(archive.stdout, destination)
                except (CannotRun, OSError, tarfile.TarError) as error:
                    problems.append(str(error))
            errors.seek(0)
            messages = errors.read().decode(errors="replace").strip()
        if archive.returncode or problems:
            raise CannotRun("\n".join(filter(None, [f"can't export {commit}", messages, *problems])))


def git(directory: Path, *arguments: str, extra_environment: Mapping[str, str] = {}) -> str:
    environment = _environment() | extra_environment
    result = subprocess.run(["git", *arguments], cwd=directory, env=environment, capture_output=True)
    if result.returncode:
        raise CannotRun(f"git {arguments[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace").strip()


def _environment() -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if name not in _REPOSITORY_VARIABLES}
    return kept | {"GIT_TERMINAL_PROMPT": "0"}

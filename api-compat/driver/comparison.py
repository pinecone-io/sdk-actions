"""Compares two revisions and keeps the rows whose name differs from the baseline."""

import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from driver import engine, log
from driver.attribution import Attribution, Key, attribute
from driver.config import Config
from driver.engine import BREAKING, COMPATIBLE, REVIEW, Row
from driver.errors import CannotRun
from driver.repository import Repository


@dataclass(frozen=True)
class Revision:
    name: str
    commit: str


@dataclass(frozen=True)
class Comparison:
    old: Revision
    new: Revision
    baseline: Revision
    rows: tuple[Row, ...]
    dropped: int | None = None
    attribution: Attribution | None = None

    def of_class(self, classification: str) -> list[Row]:
        return [row for row in self.rows if row.classification == classification]


class Comparer:
    def __init__(self, config: Config, repository: Repository, workspace: Path):
        self._config = config
        self._repository = repository
        self._workspace = workspace

    def compare_change(self, old: str, new: str, baseline: str) -> Comparison:
        """Compare the two sides of a change, as seen by callers of `baseline`."""
        sides = (
            Revision(old, self._repository.commit(old)),
            Revision(new, self._repository.commit(new)),
            Revision(baseline, self._repository.released_commit(baseline)),
        )
        trees = {}
        for label, side in zip(("old", "new", "baseline"), sides):
            if side.commit not in trees:
                trees[side.commit] = self._workspace / label
                self._repository.export(side.commit, trees[side.commit])

        old_tree, new_tree, baseline_tree = (trees[side.commit] for side in sides)
        rows = self._differences(old_tree, new_tree)
        since_release = rows if baseline_tree == old_tree else self._differences(baseline_tree, new_tree)
        kept = _affecting_release(rows, since_release)
        return Comparison(*sides, kept, len(rows) - len(kept))

    def compare_release(self, baseline: str, new: str) -> Comparison:
        """Compare a release with what it would replace, and name the commit behind each row."""
        old_side = Revision(baseline, self._repository.released_commit(baseline))
        new_side = Revision(new, self._repository.commit(new))
        trees = self._workspace / "old", self._workspace / "new"
        for side, tree in zip((old_side, new_side), trees):
            self._repository.export(side.commit, tree)
        rows = tuple(self._differences(*trees))
        return Comparison(old_side, new_side, old_side, rows, attribution=self._attribute(rows, old_side, new_side))

    def _attribute(self, rows: tuple[Row, ...], baseline: Revision, new: Revision) -> Attribution:
        keys = {row.key for row in rows}
        start, history = self._repository.history(baseline.commit, new.commit)
        if start is None:
            log.say(f"{baseline.name} and {new.name} share no history, so no row can be attributed")
            return Attribution({}, 0)

        def rows_at(commit: str) -> set[Key] | None:
            if commit in (baseline.commit, new.commit):
                return keys if commit == new.commit else set()
            with tempfile.TemporaryDirectory(dir=self._workspace) as directory:
                tree = Path(directory) / commit
                try:
                    self._repository.export(commit, tree)
                    return {row.key for row in self._differences(self._workspace / "old", tree)}
                except CannotRun as error:
                    log.say(f"can't compare {commit}: {error}")
                    return None

        return attribute(keys, start, history, rows_at)

    def _differences(self, old: Path, new: Path) -> list[Row]:
        return engine.run(self._config.engine, self._repository.root, old, new)


def _affecting_release(rows: list[Row], since_release: list[Row]) -> tuple[Row, ...]:
    """Keep the rows whose name also differs from the release.

    A breaking row becomes a review row when the name's differences from the
    release are all compatible.
    """
    changed = {row.name for row in since_release}
    incompatible = {row.name for row in since_release if row.classification != COMPATIBLE}
    return tuple(
        replace(row, classification=REVIEW)
        if row.classification == BREAKING and row.name not in incompatible
        else row
        for row in rows
        if row.name in changed
    )

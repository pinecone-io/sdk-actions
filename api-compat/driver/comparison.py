"""Compares two revisions and keeps the rows that concern something released."""

from dataclasses import dataclass, replace
from pathlib import Path

from driver import engine
from driver.config import Config
from driver.engine import BREAKING, COMPATIBLE, REVIEW, Row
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
    never_released: int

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

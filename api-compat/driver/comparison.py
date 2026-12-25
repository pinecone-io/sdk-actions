"""Compares two revisions and keeps the rows that concern something released."""

from dataclasses import dataclass
from pathlib import Path

from driver import engine
from driver.config import Config
from driver.engine import Row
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
        """Compare the two sides of a change, dropping rows for what `baseline` never had."""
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
        released = {row.key for row in since_release}
        kept = tuple(row for row in rows if row.key in released)
        return Comparison(*sides, kept, len(rows) - len(kept))

    def _differences(self, old: Path, new: Path) -> list[Row]:
        return engine.run(self._config.engine, self._repository.root, old, new)

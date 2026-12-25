"""Names the commit that introduced each row."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

Key = tuple[str, str]


@dataclass(frozen=True)
class Commit:
    id: str
    subject: str


@dataclass(frozen=True)
class Attribution:
    """The commit behind each row. A row missing from `commits` is unattributed."""

    commits: dict[Key, Commit]
    not_compared: int


def attribute(
    rows: Iterable[Key],
    start: str,
    history: list[Commit],
    rows_at: Callable[[str], set[Key] | None],
) -> Attribution:
    """Find the first commit in `history`, oldest first, that introduced each key.

    A commit introduces a key that its rows include and the rows of the commit
    before it, which must have been compared, don't.

    `start` is the commit before the history. `rows_at` gives the rows between
    the baseline and a commit, or None for a commit that can't be compared.
    """
    waiting = set(rows)
    commits = {}
    not_compared = 0
    before = rows_at(start) if waiting else set()
    for commit in history:
        if not waiting:
            break
        present = rows_at(commit.id)
        if present is None:
            not_compared += 1
        elif before is not None:
            introduced = waiting & present - before
            commits |= dict.fromkeys(introduced, commit)
            waiting -= introduced
        before = present
    return Attribution(commits, not_compared)

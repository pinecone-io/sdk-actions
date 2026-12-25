"""Runs a repo's engine and checks what it prints. README.md documents the interface."""

import json
import os
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from driver import log
from driver.errors import CannotRun

BREAKING = "breaking"
REVIEW = "review"
COMPATIBLE = "compatible"

ERROR_CONTRACT = "error-contract/"
"""Starts the rule of a row that comes from the error contract file, not from an engine."""

_CLASSES = (BREAKING, REVIEW, COMPATIBLE)
_TEXTS = {"name", "rule", "class", "old", "new", "detail"}
_POSITIONS = {"old_position", "new_position"}
_WITHHELD_VARIABLES = ("ACTIONS_", "GH_", "GITHUB_", "INPUT_")


@dataclass(frozen=True)
class Position:
    """A line of a file, whose path is relative to the tree's root."""

    file: str
    line: int


@dataclass(frozen=True)
class Row:
    """One difference between two trees.

    `name` is what changed, and is the same whichever trees are compared. `rule`
    is the kind of edit, so it depends on the old tree.
    """

    name: str
    rule: str
    classification: str
    old: str
    new: str
    detail: str
    old_position: Position | None = None
    new_position: Position | None = None

    @property
    def key(self) -> tuple[str, str]:
        """Identifies the row among comparisons that share an old tree."""
        return self.name, self.rule


def run(command: tuple[str, ...], root: Path, old: Path, new: Path) -> list[Row]:
    """The differences between two exported trees, sorted."""
    program = str(root / command[0]) if "/" in command[0] else command[0]
    environment = {name: value for name, value in os.environ.items() if not name.startswith(_WITHHELD_VARIABLES)}
    try:
        result = subprocess.run(
            [program, *command[1:], str(old), str(new)], cwd=root, env=environment, capture_output=True
        )
    except OSError as error:
        raise CannotRun(f"can't start the engine: {error}") from None
    messages = result.stderr.decode(errors="replace").replace(f"{old.parent}{os.sep}", "").strip()
    if result.returncode:
        raise CannotRun(f"the engine exited {result.returncode} on {old.name} and {new.name}\n{messages}")
    if messages:
        log.say(messages)
    return _rows(result.stdout)


def _rows(output: bytes) -> list[Row]:
    try:
        values = json.loads(output.decode())
    except ValueError as error:
        raise CannotRun(f"the engine's output isn't JSON: {error}") from None
    if not isinstance(values, list):
        raise CannotRun("the engine's output isn't a JSON array of rows")
    return ordered(_row(value) for value in values)


def ordered(rows: Iterable[Row]) -> list[Row]:
    """The rows in a stable order, without any that repeat another except for a position."""
    unique = {}
    for row in sorted(rows, key=_order):
        unique.setdefault(replace(row, old_position=None, new_position=None), row)
    return list(unique.values())


def _order(row: Row) -> tuple:
    positions = (row.old_position, row.new_position)
    return (
        *(row.name, row.rule, row.classification, row.old, row.new, row.detail),
        *((position.file, position.line) if position else ("", 0) for position in positions),
    )


def _row(value: object) -> Row:
    if not isinstance(value, dict) or not _TEXTS <= value.keys() <= _TEXTS | _POSITIONS:
        raise CannotRun(
            f"an engine row must have the keys {', '.join(sorted(_TEXTS))}, "
            f"and no others but {' and '.join(sorted(_POSITIONS))}: {value!r}"
        )
    if not all(isinstance(value[name], str) for name in _TEXTS):
        raise CannotRun(f"a value in an engine row must be a string: {value!r}")
    if not value["name"] or not value["rule"]:
        raise CannotRun(f"an engine row needs a name and a rule: {value!r}")
    if value["rule"].startswith(ERROR_CONTRACT):
        raise CannotRun(f"an engine row's rule can't start with {ERROR_CONTRACT}: {value!r}")
    if value["class"] not in _CLASSES:
        raise CannotRun(f"an engine row's class must be one of {', '.join(_CLASSES)}: {value!r}")
    texts = {name: value[name] for name in _TEXTS - {"class"}}
    positions = {name: _position(value[name]) for name in _POSITIONS & value.keys()}
    return Row(classification=value["class"], **texts, **positions)


def _position(value: object) -> Position | None:
    if value is None:
        return None
    if not isinstance(value, dict) or value.keys() != {"file", "line"}:
        raise CannotRun(f"a position in an engine row must have exactly the keys file and line: {value!r}")
    file, line = value["file"], value["line"]
    if type(line) is not int or line < 1:
        raise CannotRun(f"a line in an engine row must be a whole number from 1: {value!r}")
    if not isinstance(file, str) or not is_inside(file):
        raise CannotRun(f"a file in an engine row must be a path inside the tree: {value!r}")
    return Position(file, line)


def is_inside(file: str) -> bool:
    """Whether a path is relative and can't climb out of the tree."""
    return not any(part in ("", ".", "..") for part in file.split("/"))

"""Runs a repo's engine and checks what it prints. README.md documents the interface."""

import json
import os
import subprocess
from dataclasses import dataclass, fields
from pathlib import Path

from driver import log
from driver.errors import CannotRun

BREAKING = "breaking"
REVIEW = "review"
COMPATIBLE = "compatible"

_CLASSES = (BREAKING, REVIEW, COMPATIBLE)
_WITHHELD_VARIABLES = ("ACTIONS_", "GH_", "GITHUB_", "INPUT_")


@dataclass(frozen=True, order=True)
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
    return sorted({_row(value) for value in values})


def _row(value: object) -> Row:
    names = {field.name for field in fields(Row)} - {"classification"} | {"class"}
    if not isinstance(value, dict) or value.keys() != names:
        raise CannotRun(f"an engine row must have exactly the keys {', '.join(sorted(names))}: {value!r}")
    if not all(isinstance(item, str) for item in value.values()):
        raise CannotRun(f"every value in an engine row must be a string: {value!r}")
    if not value["name"] or not value["rule"]:
        raise CannotRun(f"an engine row needs a name and a rule: {value!r}")
    if value["class"] not in _CLASSES:
        raise CannotRun(f"an engine row's class must be one of {', '.join(_CLASSES)}: {value!r}")
    return Row(classification=value["class"], **{name: value[name] for name in names - {"class"}})

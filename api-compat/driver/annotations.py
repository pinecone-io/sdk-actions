"""Writes GitHub annotations, the messages shown on lines of a pull request."""

from collections.abc import Iterator

from driver.comparison import Comparison
from driver.engine import BREAKING, REVIEW, Row
from driver.judgment import Judgment
from driver.log import visible


def lines(comparison: Comparison, judgment: Judgment) -> Iterator[str]:
    """One workflow command for each breaking and review row, the failing ones first."""
    failing = set(judgment.failing)
    rows = [*comparison.of_class(BREAKING), *comparison.of_class(REVIEW)]
    for row in sorted(rows, key=lambda row: row not in failing):
        yield _command("error" if row in failing else "warning", row, comparison)


def _command(level: str, row: Row, comparison: Comparison) -> str:
    message = f"{row.name}: {row.detail or row.rule}"
    position = row.new_position
    if not position and row.old_position:
        position = row.old_position
        message += f" (declared here in the old commit, {comparison.old.commit})"
    properties = {"title": f"API compatibility: {row.classification}"}
    if position:
        properties = {"file": position.file, "line": str(position.line)} | properties
    listed = ",".join(f"{name}={_property(value)}" for name, value in properties.items())
    return f"::{level} {listed}::{_data(message)}"


def _data(text: str) -> str:
    return visible(" ".join(text.split())).replace("%", "%25")


def _property(text: str) -> str:
    return visible(text).replace("%", "%25").replace(":", "%3A").replace(",", "%2C")

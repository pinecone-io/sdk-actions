"""Writes the Markdown summary and the JSON rows."""

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict
from operator import attrgetter

from driver.attribution import Commit
from driver.comparison import Comparison
from driver.config import Config
from driver.engine import BREAKING, COMPATIBLE, REVIEW, Row
from driver.judgment import Judgment
from driver.log import visible

NEVER_SEEN = (
    "A default set inside a function body.",
    "Validation, retries, timeouts and the request that goes over the wire.",
    "What a returned object holds at run time, as opposed to its declared type.",
)
_ERRORS_NEVER_SEEN = "Which errors a method raises, returns or throws, unless its signature says so."

# GitHub refuses a job summary over 1 MiB, and the text around the tables or the reason needs room too.
_BODY_LIMIT = 900_000
_CELL_LIMIT = 300
_MARKUP = frozenset("&<>|`*_[]~\\#$@:!")


def markdown(comparison: Comparison, judgment: Judgment, config: Config) -> str:
    breaking, review, compatible = (comparison.of_class(name) for name in (BREAKING, REVIEW, COMPATIBLE))
    lines = [
        "## API compatibility",
        "",
        "| | Revision | Commit |",
        "| --- | --- | --- |",
        *(
            f"| {label} | {_code(side.name)} | {_code(side.commit)} |"
            for label, side in (("Old", comparison.old), ("New", comparison.new), ("Baseline", comparison.baseline))
        ),
        "",
        " ".join(
            [
                f"**{len(breaking)} breaking, {len(review)} review, {len(compatible)} compatible.**",
                *_dropped(comparison.dropped),
                *_unattributed(comparison),
            ]
        ),
        "",
        judgment.explanation,
        "",
        *(line for note in comparison.notes for line in (_plain(note), "")),
    ]
    if judgment.stale:
        lines += ["### Stale accepted entries", "", *(f"- {_code(name)}" for name in judgment.stale), ""]
    tables = _Tables(_columns(comparison, judgment))
    for title, rows in judgment.breaking_groups:
        tables.add(title, rows)
    tables.add("Review", review)
    tables.add("Compatible", compatible)
    lines += tables.lines
    lines += ["### What this check can't see", ""]
    errors = f"An error that no line of {config.error_contracts} records."
    unseen = (*NEVER_SEEN, errors if config.error_contracts else _ERRORS_NEVER_SEEN, *config.cannot_see)
    lines += [f"- {_plain(item)}" for item in unseen]
    return "\n".join(lines) + "\n"


def could_not_run(reason: str) -> str:
    lines, room, rest = [], _BODY_LIMIT, ""
    for line in filter(str.strip, reason.splitlines()):
        text = _plain(line)
        room -= len(text.encode()) + 1
        if room < 0:
            rest = "\nThe rest doesn't fit here. The log has all of it.\n"
            break
        lines.append(text)
    return (
        "## API compatibility\n\n"
        "**The comparison couldn't run, so it says nothing about this change.**\n\n"
        "<pre>" + "\n".join(lines) + f"</pre>\n{rest}"
    )


def rows_json(comparison: Comparison, judgment: Judgment) -> str:
    document = {
        "schema": 1,
        "old": vars(comparison.old),
        "new": vars(comparison.new),
        "baseline": vars(comparison.baseline),
        "dropped": comparison.dropped,
        "notes": comparison.notes,
        "stale_accepted": judgment.stale,
        "rows": [_as_json(row, comparison, judgment) for row in comparison.rows],
    }
    return json.dumps(document, indent=2) + "\n"


def _as_json(row: Row, comparison: Comparison, judgment: Judgment) -> dict[str, object]:
    values = asdict(row)
    values["class"] = values.pop("classification")
    if comparison.attribution:
        commit = comparison.attribution.commits.get(row.key)
        values["commit"] = commit and vars(commit)
        values["accepted"] = judgment.accepted.get(row.name)
    return values


def _dropped(count: int | None) -> list[str]:
    if count is None:
        return []
    if count == 1:
        return ["1 more row was dropped, because its name doesn't differ from the baseline."]
    return [f"{count} more rows were dropped, because their names don't differ from the baseline."]


def _unattributed(comparison: Comparison) -> list[str]:
    if not comparison.attribution:
        return []
    count = sum(row.key not in comparison.attribution.commits for row in comparison.rows)
    notes = [f"{count} unattributed."]
    if comparison.attribution.not_compared:
        notes.append(f"Commits in between that couldn't be compared: {comparison.attribution.not_compared}.")
    return notes


def _columns(comparison: Comparison, judgment: Judgment) -> dict[str, Callable[[Row], str]]:
    columns = {name: attrgetter(name.lower()) for name in ("Name", "Rule", "Old", "New", "Detail")}
    if comparison.attribution:
        commits = comparison.attribution.commits
        columns["Commit"] = lambda row: _describe(commits.get(row.key))
    if judgment.accepted:
        columns["Accepted because"] = lambda row: judgment.accepted.get(row.name, "")
    return columns


def _describe(commit: Commit | None) -> str:
    return f"{commit.id[:12]} {commit.subject}" if commit else "unattributed"


class _Tables:
    def __init__(self, columns: dict[str, Callable[[Row], str]]) -> None:
        self._columns = columns
        self.lines: list[str] = []
        self._room = _BODY_LIMIT

    def add(self, title: str, rows: Sequence[Row]) -> None:
        self.lines += [f"### {title} ({len(rows)})", ""]
        if not rows:
            self.lines += ["None.", ""]
            return
        self.lines += [f"| {' | '.join(self._columns)} |", f"|{' --- |' * len(self._columns)}"]
        for index, row in enumerate(rows):
            line = f"| {' | '.join(_code(cell(row)) for cell in self._columns.values())} |"
            self._room -= len(line.encode()) + 1
            if self._room < 0:
                self.lines += ["", f"{len(rows) - index} more rows don't fit here. The JSON file has every row."]
                break
            self.lines.append(line)
        self.lines.append("")


def _code(text: str) -> str:
    """Untrusted text. GitHub links no @mention or #number inside a code element."""
    return f"<code>{_plain(text)}</code>" if text else ""


def _plain(text: str) -> str:
    """Text that GitHub renders as written, even inside a table cell.

    Markdown never treats a character reference as markup, which backslashes
    and backticks can't promise inside a table.
    """
    text = " ".join(text.split())
    if len(text) > _CELL_LIMIT:
        text = text[: _CELL_LIMIT - 1] + "…"
    encoded = "".join(f"&#{ord(char)};" if char in _MARKUP else char for char in visible(text))
    return encoded.replace("www.", "www&#46;")

"""Compares two versions of an error contract file, as text.

The file records what callers can match when a call fails, one probe per line:

    Client.get [no arguments] :: ArgumentError > WidgetError > Error
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from driver.engine import BREAKING, COMPATIBLE, ERROR_CONTRACT, Position, Row
from driver.errors import CannotRun

_UNGUARDED = "unguarded"


@dataclass(frozen=True)
class Probe:
    text: str
    line: int

    @property
    def tokens(self) -> frozenset[str]:
        return frozenset(token.strip() for token in self.text.split(" > "))


def load(tree: Path, file: str) -> dict[str, Probe] | None:
    """The probes in a tree's contract file, by name, or None if the tree has no such file."""
    try:
        text = (tree / file).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise CannotRun(f"{tree.name}/{file} isn't UTF-8 text") from None
    probes = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        name, _, contract = (part.strip() for part in line.partition(" :: "))
        probe = Probe(contract, number)
        if not name or "" in probe.tokens:
            raise CannotRun(f"{tree.name}/{file}, line {number}: write a probe as `name :: token > token`")
        if name in probes:
            raise CannotRun(f"{tree.name}/{file}, line {number}: {name} is listed twice")
        probes[name] = probe
    return probes


def compare(file: str, old: dict[str, Probe], new: dict[str, Probe], engine_rows: Iterable[Row]) -> Iterator[Row]:
    """The changed probes. One whose method is gone has no row, because the engine reports the method."""
    removed = {row.name for row in engine_rows if row.old and not row.new}
    for name, before in old.items():
        after = new.get(name)
        if after and after.text == before.text or not after and _is_covered(name, removed):
            continue
        lost = sorted(before.tokens - after.tokens) if after else []
        if after:
            rule, detail = "changed", f"no longer matches {', '.join(lost)}" if lost else "still matches all it did"
        else:
            rule, detail = "removed", "the line is gone, and no removed method explains it"
        harmless = before.text == _UNGUARDED or after and not lost
        yield _row(file, name, rule, COMPATIBLE if harmless else BREAKING, before, after, detail)
    for name in new.keys() - old.keys():
        yield _row(file, name, "added", COMPATIBLE, None, new[name], "")


def _is_covered(probe: str, removed: set[str]) -> bool:
    """Whether an engine row says that the probe's method, or what holds it, was removed.

    An engine may put a package in front of the name. A probe with no dot in its
    name, such as `http 404`, may name no method, so only an exact match covers it.
    """
    method = probe.partition(" [")[0]
    parts = method.partition("(")[0].split(".")
    if len(parts) == 1:
        return method in removed
    names = [method, *(".".join(parts[:count]) for count in range(1, len(parts)))]
    return any(gone == name or gone.endswith(f".{name}") for gone in removed for name in names)


def _row(file: str, name: str, rule: str, kind: str, old: Probe | None, new: Probe | None, detail: str) -> Row:
    return Row(
        name=name,
        rule=ERROR_CONTRACT + rule,
        classification=kind,
        old=old.text if old else "",
        new=new.text if new else "",
        detail=detail,
        old_position=Position(file, old.line) if old else None,
        new_position=Position(file, new.line) if new else None,
    )

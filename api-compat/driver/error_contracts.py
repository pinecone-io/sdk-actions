"""Compares two versions of an error contract file, as text.

The file records what callers can match when a call fails, one probe per line:

    Client.get [no arguments] :: ArgumentError > WidgetError > Error
"""

import re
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
        text = (tree / file).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise CannotRun(f"{tree.name}/{file} isn't UTF-8 text") from None
    probes = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, _, contract = (part.strip() for part in line.partition(" :: "))
        probe = Probe(contract, number)
        where = f"{tree.name}/{file}, line {number}"
        if not name or "" in probe.tokens or _has_stray_separator(name, probe):
            raise CannotRun(f"{where}: write a probe as `name :: token > token`")
        if not _is_probe_name(name):
            raise CannotRun(f"{where}: add a situation in square brackets to {name}, because an engine could print it")
        if " - " in f"{name} ":
            raise CannotRun(f"{where}: {name} can't contain ` - `, which ends a name in an accepted-breaks file")
        if name in probes:
            raise CannotRun(f"{where}: {name} is listed twice")
        probes[name] = probe
    return probes


def _has_stray_separator(name: str, probe: Probe) -> bool:
    return "::" in f"{name} {probe.text}".split() or any(">" in token.split() for token in probe.tokens)


def _is_probe_name(name: str) -> bool:
    """Whether the name ends in a situation, or is plain words with a number, such as `http 404`."""
    if re.fullmatch(r".+ \[.*\S.*\]", name):
        return True
    words = name.split(" ")
    plain = all(re.fullmatch(r"[\w-]+", word) for word in words)
    return plain and len(words) > 1 and any(word.isdecimal() for word in words)


def compare(file: str, old: dict[str, Probe], new: dict[str, Probe], engine_rows: Iterable[Row]) -> Iterator[Row]:
    """The changed probes. One whose method is gone has no row, because the engine reports the method."""
    removed = {row.name for row in engine_rows if row.old and not row.new and row.classification != COMPATIBLE}
    for name, before in old.items():
        after = new.get(name)
        if after and after.text == before.text or not after and _is_covered(name, removed):
            continue
        unguarded = before.text == _UNGUARDED
        lost = sorted(before.tokens - after.tokens) if after and not unguarded else []
        if not after:
            rule, detail = "removed", "the line is gone, and no removed method explains it"
        elif lost:
            rule, detail = "lost", f"no longer matches {', '.join(lost)}"
        else:
            rule, detail = "changed", "still matches all it did"
        harmless = unguarded or after and not lost
        yield _row(file, name, rule, COMPATIBLE if harmless else BREAKING, before, after, detail)
    for name in new.keys() - old.keys():
        yield _row(file, name, "added", COMPATIBLE, None, new[name], "")


def _is_covered(probe: str, removed: set[str]) -> bool:
    """Whether the engine says that the probe's method, or what holds it, was removed."""
    path = probe.partition(" [")[0].partition("(")[0]
    return any(probe.startswith(f"{gone} [") or path.startswith((f"{gone}.", f"{gone}#")) for gone in removed)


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

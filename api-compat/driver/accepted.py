"""Reads an accepted-breaks file, one `name - reason` per line."""

from pathlib import Path

from driver.errors import CannotRun


def load(path: Path) -> dict[str, str]:
    """The reason for each accepted name."""
    reasons = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, reason = (part.strip() for part in line.partition(" - "))
        if not name or not reason:
            raise CannotRun(f"{path}, line {number}: write an entry as `name - reason`")
        if name in reasons:
            raise CannotRun(f"{path}, line {number}: {name} is listed twice")
        reasons[name] = reason
    return reasons

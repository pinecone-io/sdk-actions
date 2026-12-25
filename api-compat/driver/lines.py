"""Finds a release line's baseline."""

import re
import tomllib
from collections.abc import Iterable
from pathlib import Path

from driver.errors import CannotRun

PATH = ".github/release-lines.toml"

_LINE = re.compile(r"(0|[1-9][0-9]*)\.x")
_FINAL_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_VERSION = re.compile(r"(0|[1-9][0-9]*)\.[0-9]+\.[0-9]+([-+.a-z].*)?")


def load(root: Path) -> dict[str, dict]:
    """Each release line's settings, by name."""
    try:
        lines = tomllib.loads((root / PATH).read_text(encoding="utf-8")).get("lines")
    except FileNotFoundError:
        raise CannotRun(f"{PATH} is missing") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise CannotRun(f"{PATH} isn't valid TOML: {error}") from None
    if not isinstance(lines, dict) or not lines:
        raise CannotRun(f"{PATH} lists no release lines")
    for name, settings in lines.items():
        if not _LINE.fullmatch(name) or not isinstance(settings, dict):
            raise CannotRun(f'{PATH}: a line must be a table named for its major version, such as [lines."4.x"]')
    return lines


def baseline(line: str, lines: dict[str, dict], tags: Iterable[str]) -> str:
    """The line's highest final tag, or the previous major version's when the line has none yet."""
    if line not in lines:
        raise CannotRun(f"{PATH} doesn't list the line {line}. It lists {', '.join(sorted(lines))}")
    major = int(_LINE.fullmatch(line)[1])
    versions = [tuple(map(int, match.groups())) for match in map(_FINAL_TAG.fullmatch, tags) if match]
    for candidate in (major, major - 1):
        released = [version for version in versions if version[0] == candidate]
        if released:
            return "v{}.{}.{}".format(*max(released))
    raise CannotRun(f"no final release tag for {line} or the major version before it")


def major_of_tag(tag: str) -> int:
    return int(_FINAL_TAG.fullmatch(tag)[1])


def major_of_version(version: str) -> int:
    match = _VERSION.fullmatch(version)
    if not match:
        raise CannotRun(f"{version} isn't a version. Write it as X.Y.Z, with an optional prerelease suffix")
    return int(match[1])

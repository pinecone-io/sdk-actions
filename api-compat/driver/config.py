"""Reads `api-compat/config.toml` from the repo being checked."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from driver.errors import CannotRun

PATH = "api-compat/config.toml"


@dataclass(frozen=True)
class Config:
    engine: tuple[str, ...]
    publishing_repository: str
    cannot_see: tuple[str, ...] = ()


def load(root: Path) -> Config:
    try:
        values = tomllib.loads((root / PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CannotRun(f"{PATH} is missing") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise CannotRun(f"{PATH} isn't valid TOML: {error}") from None

    unknown = sorted(values.keys() - Config.__dataclass_fields__.keys())
    if unknown:
        raise CannotRun(f"{PATH} has unknown keys: {', '.join(unknown)}")
    engine = values.get("engine")
    if not _strings(engine) or not engine:
        raise CannotRun(f"{PATH}: engine must be a list of strings, the command and its arguments")
    repository = values.get("publishing_repository")
    if not isinstance(repository, str) or not re.fullmatch(r"[\w-]+/[\w.-]+", repository, re.ASCII):
        raise CannotRun(f"{PATH}: publishing_repository must be a GitHub repository, as owner/name")
    cannot_see = values.get("cannot_see", [])
    if not _strings(cannot_see):
        raise CannotRun(f"{PATH}: cannot_see must be a list of strings")
    return Config(tuple(engine), repository, tuple(cannot_see))


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)

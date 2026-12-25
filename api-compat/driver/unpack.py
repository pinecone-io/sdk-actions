"""Writes a `git archive` stream to disk without trusting what is in it."""

import os
import shutil
import tarfile
from pathlib import Path
from typing import BinaryIO

from driver.errors import CannotRun


def unpack(stream: BinaryIO, destination: Path) -> None:
    """Fill `destination`, an empty directory, from a tar stream.

    Reads the stream to its end. Refuses any path or symlink that leaves
    `destination`. No file is executable.
    """
    links = []
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            path = destination / _checked(member.name)
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
            elif member.isreg():
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "xb") as file:
                    shutil.copyfileobj(archive.extractfile(member), file)
            elif member.issym():
                links.append((path, member.linkname))
            else:
                raise CannotRun(f"{member.name} isn't a file, a directory or a symlink")
    while stream.read(tarfile.RECORDSIZE):
        pass

    # Links come last, so that no file is written through one.
    for path, target in links:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)
    root = os.path.realpath(destination)
    for path, target in links:
        if not Path(_resolved(path)).is_relative_to(root):
            raise CannotRun(f"the symlink {path.relative_to(destination)} points outside the tree, at {target}")


def _checked(name: str) -> str:
    # A tool that runs git inside the tree would obey the settings in a .git directory.
    if any(part in ("", ".", "..") or part.casefold() == ".git" for part in name.split("/")):
        raise CannotRun(f"unsafe path in the tree: {name}")
    return name


def _resolved(link: Path) -> str:
    try:
        return os.path.realpath(link, strict=True)
    except FileNotFoundError:
        return os.path.realpath(link)

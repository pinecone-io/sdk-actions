"""Finds the two commits a pull request compares, and its baseline."""

import base64
import os
from dataclasses import dataclass
from pathlib import Path

from driver import lines
from driver.errors import CannotRun
from driver.repository import git

ACKNOWLEDGMENT_LABEL = "breaking-change"

_HEAD = "refs/api-compat/head"
_MERGE = "refs/api-compat/merge"
_BASE = "refs/api-compat/base"


@dataclass(frozen=True)
class PullRequest:
    number: int
    base: str
    default_branch: str
    acknowledged: bool

    @classmethod
    def from_event(cls, event: dict) -> "PullRequest":
        try:
            pull_request = event["pull_request"]
            labels = {label["name"] for label in pull_request["labels"]}
            return cls(
                number=int(pull_request["number"]),
                base=pull_request["base"]["ref"],
                default_branch=event["repository"]["default_branch"],
                acknowledged=ACKNOWLEDGMENT_LABEL in labels,
            )
        except KeyError as error:
            raise CannotRun(f"this event isn't about a pull request: it has no {error}") from None

    def line(self, release_lines: dict[str, dict]) -> str:
        """The release line this pull request belongs to."""
        for branch in (self.base, self.default_branch):
            matches = [name for name, settings in release_lines.items() if settings.get("branch") == branch]
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise CannotRun(f"{lines.PATH} gives the branch {branch} to {' and '.join(sorted(matches))}")
        raise CannotRun(f"{lines.PATH} has no line for {self.base} or {self.default_branch}")


class Remote:
    """The repository that hosts the pull request."""

    def __init__(self, clone: Path, url: str, token: str):
        self._clone = clone
        self._url = url
        self._credentials = _credentials(token) if token else {}

    def sides(self, pull_request: PullRequest) -> tuple[str, str]:
        """Fetch the old and new commits of a pull request, without checking either out."""
        shallow = self._git("rev-parse", "--is-shallow-repository") == "true"
        pulls = f"refs/pull/{pull_request.number}"
        wanted = [f"+{pulls}/head:{_HEAD}"]
        has_merge = bool(self._git("ls-remote", self._url, f"{pulls}/merge"))
        if has_merge:
            wanted.append(f"+{pulls}/merge:{_MERGE}")
        self._fetch(*(["--depth=2"] if shallow else []), refspecs=wanted)
        head = self._git("rev-parse", "--verify", _HEAD)
        if has_merge:
            merge, *parents = self._git("rev-list", "--parents", "--max-count=1", _MERGE).split()
            # GitHub keeps the last test merge it could make, which can be of an older head.
            if parents[1:] == [head]:
                return parents[0], merge

        wanted = [f"+{pulls}/head:{_HEAD}", f"+refs/heads/{pull_request.base}:{_BASE}"]
        self._fetch(*(["--unshallow"] if shallow else []), refspecs=wanted)
        return self._git("merge-base", _BASE, _HEAD), self._git("rev-parse", "--verify", _HEAD)

    def _fetch(self, *options: str, refspecs: list[str]) -> None:
        self._git("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", *options, self._url, *refspecs)

    def _git(self, *arguments: str) -> str:
        return git(self._clone, *arguments, extra_environment=self._credentials)


def _credentials(token: str) -> dict[str, str]:
    """Git settings that send the token, kept out of the command line and off the disk."""
    first = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
    header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    # An empty value drops the header that a checkout with saved credentials would also send.
    values = ("", f"AUTHORIZATION: basic {header}")
    settings = {"GIT_CONFIG_COUNT": str(first + len(values))}
    for index, value in enumerate(values, start=first):
        settings[f"GIT_CONFIG_KEY_{index}"] = "http.extraHeader"
        settings[f"GIT_CONFIG_VALUE_{index}"] = value
    return settings

#!/usr/bin/env python3
"""Fetch the commits of the pull request that started this workflow run.

Appends `old`, `new`, `baseline`, `acknowledged` and `number` to the step's
outputs. action.yml runs this, and compare.py does the comparing.
"""

import sys

if sys.version_info < (3, 11):
    print("pull_request.py needs Python 3.11 or later", file=sys.stderr)
    sys.exit(2)

import json
import os
import tempfile
from pathlib import Path

from driver import config, lines
from driver.failure import guard
from driver.pull_request import PullRequest, Remote
from driver.repository import Repository, git


def main() -> int:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    pull_request = PullRequest.from_event(event)

    release_lines = lines.load(root)
    with tempfile.TemporaryDirectory() as temporary:
        published = Repository(root, config.load(root).publishing_repository, Path(temporary) / "scratch.git")
        baseline = lines.baseline(pull_request.line(release_lines), release_lines, published.release_tags)
    remote = Remote(
        root, os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"], os.environ.get("TOKEN", "")
    )
    old, new = remote.sides(pull_request)

    outputs = {
        "old": old,
        "new": new,
        "baseline": baseline,
        "acknowledged": str(pull_request.acknowledged).lower(),
        "number": pull_request.number,
    }
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        file.writelines(f"{name}={value}\n" for name, value in outputs.items())
    return 0


if __name__ == "__main__":
    sys.exit(guard(main, Path(os.environ["GITHUB_STEP_SUMMARY"])))

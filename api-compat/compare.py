#!/usr/bin/env python3
"""Compare the public API of two revisions of the repo in the current directory.

README.md documents the report, the exit codes and the engine that does the
comparing.
"""

import sys

COULD_NOT_RUN = 2

if sys.version_info < (3, 11):
    print("compare.py needs Python 3.11 or later", file=sys.stderr)
    sys.exit(COULD_NOT_RUN)

import argparse
import tempfile
import traceback
from pathlib import Path

from driver import config, log, report
from driver.comparison import Comparer, Comparison
from driver.engine import COMPATIBLE
from driver.errors import CannotRun
from driver.judgment import judge_change
from driver.repository import Repository, git


def main(arguments: list[str]) -> int:
    options = _parser().parse_args(arguments)
    try:
        if options.json:
            options.json.unlink(missing_ok=True)
        return _run(options)
    except (CannotRun, OSError) as error:
        reason = str(error)
    except Exception:
        reason = f"this is a bug in the driver\n{traceback.format_exc()}"
    log.say(f"the comparison couldn't run: {reason}")
    try:
        if options.json:
            options.json.unlink(missing_ok=True)
    except OSError as error:
        log.say(f"can't remove the JSON: {error}")
    try:
        if options.summary:
            options.summary.write_text(report.could_not_run(reason), encoding="utf-8")
    except OSError as error:
        log.say(f"can't write the summary: {error}")
    return COULD_NOT_RUN


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0], allow_abbrev=False)
    parser.add_argument("--from", dest="old", metavar="REV", required=True, help="the old side")
    parser.add_argument("--to", dest="new", metavar="REV", required=True, help="the new side")
    parser.add_argument("--baseline", metavar="TAG", required=True, help="the release that decides what has shipped")
    parser.add_argument("--fail-on-breaking", action="store_true", help="exit 1 on an unacknowledged breaking row")
    parser.add_argument("--acknowledged", action="store_true", help="a maintainer accepted the breaking rows")
    parser.add_argument("--summary", type=Path, metavar="FILE", help="write the report here, as Markdown")
    parser.add_argument("--json", type=Path, metavar="FILE", help="write the rows here, as JSON")
    return parser


def _run(options: argparse.Namespace) -> int:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    settings = config.load(root)
    with tempfile.TemporaryDirectory(prefix="api-compat-") as temporary:
        workspace = Path(temporary).resolve()
        repository = Repository(root, settings.publishing_repository, workspace / "scratch.git")
        comparison = Comparer(settings, repository, workspace).compare_change(
            options.old, options.new, options.baseline
        )

    judgment = judge_change(comparison.rows, options.fail_on_breaking, options.acknowledged)
    _print_rows(comparison)
    if options.json:
        options.json.write_text(report.rows_json(comparison), encoding="utf-8")
    if options.summary:
        summary = report.markdown(comparison, judgment, settings.cannot_see)
        options.summary.write_text(summary, encoding="utf-8")
    return int(judgment.fails)


def _print_rows(comparison: Comparison) -> None:
    for row in comparison.rows:
        if row.classification != COMPATIBLE:
            log.say(f"{row.classification}: {' '.join(row.name.split())} ({' '.join(row.rule.split())})")
    log.say(f"{len(comparison.rows)} rows, {comparison.dropped} dropped because the name doesn't differ from the baseline")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

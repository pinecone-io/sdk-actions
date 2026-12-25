#!/usr/bin/env python3
"""Compare the public API of two revisions of the repo in the current directory.

README.md documents the report, the exit codes and the engine that does the
comparing.
"""

import sys

if sys.version_info < (3, 11):
    print("compare.py needs Python 3.11 or later", file=sys.stderr)
    sys.exit(2)

import argparse
import tempfile
from pathlib import Path

from driver import accepted, annotations, config, lines, log, report
from driver.comparison import Comparer, Comparison
from driver.engine import COMPATIBLE
from driver.failure import guard
from driver.judgment import Judgment, judge_change, judge_release
from driver.repository import Repository, git


def main(arguments: list[str]) -> int:
    options = _parse(arguments)

    def compare() -> int:
        if options.json:
            options.json.unlink(missing_ok=True)
        return _run(options)

    return guard(compare, options.summary, options.json)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0], allow_abbrev=False)
    parser.add_argument("--to", dest="new", metavar="REV", required=True, help="the new side")
    parser.add_argument("--summary", type=Path, metavar="FILE", help="write the report here, as Markdown")
    parser.add_argument("--json", type=Path, metavar="FILE", help="write the rows here, as JSON")
    parser.add_argument(
        "--annotations", action="store_true", help="print a GitHub annotation for each breaking and review row"
    )
    change = parser.add_argument_group("to compare the two sides of a change")
    change.add_argument("--from", dest="old", metavar="REV", help="the old side")
    change.add_argument("--baseline", metavar="TAG", help="the release that decides what has shipped")
    change.add_argument("--fail-on-breaking", action="store_true", help="exit 1 on an unacknowledged breaking row")
    change.add_argument("--acknowledged", action="store_true", help="a maintainer accepted the breaking rows")
    release = parser.add_argument_group("to compare a release line with its last release")
    release.add_argument("--release", action="store_true", help="compare a release instead of a change")
    release.add_argument("--line", metavar="LINE", help="the release line, such as 4.x")
    release.add_argument("--release-version", metavar="X.Y.Z", help="the version being published")
    release.add_argument("--accepted", type=Path, metavar="FILE", help="the accepted breaks, one `name - reason` a line")
    return parser


def _parse(arguments: list[str]) -> argparse.Namespace:
    parser = _parser()
    options = parser.parse_args(arguments)
    change = {"--from": options.old, "--baseline": options.baseline}
    gate = {"--fail-on-breaking": options.fail_on_breaking, "--acknowledged": options.acknowledged}
    release = {"--release-version": options.release_version, "--accepted": options.accepted}
    if options.release:
        needed, refused = {"--line": options.line}, change | gate
    else:
        needed, refused = change, {"--line": options.line} | release
    for name, value in needed.items():
        if not value:
            parser.error(f"{name} is required {'with' if options.release else 'without'} --release")
    for name, value in refused.items():
        if value is not None and value is not False:
            parser.error(f"{name} can't be used {'with' if options.release else 'without'} --release")
    return options


def _run(options: argparse.Namespace) -> int:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
    settings = config.load(root)
    with tempfile.TemporaryDirectory(prefix="api-compat-") as temporary:
        workspace = Path(temporary).resolve()
        repository = Repository(
            root, settings.publishing_repository, workspace / "scratch.git", with_history=options.release
        )
        comparer = Comparer(settings, repository, workspace)
        if options.release:
            comparison, judgment = _compare_release(options, comparer, repository)
        else:
            comparison = comparer.compare_change(options.old, options.new, options.baseline)
            judgment = judge_change(comparison.rows, options.fail_on_breaking, options.acknowledged)

    _print_rows(comparison)
    if options.annotations:
        for line in annotations.lines(comparison, judgment):
            print(line)
    log.say(judgment.explanation)
    for name in judgment.stale:
        log.say(f"stale accepted entry: {name}")
    if options.json:
        options.json.write_text(report.rows_json(comparison, judgment), encoding="utf-8")
    if options.summary:
        summary = report.markdown(comparison, judgment, settings.cannot_see)
        options.summary.write_text(summary, encoding="utf-8")
    return int(judgment.fails)


def _compare_release(
    options: argparse.Namespace, comparer: Comparer, repository: Repository
) -> tuple[Comparison, Judgment]:
    breaks = accepted.load(options.accepted) if options.accepted else {}
    version = options.release_version
    publishing = lines.major_of_version(version) if version is not None else None
    tag = lines.baseline(options.line, lines.load(repository.root), repository.release_tags)
    comparison = comparer.compare_release(tag, options.new)
    return comparison, judge_release(comparison.rows, lines.major_of_tag(tag), publishing, breaks)


def _print_rows(comparison: Comparison) -> None:
    for row in comparison.rows:
        if row.classification != COMPATIBLE:
            log.say(f"{row.classification}: {' '.join(row.name.split())} ({' '.join(row.rule.split())})")
    dropped = ""
    if comparison.dropped is not None:
        dropped = f", {comparison.dropped} dropped because the name doesn't differ from the baseline"
    log.say(f"rows: {len(comparison.rows)}{dropped}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Turns every way a command can fail into the exit code that says it couldn't run."""

import traceback
from collections.abc import Callable
from pathlib import Path

from driver import log, report
from driver.errors import CannotRun

COULD_NOT_RUN = 2


def guard(command: Callable[[], int], summary: Path | None, rows: Path | None = None) -> int:
    """Run a command and return its exit code. A failure explains itself in `summary` and removes `rows`.

    Python's own exit code for a crash, 1, would read as a breaking change.
    """
    try:
        return command()
    except (CannotRun, OSError) as error:
        reason = str(error)
    except Exception:
        reason = f"this is a bug in the driver\n{traceback.format_exc()}"
    log.say(f"the comparison couldn't run: {reason}")
    try:
        if rows:
            rows.unlink(missing_ok=True)
    except OSError as error:
        log.say(f"can't remove the JSON: {error}")
    try:
        if summary:
            summary.write_text(report.could_not_run(reason), encoding="utf-8")
    except OSError as error:
        log.say(f"can't write the summary: {error}")
    return COULD_NOT_RUN

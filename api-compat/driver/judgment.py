"""Decides whether a comparison fails the run."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from driver.engine import BREAKING, Row


@dataclass(frozen=True)
class Judgment:
    failing: tuple[Row, ...]
    breaking_groups: tuple[tuple[str, tuple[Row, ...]], ...]
    explanation: str
    accepted: Mapping[str, str] = field(default_factory=dict)
    stale: tuple[str, ...] = ()

    @property
    def fails(self) -> bool:
        return bool(self.failing or self.stale)


def judge_change(rows: tuple[Row, ...], fail_on_breaking: bool, acknowledged: bool) -> Judgment:
    breaking = tuple(row for row in rows if row.classification == BREAKING)
    if acknowledged:
        groups = (("Breaking", ()), ("Acknowledged", breaking))
    else:
        groups = (("Breaking", breaking),)

    if not breaking:
        explanation = "Nothing fails this run."
    elif acknowledged:
        explanation = "The breaking rows are acknowledged, so they don't fail this run."
    elif not fail_on_breaking:
        explanation = "Breaking rows are reported and don't fail this run."
    else:
        return Judgment(breaking, groups, "This run fails, because a breaking row isn't acknowledged.")
    return Judgment((), groups, explanation)


def judge_release(
    rows: tuple[Row, ...], baseline_major: int, publishing_major: int | None, accepted: Mapping[str, str]
) -> Judgment:
    """Without a version to publish, only a stale entry fails the run."""
    breaking = tuple(row for row in rows if row.classification == BREAKING)
    stale = tuple(sorted(accepted.keys() - {row.name for row in rows}))
    unaccepted = tuple(row for row in breaking if row.name not in accepted)
    failing = ()
    if publishing_major is not None and publishing_major > baseline_major:
        groups = (("Breaking, needs a migration-guide entry", breaking),)
        explanation = "This is a new major version, so breaking rows don't fail it."
    else:
        groups = (("Breaking", unaccepted), ("Accepted", tuple(row for row in breaking if row.name in accepted)))
        if not unaccepted:
            explanation = "Every breaking row is accepted." if breaking else "Nothing breaks callers."
        elif publishing_major is None:
            explanation = "Breaking rows are reported and don't fail this run, because it publishes no version."
        else:
            failing = unaccepted
            explanation = "This run fails, because a breaking row has no accepted entry."
    if stale:
        explanation += " This run fails, because an accepted entry matches no row."
    return Judgment(failing, groups, explanation, accepted, stale)

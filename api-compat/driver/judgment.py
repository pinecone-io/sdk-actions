"""Decides whether a comparison fails the run."""

from dataclasses import dataclass

from driver.engine import BREAKING, Row


@dataclass(frozen=True)
class Judgment:
    failing: tuple[Row, ...]
    breaking_groups: tuple[tuple[str, tuple[Row, ...]], ...]
    explanation: str

    @property
    def fails(self) -> bool:
        return bool(self.failing)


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

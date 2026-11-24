"""The status report crashkeep, crashsieve and devicepull each print as JSON.

A report holds a tool's rows and its reasons, or is marked off: an agent the user switched
off reports exit 0 with the verdict `off` and no reasons (`off_report`). A `Reason` is
"needs attention" or "cannot judge", and a report's exit code follows its worst reason: 2
when any cannot judge, else 1 when any needs attention, else 0. `report_json` prints the
report as the one JSON object `--mode status --format json` writes, for a program (a client
such as a menu-bar app) rather than a person: one line of ASCII, its keys always in the same order.
`report_from_lines` maps a tool's existing text verdict, its exit code and the lines it
printed, onto a report, so a tool can answer in JSON before it gathers rows of its own; any
notes it printed after them, which never change its code, become `discovery` rows.

Entry point assumptions: imported only, with this folder on `sys.path`, as each command's
bounded library lookup puts it there. Standard library only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

#: The version of the status JSON object `report_json` builds.
JSON_FORMAT: Final = 1
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
EXIT_HEALTHY, EXIT_ATTENTION, EXIT_CANNOT_JUDGE = 0, 1, 2
#: The verdict each exit code prints as; a reason's kind is the verdict of its code.
_VERDICTS: Final = {
    EXIT_HEALTHY: "healthy",
    EXIT_ATTENTION: NEEDS_ATTENTION,
    EXIT_CANNOT_JUDGE: CANNOT_JUDGE,
}
#: The verdict and summary of an agent the user switched off; its exit code is 0.
OFF_VERDICT: Final = "off"
OFF_SUMMARY: Final = "off (switched off)"
#: The row label a healthy text verdict's lines are shown under.
STATUS_LABEL: Final = "status"
#: The row label each note given to `report_from_lines` is shown under.
NOTE_LABEL: Final = "discovery"

Row = tuple[str, str]


@dataclass(frozen=True)
class Reason:
    """One thing wrong: its kind (`NEEDS_ATTENTION` or `CANNOT_JUDGE`) and its text."""

    kind: str
    text: str

    def __post_init__(self) -> None:
        """Refuse any kind the JSON does not name."""
        if self.kind not in (NEEDS_ATTENTION, CANNOT_JUDGE):
            raise ValueError(f"reason kind must be one of two, not {self.kind!r}")


@dataclass(frozen=True)
class StatusReport:
    """What a tool's status shows: whose it is, the rows, the reasons, and whether off.

    `off` marks an agent the user switched off on purpose: it exits 0 with the verdict
    `off`, and carries no reasons, since nothing is wrong with a choice.
    """

    tool: str
    rows: tuple[Row, ...]
    reasons: tuple[Reason, ...]
    off: bool = False

    def __post_init__(self) -> None:
        """Refuse an off report with reasons: its exit code would contradict its verdict."""
        if self.off and self.reasons:
            raise ValueError("an off report carries no reasons")

    @property
    def exit_code(self) -> int:
        """2 when any reason cannot judge, else 1 when any needs attention, else 0."""
        kinds = {reason.kind for reason in self.reasons}
        if CANNOT_JUDGE in kinds:
            return EXIT_CANNOT_JUDGE
        return EXIT_ATTENTION if kinds else EXIT_HEALTHY

    @property
    def verdict(self) -> str:
        """``off`` for a switched-off agent, else the verdict its exit code names."""
        return OFF_VERDICT if self.off else _VERDICTS[self.exit_code]


def off_report(tool: str, rows: tuple[Row, ...] = ()) -> StatusReport:
    """The report of an agent the user switched off: exit 0, verdict ``off``."""
    return StatusReport(tool, rows, (), off=True)


def _summary(report: StatusReport) -> str:
    """`OFF_SUMMARY` when off, else the first reason's text, else the verdict."""
    if report.off:
        return OFF_SUMMARY
    return report.reasons[0].text if report.reasons else report.verdict


def report_json(report: StatusReport) -> str:
    """`report` as one line of ASCII JSON; the summary is the first reason, or the verdict.

    An off report's summary is `OFF_SUMMARY`. ASCII escapes keep any text's line breaks
    and non-ASCII letters inside the one line.
    """
    reasons = [{"kind": reason.kind, "text": reason.text} for reason in report.reasons]
    made = {
        "format": JSON_FORMAT,
        "tool": report.tool,
        "exit_code": report.exit_code,
        "verdict": report.verdict,
        "summary": _summary(report),
        "rows": [[label, value] for label, value in report.rows],
        "reasons": reasons,
    }
    return json.dumps(made, ensure_ascii=True)


# fuzz-target
def report_from_lines(
    tool: str, code: int, lines: Sequence[str], *, notes: Sequence[str] = ()
) -> StatusReport:
    """A tool's text verdict, exit `code`, printed `lines` and `notes`, as a report.

    Code 0 shows each line as a `status` row; code 1 makes each a needs-attention reason,
    and code 2 a cannot-judge one. A failing code with no lines gets one reason naming the
    code, so the report's exit code is always the tool's. Each note is a `NOTE_LABEL` row,
    after any `status` rows, whatever the code.

    :raises ValueError: `code` is not 0, 1 or 2.
    """
    if code not in _VERDICTS:
        raise ValueError(f"status exit code must be 0, 1 or 2, not {code}")
    noted = tuple((NOTE_LABEL, note) for note in notes)
    if code == EXIT_HEALTHY:
        status = tuple((STATUS_LABEL, line) for line in lines)
        return StatusReport(tool, status + noted, ())
    texts = list(lines) or [f"status gave exit {code} with no reason printed"]
    kind = _VERDICTS[code]
    return StatusReport(tool, noted, tuple(Reason(kind, text) for text in texts))

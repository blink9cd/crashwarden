"""The status report crashkeep, crashsieve and devicepull each print as JSON.

The report itself is `status_report`'s, re-exported here: a tool's rows and its reasons,
printed as the one JSON object `--mode status --format json` writes, for a program (a client
such as a menu-bar app) rather than a person. This module adds `report_from_lines`, which
maps a tool's text verdict, its exit code and the lines it printed, onto a report. Reads
that only ran out of time are given apart from the verdict's own lines, and exit 75 when
they are all that is wrong. Any notes the tool printed after its lines, which never change
its code, become `discovery` rows.

`marked_json` prints a report with what a tray needs to keep a seen problem quiet: each
reason's `cause`, which names the failure and nothing that moves by itself, and whether the
answer is `partial`, so a problem it leaves out is not taken for one that went away.

`text_lines` orders the text form: the lines, then failed launchd reads, late reads, and
notes, each under a heading, since a reader takes any other line of a failing status for a reason it fails.
Such a reader knows a failure by its line alone, so a line that sums up several is printed as
one for each.

Entry point assumptions: imported only, with this folder and `status_report`'s on
`sys.path`, as each command's bounded library lookup puts them there.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from status_report import (
    CANNOT_JUDGE,
    EXIT_ATTENTION,
    EXIT_CANNOT_JUDGE,
    EXIT_HEALTHY,
    EXIT_TIMED_OUT,
    JSON_FORMAT,
    NEEDS_ATTENTION,
    OFF_SUMMARY,
    OFF_VERDICT,
    Reason,
    Row,
    StatusReport,
    off_report,
    report_json,
)

__all__ = [
    "CANNOT_JUDGE",
    "EXIT_ATTENTION",
    "EXIT_CANNOT_JUDGE",
    "EXIT_HEALTHY",
    "EXIT_TIMED_OUT",
    "JSON_FORMAT",
    "NEEDS_ATTENTION",
    "NOTE_LABEL",
    "OFF_SUMMARY",
    "OFF_VERDICT",
    "STATUS_LABEL",
    "TRAY_REINSTALL",
    "UNREAD_HEADING",
    "UNREAD_ONLY",
    "LATE_HEADING",
    "Mark",
    "NOTES_HEADING",
    "Reason",
    "Row",
    "StatusReport",
    "headline",
    "marked_json",
    "off_report",
    "report_from_lines",
    "report_json",
    "steady_error",
    "text_lines",
]

#: The row label a healthy text verdict's lines are shown under.
STATUS_LABEL: Final = "status"
#: The row label each note given to `report_from_lines` is shown under.
NOTE_LABEL: Final = "discovery"
#: The reason kind each failing exit code's lines become.
_KINDS: Final = {
    EXIT_ATTENTION: NEEDS_ATTENTION,
    EXIT_CANNOT_JUDGE: CANNOT_JUDGE,
    EXIT_TIMED_OUT: CANNOT_JUDGE,
}
#: The text form's headings over what is no reason: launchd reads that failed, reads that ran
#: out of time, and notes. Readers of the text know each by these exact words, and take either
#: kind of read for a partial answer (`agent_status`).
UNREAD_HEADING: Final = "Could not read:"
LATE_HEADING: Final = "Ran out of time:"
NOTES_HEADING: Final = "Notes:"
_HEADINGS: Final = (UNREAD_HEADING, LATE_HEADING, NOTES_HEADING)
#: The reason printed ahead of a failed launchd read that is all that is wrong.
UNREAD_ONLY: Final = "launchd could not be read"
#: The random part of an `atomic_write` staging file's name, which an error may quote.
_STAGING_TOKEN: Final = re.compile(r"\.[0-9a-f]{16}(?=\.partial)")

#: How a line's end says the agent must be installed again, for a person at a command line.
_REINSTALL: Final = re.compile(
    r"(?:run --mode install again(?: to start the clock)?|reinstall it)$"
)
#: The same for a tray, whose user is never sent to a terminal.
TRAY_REINSTALL: Final = "open Setup in Crashwarden to reinstall it"


@dataclass(frozen=True)
class Mark:
    """What a program is told about one reason beside its text.

    `cause` names the failure: the same words while the same thing is wrong, so it holds no
    age, no size, and no random name, and different words when something else is.
    """

    cause: str
    #: The cause of each failure a line sums up, when there are several: a client keeps each
    #: quiet on its own, so one that clears never brings back the rest. Empty for one failure.
    causes: tuple[str, ...] = ()
    #: The id of the device whose own snooze clears the reason, else empty.
    snooze: str = ""
    #: What the text form prints in place of a line that sums up several failures: a line for
    #: each. Empty to print the line itself.
    lines: tuple[str, ...] = ()


def text_lines(
    lines: Sequence[str],
    *,
    marks: Mapping[str, Mark] = MappingProxyType({}),
    unread: Sequence[str] = (),
    late: Sequence[str] = (),
    notes: Sequence[str] = (),
) -> tuple[str, ...]:
    """`lines`, then `unread`, `late` and `notes`, each under its heading when it has any.

    A line whose mark in `marks` has `lines` is printed as those. `unread` lines are launchd reads that failed. They fail the status, so with no other
    line `UNREAD_ONLY` leads them.
    """
    said = [
        each
        for line in lines
        for each in (marks[line].lines if line in marks else ()) or (line,)
    ]
    if unread and not said:
        said = [UNREAD_ONLY]
    for heading, group in zip(_HEADINGS, (unread, late, notes), strict=True):
        if group:
            said += [heading, *group]
    return tuple(said)


def _is_heading(line: str) -> bool:
    """Whether `line` is a bare heading or `<tool>: <heading>`."""
    if line in _HEADINGS:
        return True
    prefix, sep, rest = line.partition(": ")
    return bool(sep and prefix and rest in _HEADINGS)


def headline(text: str) -> str:
    """The first line of a tool's printed status that is not one of the headings, or ""."""
    lines = text.splitlines()
    return next(
        (line for line in lines if not _is_heading(line)),
        "",
    )


def steady_error(text: str) -> str:
    """`text`, an error's words, without the random part of a staging file's name."""
    return _STAGING_TOKEN.sub("", text)


def _for_tray(text: str) -> str:
    """`text` with its command for a reinstall in a tray's words."""
    return _REINSTALL.sub(TRAY_REINSTALL, text)


def marked_json(
    report: StatusReport,
    marks: Mapping[str, Mark] = MappingProxyType({}),
    *,
    partial: bool = False,
    unreachable: Sequence[str] = (),
) -> str:
    """`report_json`'s object with each reason's cause added, for a tray.

    `marks` gives the mark of a reason by its text; one with none is its own cause. A
    timed-out reason has no cause and is `late` instead, since slowness is no failure. The
    object is `partial` when `partial` says so or any reason is late: some check behind it
    was not made, so nothing may be read into a reason that is missing. `unreachable` names
    the devices whose last attempt did not reach them: that much and no more was not looked
    at, so only a missing reason of one of theirs says nothing. A line that asks for a
    reinstall says where to do it in the app, not which command does.
    """
    made = json.loads(report_json(report))
    made["summary"] = _for_tray(made["summary"])
    for entry, reason in zip(made["reasons"], report.reasons, strict=True):
        entry["text"] = _for_tray(reason.text)
        if reason.timed_out:
            entry["late"] = True
            continue
        mark = marks.get(reason.text, Mark(reason.text))
        entry["cause"] = mark.cause
        if mark.causes:
            entry["causes"] = list(mark.causes)
        if mark.snooze:
            entry["snooze"] = mark.snooze
    if partial or any(reason.timed_out for reason in report.reasons):
        made["partial"] = True
    if unreachable:
        made["unreachable"] = list(unreachable)
    return json.dumps(made, ensure_ascii=True)


# fuzz-target
def report_from_lines(
    tool: str,
    code: int,
    lines: Sequence[str],
    *,
    notes: Sequence[str] = (),
    late: Sequence[str] = (),
) -> StatusReport:
    """A tool's text verdict, exit `code`, printed `lines` and `notes`, as a report.

    Code 0 shows each line as a `status` row; code 1 makes each a needs-attention reason,
    code 2 a cannot-judge one, and code 75 a timed-out one. Each `late` line is a timed-out
    reason after them, which never decides a code of 1 or 2. A failing code with no lines
    gets one reason naming the code, so the report's exit code is always the tool's. Each
    note is a `NOTE_LABEL` row, after any `status` rows, whatever the code.

    :raises ValueError: `code` is not 0, 1, 2 or 75, or it is 0 beside a late line.
    """
    noted = tuple((NOTE_LABEL, note) for note in notes)
    if code == EXIT_HEALTHY:
        if late:
            raise ValueError("a healthy status has no late reads")
        status = tuple((STATUS_LABEL, line) for line in lines)
        return StatusReport(tool, status + noted, ())
    if code not in _KINDS:
        raise ValueError(f"status exit code must be 0, 1, 2 or 75, not {code}")
    slow = code == EXIT_TIMED_OUT
    texts = list(lines)
    if not texts and not (slow and late):
        texts = [f"status gave exit {code} with no reason printed"]
    decided = [Reason(_KINDS[code], text, timed_out=slow) for text in texts]
    waited = [Reason(CANNOT_JUDGE, text, timed_out=True) for text in late]
    return StatusReport(tool, noted, (*decided, *waited))

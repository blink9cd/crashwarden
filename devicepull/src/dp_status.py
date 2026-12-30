"""Judge devicepull's health for `--mode status`: 0 healthy, 1 attention, 2 unjudged, 75 slow.

A device that cannot be reached is normal for a day or two (asleep, away, on another
network), so it only needs attention once it has had no successful copy for more than
`stale_days`. A device never copied counts from the latest of the install time, the time it
was added (`dp_added`), and its first attempt; one never attempted is pending, which is
healthy, until `stale_days` have passed since the later of the first two. So an agent that
never runs, or whose every run dies before the record is written, needs attention rather
than reading pending forever.
Never attempted with neither time recorded needs attention at once (install again to
start the clock); with the agent not installed at all, status cannot judge. A failure on
this Mac on the last attempt needs attention at once, as does a destination that is not a
folder, since a run then fails that device unless it can make the folder. So does an
installed plist whose daily time no longer matches the config's (`dp_agent.drift`). An
installed agent switched off in
launchd (`--mode disable`) is `off`, exit 0, decided by the caller before any of these is
judged (`off_verdict`), so `judge` never sees one. A launchd read that only ran out of time
is a late line, never a problem; one that failed any other way needs attention, printed
apart from the rest (`Verdict.unread`).

`judge` is pure: the caller gathers the facts (the agent's state from launchd, the record,
the destinations that are not folders, the time now) and prints the verdict's lines, each
spelled out by `dp_state.shown`. Each device is judged by `dp_status_device`, whose marks
name what a line is about for a tray; a line with none is its own cause.

Importing this module puts the shared libraries on `sys.path` first, through `dp_libs`, so
it imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import dp_libs

dp_libs.install(Path(__file__).resolve())

import cw_status  # noqa: E402 - findable only after dp_libs.install
from dp_config import Device  # noqa: E402 - after dp_libs, as the imports around it
from dp_snooze_view import FILE_ROW  # noqa: E402 - after dp_libs
from dp_state import read_install_time, read_last_run, read_time  # noqa: E402 - after dp_libs
from dp_state import RunRecord, shown  # noqa: E402 - after dp_libs
from dp_status_device import (  # noqa: E402 - after dp_libs
    ATTENTION,
    HEALTHY,
    SNOOZE_STALE,
    SNOOZED,
    StatusFacts,
    judged,
    mark,
    run_note,
    uncopied,
    unreachable,
)
from dp_status_rows import every_row  # noqa: E402 - after dp_libs
from launchd_agent import AgentState  # noqa: E402 - findable only after dp_libs.install

__all__ = ["SNOOZE_STALE", "StatusFacts", "Verdict", "judge"]

EXIT_HEALTHY = 0
EXIT_ATTENTION = 1
EXIT_UNJUDGED = 2
#: The failed read of an agent whose state launchd would not say.
STATE_UNKNOWN = "launchd's answer about the agent was unknown"
#: The one text line of a healthy verdict with nothing to list: every device switched off.
HEALTHY_SUMMARY = "healthy"
#: The label of a JSON row carrying a note: a snoozed device, said but not judged.
NOTE_LABEL = "note"
#: The JSON row of a status with no config, or with no device in it: nothing is wrong, there
#: is only nothing to judge yet.
SETUP_NONE = ("setup", "none")


@dataclass(frozen=True)
class Verdict:
    """The exit code and the lines to print; `off` marks a switched-off agent (exit 0).

    `notes` are said after the lines whatever the code, never judged: a snoozed device, when a
    failed run was, or why a stale device was not reached. `unread` are launchd reads that failed, which need attention as
    `lines` do and are printed apart from them.
    `rows` are the JSON rows the judgment adds: one `snooze <id>` row per device a client
    may snooze or unsnooze. `late` are reads that ran out of time, exit 75 when alone.
    `marks` holds the cause of each line that is not its own, and `partial` says judging
    ended early, so a problem not named here may still stand. `unreachable` names the
    devices the last attempt did not reach, whose earlier failures may still stand too.
    """

    code: int
    lines: tuple[str, ...]
    off: bool = False
    notes: tuple[str, ...] = ()
    rows: tuple[cw_status.Row, ...] = ()
    late: tuple[str, ...] = ()
    unread: tuple[str, ...] = ()
    marks: Mapping[str, cw_status.Mark] = dataclasses.field(default_factory=dict)
    partial: bool = False
    unreachable: tuple[str, ...] = ()


def _install_time(facts: StatusFacts, problems: list[str]) -> datetime | None:
    """The install time, or None; an install time that is not a time is a problem."""
    if facts.installed is None:
        return None
    installed = read_time(facts.installed)
    if installed is None:
        problems.append(
            f"the install time {facts.installed!r} cannot be read as a time; run "
            "--mode install again"
        )
    return installed


@dataclass
class _Found:
    """Each kind's lines over the agent, the destinations and every device, and the rows."""

    problems: list[str]
    healthy: list[str] = dataclasses.field(default_factory=list)
    notes: list[str] = dataclasses.field(default_factory=list)
    rows: list[cw_status.Row] = dataclasses.field(default_factory=list)
    marks: dict[str, cw_status.Mark] = dataclasses.field(default_factory=dict)

    def add(self, kind: str, line: str) -> None:
        """File `line` under `kind`."""
        {ATTENTION: self.problems, HEALTHY: self.healthy, SNOOZED: self.notes}[
            kind
        ].append(line)


def _lines(facts: StatusFacts) -> _Found:
    """What one walk over the agent, the destinations, and every device finds."""
    problems = [*facts.bad_destinations, *facts.agent_problems]
    if facts.snooze_problem:
        problems.append(facts.snooze_problem)
    installed = _install_time(facts, problems)
    found = _Found(problems, rows=[FILE_ROW] if facts.snooze_problem else [])
    devices = facts.record.devices if facts.record is not None else {}
    for device_id in facts.device_ids:
        entry = devices.get(device_id)
        kind, line, row = judged(device_id, entry, facts, installed)
        if not (facts.may_be_off and uncopied(device_id, entry, facts, installed)):
            found.add(kind, line)
            made = mark(device_id, entry, facts, installed)
            if made is not None:
                found.marks[shown(line)] = made
            note = run_note(device_id, entry, facts, installed)
            # A snoozed device's own line is a note, and says enough.
            if note is not None and kind == ATTENTION:
                found.notes.append(note)
        if row is not None:
            found.rows.append((f"snooze {device_id}", row))
    return found


def status_record(state: Path) -> RunRecord | None | Verdict:
    """The record in `state` (None before any run), or exit 1 when unreadable or malformed.

    devicepull writes the record itself, so one it cannot read is a fault to fix, not a
    state with nothing to judge yet: it needs attention, as crashkeep's does.
    """
    try:
        read = read_last_run(state)
    except OSError as exc:
        line = f"the record cannot be read: {exc}"
        return Verdict(EXIT_ATTENTION, (line,), partial=True)
    if read.malformed:
        line = "the record is malformed; the next run replaces it"
        return Verdict(EXIT_ATTENTION, (line,), partial=True)
    return read.record


def status_install_time(state: Path) -> str | None | Verdict:
    """The install time's text in `state` (None when never written), or exit 2 unreadable."""
    try:
        return read_install_time(state)
    except OSError as exc:
        return Verdict(EXIT_UNJUDGED, (f"the install time cannot be read: {exc}",))


def text_lines(verdict: Verdict) -> tuple[str, ...]:
    """The lines text status prints: the verdict's, else the healthy summary alone.

    Healthy has one line per device judged, so with every device switched off it has
    none, and status would print nothing at all; the summary stands in. The JSON form
    needs no stand-in, since its object always carries a verdict and a summary. Failed and
    late reads and notes stand under their headings (`cw_status.text_lines`).
    """
    lines = verdict.lines
    if not (lines or verdict.late or verdict.unread):
        lines = (HEALTHY_SUMMARY,)
    return cw_status.text_lines(
        lines,
        marks=verdict.marks,
        unread=verdict.unread,
        late=verdict.late,
        notes=verdict.notes,
    )


def off_verdict(rows: tuple[cw_status.Row, ...] = ()) -> Verdict:
    """The verdict of an agent switched off in launchd: `off`, exit 0, one summary line."""
    return Verdict(EXIT_HEALTHY, (cw_status.OFF_SUMMARY,), off=True, rows=rows)


def no_devices_verdict() -> Verdict:
    """The verdict of a config naming no device: healthy, said in one line and one row."""
    return Verdict(EXIT_HEALTHY, ("no devices are set up",), rows=(SETUP_NONE,))


def status_report(
    tool: str, verdict: Verdict, devices: Sequence[Device], state: Path
) -> cw_status.StatusReport:
    """The JSON report: one row per device, then the last pull, whatever the verdict.

    A client lists the devices from these rows, so they are there even when the agent is
    switched off or something needs attention. Each row's label comes from the types
    recorded in `state`.
    """
    rows = every_row(devices, state)
    if verdict.off:
        return cw_status.off_report(tool, rows + verdict.rows)
    report = cw_status.report_from_lines(
        tool, verdict.code, (*verdict.lines, *verdict.unread), late=verdict.late
    )
    notes = tuple((NOTE_LABEL, note) for note in verdict.notes)
    return dataclasses.replace(report, rows=rows + verdict.rows + report.rows + notes)


def status_json(
    tool: str, verdict: Verdict, devices: Sequence[Device], state: Path
) -> str:
    """`status_report` as the one JSON object, each problem with its cause."""
    return cw_status.marked_json(
        status_report(tool, verdict, devices, state),
        verdict.marks,
        partial=verdict.partial
        or verdict.code == EXIT_UNJUDGED
        or bool(verdict.unread),
        unreachable=verdict.unreachable,
    )


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into a verdict (`_verdict`) that names the devices out of reach."""
    return dataclasses.replace(_verdict(facts), unreachable=unreachable(facts))


def _verdict(facts: StatusFacts) -> Verdict:
    """The exit code and one line per finding, each spelled out.

    A switched-off agent never reaches here: the caller decides off first. With the agent
    absent, the agent problems (a plist that drifted) are kept ahead of the not-installed
    line, as crashkeep keeps its further reasons. An agent that
    `may_be_off` is not called missing, and no device is called uncopied. Late reads alone
    are exit 75; any other finding keeps its own code.
    """
    unread = tuple(shown(line) for line in facts.unread)
    if facts.agent is AgentState.ABSENT and not facts.may_be_off:
        kept = (*facts.agent_problems, "the launchd agent is not installed")
        lines = tuple(shown(line) for line in kept)
        return Verdict(EXIT_UNJUDGED, lines, unread=unread)
    if facts.agent is AgentState.UNKNOWN:
        unread += (STATE_UNKNOWN,)
    found = _lines(facts)
    notes = tuple(shown(line) for line in found.notes)
    rows = tuple((label, shown(value)) for label, value in found.rows)
    if found.problems or unread:
        lines = tuple(shown(line) for line in found.problems)
        return Verdict(
            EXIT_ATTENTION,
            lines,
            notes=notes,
            rows=rows,
            late=facts.late,
            unread=unread,
            marks=found.marks,
        )
    if facts.late:
        return Verdict(
            cw_status.EXIT_TIMED_OUT, (), notes=notes, rows=rows, late=facts.late
        )
    healthy = tuple(shown(f"healthy: {line}") for line in found.healthy)
    return Verdict(EXIT_HEALTHY, healthy, notes=notes, rows=rows)

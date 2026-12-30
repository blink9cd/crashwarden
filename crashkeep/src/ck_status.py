"""Judge crashkeep's health for `--mode status`: 0 healthy, 1 attention, 2 unjudged, 75 slow.

Nothing is ever deleted, so a growing archive is reported, not pruned: past `warn_size_mb` it
needs attention, which is how a crash loop gets noticed.

A run that dies before it records (its interpreter gone, an import failing, an unwritable
state folder, a run hung holding the lock) leaves the previous record standing, so a record
older than `STALE_AFTER` needs attention too: without it, every run could fail while status
still read healthy.

`judge` is pure: the caller gathers the facts (the agent's state from launchd, the last run's
record, the archive's size from `archive_bytes`, the time now, an unread launchd switch, and
config edits the installed plist has not taken) and prints
the verdict's lines. A switched-off agent never reaches `judge`: the caller reads launchd's
switch first and reports it off. Every line is spelled out by `ck_state.shown`, so a record
an earlier version wrote, before its failure lines were, cannot print a raw escape.

A launchd read that failed is a problem kept apart from the lines (`Verdict.unread`), since a
reader of the text must know the answer is partial. One that only ran out of time is a late
line, never a problem: 75 when nothing else is wrong, and any other finding keeps its own code. While `cw_agent.may_be_off` leaves
it open that the agent is switched off, it is not called missing, and a run overdue or never
recorded, which being off would explain, is not held against it.

On Windows the agent is the hourly task, which the caller names in `StatusFacts`, and the last
run is too old after three hours awake without another, since the task runs hourly, or after
`STALE_AFTER` once the PC has since been awake long enough to run it (`cw_windows`).

Beside its lines a verdict carries notes, which never change its exit code: the only note
is `discovery_note`, what the last run's discovery found and could not list.

A line whose words move while one failure lasts (a finish time, a size) carries a cause that
does not, in the verdict's `marks`, so a tray can keep a seen problem quiet. The one line for
every failed copy carries a cause for each, so one that clears never brings back the rest, and
`text_lines` prints it as one line for each, since a reader of the text knows a failure by its line.

Importing this module puts the shared libraries on `sys.path` first, through `ck_libs`, so it
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import math
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import ck_state  # noqa: E402 - kept beside the import that needs ck_libs
import cw_agent  # noqa: E402 - findable only after ck_libs.install
import cw_status  # noqa: E402 - findable only after ck_libs.install
import cw_windows  # noqa: E402 - findable only after ck_libs.install
from ck_state import (  # noqa: E402 - kept beside the import that needs ck_libs
    APP_SUPPORT_NAME,
    RunRecord,
    shown,
)
from launchd_agent import AgentState  # noqa: E402 - findable only after ck_libs.install

EXIT_HEALTHY = 0
EXIT_ATTENTION = 1
EXIT_UNJUDGED = 2
EXIT_TIMED_OUT = cw_status.EXIT_TIMED_OUT
_MB = 1024 * 1024
#: The over-size line prints MB to one decimal place.
_TENTHS = 10
#: The agent runs daily and at each login, so a record older than this means runs are
#: failing before they record; three days leaves room for a Mac asleep over a weekend.
#: Windows has the same limit, with a condition of its own (`cw_windows.stopped_by_clock`).
STALE_AFTER = cw_windows.STALE_AFTER
#: How the note names Application Support itself, recorded as `APP_SUPPORT_NAME`.
_APP_SUPPORT_SHOWN = "Application Support"
_HOUR_S = 60 * 60


@dataclass(frozen=True)
class StatusFacts:
    """What status judges: the agent's state, the last run, the archive's size, and now."""

    #: None when launchd did not answer in time; `late` then says so.
    agent: AgentState | None
    record: RunRecord | None
    archive_bytes: int
    warn_size_mb: int
    #: Timezone-aware, as the run's own clock is, so the record's age is one subtraction.
    now: datetime
    #: True when the record file is there but malformed, so `record` is None.
    record_malformed: bool = False
    #: Further reasons the caller found, one line for each config edit the installed plist
    #: has not taken (`ck_agent.drift`).
    attention: tuple[str, ...] = ()
    #: One line per launchd read that failed for any reason but its time limit.
    unread: tuple[str, ...] = ()
    #: The lines about the sources the last run could not read, each with its
    #: cause, when the caller words them, as on Windows; None has them worded here from the
    #: record.
    run_unread: tuple[tuple[str, str], ...] | None = None
    #: One line per launchd read that ran out of time.
    late: tuple[str, ...] = ()
    #: Whether the switch's read is one of them; the state's alone leaves nothing open.
    switch_late: bool = False
    #: How the line about a missing agent names it.
    agent_name: str = "the launchd agent"
    #: The seconds the PC has been awake since the last run; None when that is not known.
    awake_since_run: int | None = None
    #: The seconds this boot has been awake; None where that is not known, as on macOS.
    boot_awake_s: int | None = None

    @property
    def may_be_off(self) -> bool:
        """Whether launchd left it open that the agent is off (`cw_agent.may_be_off`)."""
        return cw_agent.may_be_off(self.agent, switch_late=self.switch_late)


@dataclass(frozen=True)
class Verdict:
    """The exit code, the lines to print, and notes, which never change the code."""

    code: int
    lines: tuple[str, ...]
    #: Printed after the lines, each spelled out; a JSON report shows each as a row.
    notes: tuple[str, ...] = ()
    #: Printed after the lines: reads that ran out of time. Alone, they are exit 75.
    late: tuple[str, ...] = ()
    #: Launchd reads that failed: they need attention as `lines` do, and are printed apart.
    unread: tuple[str, ...] = ()
    #: The cause of each line whose words move while its failure lasts, by the line.
    marks: Mapping[str, cw_status.Mark] = field(default_factory=dict)
    #: Whether judging ended early, so a problem not named here may still stand.
    partial: bool = False


#: A problem's line, and what it is known by: the line itself where nothing in it moves.
_Problem = tuple[str, cw_status.Mark]


def _own(line: str) -> _Problem:
    """A problem whose line is its own cause."""
    return line, cw_status.Mark(line)


def file_bytes(path: Path) -> int:
    """The size of `path` if it is a regular file, without following a symlink; else 0.

    A file the walk listed can vanish before this stat, and an entry can refuse it: either
    is 0 bytes rather than an error, because status reports on the archive and must not
    fail on a race with a run that is writing to it.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    return info.st_size if stat.S_ISREG(info.st_mode) else 0


def archive_bytes(archive: Path) -> int:
    """Total size of every regular file under `archive`.

    - A missing archive (no run has kept anything yet) is 0 bytes: the walk yields nothing.
    - Symlinks are never followed out of the archive: a linked folder is not descended
      (`followlinks=False`) and a linked file counts as nothing (`file_bytes` uses lstat).
      The archive path itself is the folder you configured and is resolved as given.
    - A subfolder that cannot be listed is skipped, not raised: `os.walk` ignores listing
      errors by default, so the rest of the archive is still summed.
    - A file vanishing mid-walk counts as 0 bytes (`file_bytes`).
    """
    total = 0
    for folder, _dirs, files in os.walk(archive, followlinks=False):
        total += sum(file_bytes(Path(folder, name)) for name in files)
    return total


def _mb_rounded_up(size: int) -> float:
    """`size` in MB, rounded up to one decimal, so a size over the warning never prints at it."""
    return math.ceil(size * _TENTHS / _MB) / _TENTHS


def saved_summary(record: RunRecord | None) -> str | None:
    """Concise summary of retired and deleted archived reports, or None when unavailable."""
    if record is None or not record.archive_total:
        return None
    retired = record.archive_retired or 0
    if record.archive_deleted is not None:
        return (
            f"{record.archive_deleted} deleted, {retired} retired "
            f"of {record.archive_total}"
        )
    return f"{retired} retired of {record.archive_total}"


def saved_rows(state: Path) -> tuple[tuple[str, str], ...]:
    """Best-effort `("saved", summary)` row read from `last.json` without writing."""
    try:
        read = ck_state.read_last_run(state)
    except OSError:
        return ()
    summary = saved_summary(read.record)
    return () if summary is None else (("saved", summary),)


def status_json(tool: str, judged: Verdict | None, state: Path) -> str:
    """Render `judged` (or a switched-off status when None) as one JSON line with `saved`."""
    extra = saved_rows(state)
    if judged is None:
        return cw_status.report_json(cw_status.off_report(tool, extra))
    base = cw_status.report_from_lines(
        tool,
        judged.code,
        (*judged.lines, *judged.unread),
        notes=judged.notes,
        late=judged.late,
    )
    return cw_status.marked_json(
        replace(base, rows=base.rows + extra),
        judged.marks,
        partial=judged.partial or judged.code == EXIT_UNJUDGED or bool(judged.unread),
    )


def text_lines(judged: Verdict) -> tuple[str, ...]:
    """The lines text status prints for `judged` (`cw_status.text_lines`)."""
    return cw_status.text_lines(
        judged.lines,
        marks=judged.marks,
        unread=judged.unread,
        late=judged.late,
        notes=judged.notes,
    )


def _healthy_line(record: RunRecord, archive_bytes: int) -> str:
    """The one healthy line; files gone, waiting, or too big are named, not judged.

    Gone, not pruned by macOS: the count takes in inbox files a producer removed too.
    """
    pruned = f", {record.pruned} gone before read" if record.pruned else ""
    in_inbox = record.waiting - record.waiting_dumps
    waiting = f", {in_inbox} waiting in the inbox" if in_inbox else ""
    if record.waiting_dumps:
        waiting += f", {record.waiting_dumps} dump(s) waiting"
    too_big = (
        f", {record.no_excerpt} dump(s) over the size limit gave no excerpt"
        if record.no_excerpt
        else ""
    )
    summary = saved_summary(record)
    saved = f" ({summary})" if summary is not None else ""
    return (
        f"healthy: last run {record.finished} kept {record.copied} new{pruned}"
        f"{waiting}{too_big}, archive {archive_bytes / _MB:.1f} MB{saved}"
    )


def _failed_problem(record: RunRecord) -> _Problem:
    """The line for failed copies, naming one, and the cause of each, which the text prints.

    Neither names the run: the agent runs many times a day, and one lasting failure would
    read as a new one after each. Each failure kept is a cause, so one that clears leaves the
    others known; those no line names (past the ones kept, or worded as another is) are one
    more, by their count. The failures are sorted, so their order is no news either.
    """
    named = sorted({shown(cw_status.steady_error(line)) for line in record.failures})
    head = f"failed to keep {record.failed} report(s)"
    first = named[0] if named else "no detail kept"
    causes = [f"failed to keep a report: {line}" for line in named]
    rest = record.failed - len(named)
    if rest > 0:
        count = f"{rest} more" if named else str(rest)
        causes.append(f"failed to keep {count} report(s), with no detail kept")
    whole = f"{head}: {'; '.join(named)}"
    mark = cw_status.Mark(whole, causes=tuple(causes), lines=tuple(causes))
    return f"{head}, first: {first}", mark


def _unread_lines(record: RunRecord) -> tuple[str, ...]:
    """One line per unreadable source the record kept, and one for the rest."""
    lines = tuple(f"a source could not be read: {line}" for line in record.unreadable)
    if record.unreadable_more:
        lines += (f"{record.unreadable_more} more source(s) could not be read",)
    return lines


def _run_problems(
    record: RunRecord, unread: tuple[tuple[str, str], ...] | None
) -> list[_Problem]:
    """One line for failed copies, if any, then `unread`, else the record's own lines."""
    problems = [_failed_problem(record)] if record.failed else []
    if unread is None:
        return problems + [_own(line) for line in _unread_lines(record)]
    return problems + [(line, cw_status.Mark(cause)) for line, cause in unread]


def _is_stale(finished: datetime, facts: StatusFacts) -> bool:
    """Whether a run at `finished` is over STALE_AFTER old and a later one was due."""
    awake = facts.awake_since_run
    if awake is None:
        awake = facts.boot_awake_s
    if awake is None:
        return facts.now - finished > STALE_AFTER
    return cw_windows.stopped_by_clock(finished, now=facts.now, awake_s=awake)


def _age_problem(record: RunRecord, facts: StatusFacts) -> _Problem | None:
    """One line when `record.finished` is unreadable as a time, or the last run too old.

    That is over `cw_windows.STOPPED_AFTER_S` awake, where the awake time since it is known,
    as on Windows, or over STALE_AFTER by the clock (`_is_stale`).

    An agent that may be off owes no fresh run, but its unreadable time is still a fault.

    A run writes `finished` with its UTC offset, so one without an offset is not ours, and
    comparing it with an aware `facts.now` would raise: it reads as unreadable instead.
    """
    finished = cw_windows.aware_time(record.finished)
    if finished is None:
        return _own(
            f"the last run's finish time {record.finished!r} cannot be read as a time"
        )
    awake = facts.awake_since_run
    if awake is not None and awake > cw_windows.STOPPED_AFTER_S:
        return (
            f"the hourly task has not finished a run in {awake // _HOUR_S} hours awake: "
            "runs may be failing before they record",
            cw_status.Mark(
                f"the hourly task has not finished a run since {record.finished}"
            ),
        )
    if _is_stale(finished, facts) and not facts.may_be_off:
        cause = f"no run has recorded since {record.finished}"
        return (
            f"{cause}, over {STALE_AFTER.days} days ago: runs may be failing before "
            "they record",
            cw_status.Mark(cause),
        )
    return None


def _archive_problem(facts: StatusFacts) -> _Problem | None:
    """One line when the archive is over its warning, its cause the last step it passed.

    A step is `warn_size_mb` again, so a warning already seen is new only when the archive
    has grown by as much as raised it, not with every report kept.
    """
    # Compared in whole bytes, so an archive exactly at the warning is still healthy.
    step = facts.warn_size_mb * _MB
    if facts.archive_bytes <= step:
        return None
    passed = facts.archive_bytes // step * facts.warn_size_mb
    return (
        f"the archive is {_mb_rounded_up(facts.archive_bytes):.1f} MB, "
        f"over the {facts.warn_size_mb} MB warning",
        cw_status.Mark(f"the archive passed {passed} MB"),
    )


def _problems(facts: StatusFacts) -> list[_Problem]:
    """Every reason the facts need attention, one line each, in a fixed order.

    With no record there is nothing of a run to judge, and the caller has decided that is
    no fault of its own.
    """
    problems: list[_Problem] = []
    if facts.record is not None:
        age = _age_problem(facts.record, facts)
        if age is not None:
            problems.append(age)
        problems.extend(_run_problems(facts.record, facts.run_unread))
    archive = _archive_problem(facts)
    if archive is not None:
        problems.append(archive)
    problems.extend(_own(line) for line in facts.attention)
    return problems


def discovery_note(record: RunRecord | None) -> str | None:
    """One line naming what the last run discovered and could not list, or None.

    None for no record, and for one from before discovery was recorded (nothing found or
    refused). A folder the record does not name is counted, and said to be not named.
    """
    if record is None:
        return None
    found = len(record.discovered) + record.discovered_more
    refused = len(record.unlisted) + record.unlisted_more
    if not (found or refused):
        return None
    head = f"discovered {found} crash folders"
    if record.discovered_more:
        head += f" ({record.discovered_more} not named)"
    if not refused:
        return f"{head}; listed every folder"
    names = [
        _APP_SUPPORT_SHOWN if name == APP_SUPPORT_NAME else name
        for name in record.unlisted
    ]
    if record.unlisted_more:
        names.append(f"{record.unlisted_more} not named")
    return f"{head}; could not list {refused}: {', '.join(names)}"


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into an exit code and one line per finding, each spelled out.

    The discovery note rides along on every exit code, spelled out like the lines.
    """
    verdict = _verdict(facts)
    note = discovery_note(facts.record)
    return replace(
        verdict,
        lines=tuple(shown(line) for line in verdict.lines),
        notes=() if note is None else (shown(note),),
        late=facts.late,
        unread=tuple(shown(line) for line in _unread(facts)),
        marks={shown(line): mark for line, mark in verdict.marks.items()},
    )


def _unread(facts: StatusFacts) -> tuple[str, ...]:
    """The launchd reads that failed, the agent's own state among them."""
    if facts.agent is AgentState.UNKNOWN:
        return (*facts.unread, "launchd's answer about the agent was unknown")
    return facts.unread


def _verdict(facts: StatusFacts) -> Verdict:
    """The exit code and lines, as built from the record's text; `judge` adds the reads."""
    # The caller's further reasons are kept on every path, ahead of an exit-2 line, so a
    # pending config edit is never dropped by a verdict decided early.
    extra = facts.attention
    if facts.agent is AgentState.ABSENT and not facts.may_be_off:
        return Verdict(EXIT_UNJUDGED, (*extra, f"{facts.agent_name} is not installed"))
    record = facts.record
    if record is None and facts.record_malformed:
        return Verdict(
            EXIT_ATTENTION,
            ("the last-run record is malformed; the next run replaces it", *extra),
            partial=True,
        )
    if record is None and not facts.may_be_off:
        return Verdict(EXIT_UNJUDGED, (*extra, "no recorded run yet"))
    problems = _problems(facts)
    if problems or _unread(facts):
        lines = tuple(line for line, _mark in problems)
        return Verdict(EXIT_ATTENTION, lines, marks=dict(problems))
    if record is None or facts.late:
        return Verdict(EXIT_TIMED_OUT, ())
    return Verdict(EXIT_HEALTHY, (_healthy_line(record, facts.archive_bytes),))

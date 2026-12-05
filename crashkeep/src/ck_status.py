"""Judge crashkeep's health for `--mode status`: 0 healthy, 1 needs attention, 2 unjudged.

Nothing is ever deleted, so a growing archive is reported, not pruned: past `warn_size_mb` it
needs attention, which is how a crash loop gets noticed.

A run that dies before it records (its interpreter gone, an import failing, an unwritable
state folder, a run hung holding the lock) leaves the previous record standing, so a record
older than `STALE_AFTER` needs attention too: without it, every run could fail while status
still read healthy.

`judge` is pure: the caller gathers the facts (the agent's state from launchd, the last run's
record, the archive's size from `archive_bytes`, the time now, and any further reasons:
an unread launchd switch, and config edits the installed plist has not taken) and prints
the verdict's lines. A switched-off agent never reaches `judge`: the caller reads launchd's
switch first and reports it off. Every line is spelled out by `ck_state.shown`, so a record an earlier version wrote, before
its failure lines were, cannot print a raw escape.

Beside its lines a verdict carries notes, which never change its exit code: the only note
is `discovery_note`, what the last run's discovery found and could not list.

Importing this module puts the shared libraries on `sys.path` first, through `ck_libs`, so it
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import math
import os
import stat
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import ck_state  # noqa: E402 - kept beside the import that needs ck_libs
import cw_status  # noqa: E402 - findable only after ck_libs.install
from ck_state import (  # noqa: E402 - kept beside the import that needs ck_libs
    APP_SUPPORT_NAME,
    RunRecord,
    shown,
)
from launchd_agent import AgentState  # noqa: E402 - findable only after ck_libs.install

EXIT_HEALTHY = 0
EXIT_ATTENTION = 1
EXIT_UNJUDGED = 2
_MB = 1024 * 1024
#: The over-size line prints MB to one decimal place.
_TENTHS = 10
#: The agent runs daily and at each login, so a record older than this means runs are
#: failing before they record; three days leaves room for a Mac asleep over a weekend.
STALE_AFTER = timedelta(days=3)
#: How the note names Application Support itself, recorded as `APP_SUPPORT_NAME`.
_APP_SUPPORT_SHOWN = "Application Support"


@dataclass(frozen=True)
class StatusFacts:
    """What status judges: the agent's state, the last run, the archive's size, and now."""

    agent: AgentState
    record: RunRecord | None
    archive_bytes: int
    warn_size_mb: int
    #: Timezone-aware, as the run's own clock is, so the record's age is one subtraction.
    now: datetime
    #: True when the record file is there but malformed, so `record` is None.
    record_malformed: bool = False
    #: Further reasons the caller found, one line each: an unread launchd switch, and
    #: each config edit the installed plist has not taken (`ck_agent.drift`).
    attention: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verdict:
    """The exit code, the lines to print, and notes, which never change the code."""

    code: int
    lines: tuple[str, ...]
    #: Printed after the lines, each spelled out; a JSON report shows each as a row.
    notes: tuple[str, ...] = ()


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
        tool, judged.code, judged.lines, notes=judged.notes
    )
    return cw_status.report_json(replace(base, rows=base.rows + extra))


def _healthy_line(record: RunRecord, archive_bytes: int) -> str:
    """The one healthy line; files gone before read or still waiting are named, not judged.

    Gone, not pruned by macOS: the count takes in inbox files a producer removed too.
    """
    pruned = f", {record.pruned} gone before read" if record.pruned else ""
    waiting = f", {record.waiting} waiting in the inbox" if record.waiting else ""
    summary = saved_summary(record)
    saved = f" ({summary})" if summary is not None else ""
    return (
        f"healthy: last run {record.finished} kept {record.copied} new{pruned}"
        f"{waiting}, archive {archive_bytes / _MB:.1f} MB{saved}"
    )


def _run_problems(record: RunRecord) -> list[str]:
    """One line for failed copies, if any, one per unreadable source kept, one for the rest."""
    problems = []
    if record.failed:
        first = record.failures[0] if record.failures else "no detail kept"
        problems.append(
            f"the last run ({record.finished}) failed to keep {record.failed} "
            f"report(s), first: {first}"
        )
    problems.extend(f"a source could not be read: {line}" for line in record.unreadable)
    if record.unreadable_more:
        problems.append(f"{record.unreadable_more} more source(s) could not be read")
    return problems


def _age_problem(record: RunRecord, now: datetime) -> str | None:
    """One line when `record.finished` is unreadable as a time or older than STALE_AFTER.

    A run writes `finished` with its UTC offset, so one without an offset is not ours, and
    comparing it with an aware `now` would raise: it reads as unreadable instead.
    """
    try:
        finished = datetime.fromisoformat(record.finished)
    except ValueError:
        finished = None
    if finished is None or finished.tzinfo is None:
        return (
            f"the last run's finish time {record.finished!r} cannot be read as a time"
        )
    if now - finished > STALE_AFTER:
        return (
            f"no run has recorded since {record.finished}, over "
            f"{STALE_AFTER.days} days ago: runs may be failing before they record"
        )
    return None


def _problems(facts: StatusFacts, record: RunRecord) -> list[str]:
    """Every reason the facts need attention, one line each, in a fixed order."""
    problems = []
    if facts.agent is AgentState.UNKNOWN:
        problems.append("launchd's answer about the agent was unknown")
    age = _age_problem(record, facts.now)
    if age is not None:
        problems.append(age)
    problems.extend(_run_problems(record))
    # Compared in whole bytes, so an archive exactly at the warning is still healthy.
    if facts.archive_bytes > facts.warn_size_mb * _MB:
        problems.append(
            f"the archive is {_mb_rounded_up(facts.archive_bytes):.1f} MB, "
            f"over the {facts.warn_size_mb} MB warning"
        )
    problems.extend(facts.attention)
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
    return Verdict(
        verdict.code,
        tuple(shown(line) for line in verdict.lines),
        () if note is None else (shown(note),),
    )


def _verdict(facts: StatusFacts) -> Verdict:
    """The exit code and lines, as built from the record's text."""
    # The caller's further reasons are kept on every path, ahead of an exit-2 line, so an
    # unread switch or a pending config edit is never dropped by a verdict decided early.
    extra = facts.attention
    if facts.agent is AgentState.ABSENT:
        return Verdict(EXIT_UNJUDGED, (*extra, "the launchd agent is not installed"))
    record = facts.record
    if record is None and facts.record_malformed:
        return Verdict(
            EXIT_ATTENTION,
            ("the last-run record is malformed; the next run replaces it", *extra),
        )
    if record is None:
        return Verdict(EXIT_UNJUDGED, (*extra, "no recorded run yet"))
    problems = _problems(facts, record)
    if problems:
        return Verdict(EXIT_ATTENTION, tuple(problems))
    return Verdict(EXIT_HEALTHY, (_healthy_line(record, facts.archive_bytes),))

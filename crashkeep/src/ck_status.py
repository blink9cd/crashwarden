"""Judge crashkeep's health for `--mode status`: 0 healthy, 1 needs attention, 2 unjudged.

Nothing is ever deleted, so a growing archive is reported, not pruned: past `warn_size_mb` it
needs attention, which is how a crash loop gets noticed.

A run that dies before it records (its interpreter gone, an import failing, an unwritable
state folder, a run hung holding the lock) leaves the previous record standing, so a record
older than `STALE_AFTER` needs attention too: without it, every run could fail while status
still read healthy.

`judge` is pure: the caller gathers the facts (the agent's state from launchd, the last run's
record, the archive's size from `archive_bytes`, the time now) and prints the verdict's lines.
Every line is spelled out by `ck_state.shown`, so a record an earlier version wrote, before
its failure lines were, cannot print a raw escape.

Importing this module puts the shared libraries on `sys.path` first, through `ck_libs`, so it
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import math
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

from ck_state import RunRecord, shown  # noqa: E402 - kept beside the import that needs ck_libs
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


@dataclass(frozen=True)
class Verdict:
    """The exit code and the lines to print."""

    code: int
    lines: tuple[str, ...]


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


def _run_problems(record: RunRecord) -> list[str]:
    """One line for failed copies, if any, and one per unreadable source."""
    problems = []
    if record.failed:
        first = record.failures[0] if record.failures else "no detail kept"
        problems.append(
            f"the last run ({record.finished}) failed to keep {record.failed} "
            f"report(s), first: {first}"
        )
    problems.extend(f"a source could not be read: {line}" for line in record.unreadable)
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
    return problems


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into an exit code and one line per finding, each spelled out."""
    verdict = _verdict(facts)
    return Verdict(verdict.code, tuple(shown(line) for line in verdict.lines))


def _verdict(facts: StatusFacts) -> Verdict:
    """The exit code and lines, as built from the record's text."""
    if facts.agent is AgentState.ABSENT:
        return Verdict(EXIT_UNJUDGED, ("the launchd agent is not installed",))
    record = facts.record
    if record is None and facts.record_malformed:
        return Verdict(
            EXIT_ATTENTION,
            ("the last-run record is malformed; the next run replaces it",),
        )
    if record is None:
        return Verdict(EXIT_UNJUDGED, ("no recorded run yet",))
    problems = _problems(facts, record)
    if problems:
        return Verdict(EXIT_ATTENTION, tuple(problems))
    return Verdict(
        EXIT_HEALTHY,
        (
            f"healthy: last run {record.finished} kept {record.copied} new, "
            f"archive {facts.archive_bytes / _MB:.1f} MB",
        ),
    )

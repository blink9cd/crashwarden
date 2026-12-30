"""Group rows into signatures, and into bursts that can reveal memory corruption.

A signature is the process, exception, signal and the crashed thread's top three frames. A
burst is reports from one binary build within a time window. Memory corruption crashes
wherever the damaged memory is next touched, so one bug shows up as several signatures; the
burst ties them together, and a burst spanning two or more signatures is flagged. A
sanitizer report joins no burst, even with a build: a sanitizer stops at the first bad
access, so the premise does not hold, and a fuzzer finds several bugs in one build within
minutes, which would read as corruption.

One Windows crash can leave two dumps a moment apart; `drop_twin_dumps` keeps the first.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from cs_kernel_dump import WindowsKernelDumpRow
from cs_minidump import SIMULATED
from cs_row import Row, SanitizerRow, WindowsDumpRow, capture_time
from cs_windows import fold_name

#: Frames of the crashed thread a signature uses, top first.
SIGNATURE_FRAMES = 3
#: The longest gap between two reports of one build that still keeps them in one burst.
DEFAULT_WINDOW = timedelta(minutes=10)
#: The longest gap between two dumps of one crash: a second report is written in seconds.
TWIN_WINDOW = timedelta(seconds=60)
#: Hex characters kept from a SHA-256 digest: short enough to type, long enough not to clash.
_ID_LENGTH = 12

#: A report's parsed capture time, paired with its row.
_Timed = tuple[datetime, Row]
#: The same for a Windows dump's row.
_TimedDump = tuple[datetime, WindowsDumpRow]


def _short_hash(*parts: str) -> str:
    """The first `_ID_LENGTH` hex characters of the SHA-256 of `parts`.

    The parts are untrusted and their count varies, so they are hashed as a JSON array: a
    joined string would let a separator inside one field mimic a field boundary. JSON's
    ASCII-only escaping also turns a lone surrogate (what a report's JSON escape for U+D800
    decodes to) into plain text, which a strict UTF-8 encode would refuse.
    """
    encoded = json.dumps(list(parts), ensure_ascii=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()[:_ID_LENGTH]


def signature_id(row: Row) -> str:
    """The row's signature as a short stable ID (12 hex characters).

    A Windows dump's process and frames are file names, which Windows compares without
    their case, so they sign without it; the row keeps the dump's own spelling.
    """
    process, frames = row.process, row.frames[:SIGNATURE_FRAMES]
    if isinstance(row, WindowsDumpRow):
        process, frames = fold_name(process), tuple(map(fold_name, frames))
    return _short_hash(
        process,
        row.exception,
        row.signal,
        *frames,
        *row.signed_extra,
    )


def by_signature(rows: Sequence[Row]) -> dict[str, list[Row]]:
    """Rows grouped by signature ID, in first-seen order."""
    groups: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        groups[signature_id(row)].append(row)
    return dict(groups)


@dataclass(frozen=True)
class Burst:
    """Reports from one binary build within one time window."""

    id: str
    process: str
    build: str
    start: str
    end: str
    files: tuple[str, ...]
    signatures: tuple[str, ...]

    @property
    def suspect(self) -> bool:
        """Two or more signatures in one burst: possibly one memory-corruption bug."""
        return len(self.signatures) > 1


def _burst(timed: list[_Timed]) -> Burst:
    """One burst from its time-ordered reports; signatures in first-seen order."""
    first, last = timed[0][1], timed[-1][1]
    return Burst(
        id=_short_hash(first.build, first.time),
        process=first.process,
        build=first.build,
        start=first.time,
        end=last.time,
        files=tuple(r.file for _, r in timed),
        signatures=tuple(dict.fromkeys(signature_id(r) for _, r in timed)),
    )


def _order(pair: _Timed) -> tuple[datetime, str]:
    """Sort key: capture time, then file name, so equal times sort the same every run."""
    return pair[0], pair[1].file


def _twin_groups(rows: Sequence[Row]) -> Iterable[list[_TimedDump]]:
    """Windows dump rows that may be one crash's: one process, process ID and signature.

    A simulated dump is no crash's, and each is listed, so it is in no group.
    """
    groups: dict[tuple[str, str, str], list[_TimedDump]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, WindowsDumpRow) or row.exception == SIMULATED:
            continue
        when = capture_time(row)
        if when is not None and row.pid:
            groups[fold_name(row.process), row.pid, signature_id(row)].append(
                (when, row)
            )
    return groups.values()


@dataclass
class _Crash:
    """One crash among a group's dumps: its first dump's time, and its process's start."""

    at: datetime
    #: The create time any of its dumps states, empty while none has.
    created: str

    def takes(self, dump: _TimedDump) -> bool:
        """Whether `dump` is a later dump of this crash; its create time is kept when so.

        Windows can reuse a process ID within the window, so two create times that differ
        are two processes; one that only one dump states decides nothing.
        """
        when, row = dump
        if when - self.at > TWIN_WINDOW:
            return False
        if self.created and row.created and self.created != row.created:
            return False
        self.created = self.created or row.created
        return True


def drop_twin_dumps(rows: Sequence[Row]) -> list[Row]:
    """`rows`, in order, without the second dump one Windows crash can leave.

    Of the dumps one process left with one signature, each at most `TWIN_WINDOW` after one
    that stays is dropped; the first, by time and then file, stays. Two dumps stating
    different process create times are two crashes. A dump naming no process ID is never a
    twin, and nor is a simulated dump or any row but a Windows dump's.
    """
    twins: set[int] = set()
    for timed in _twin_groups(rows):
        timed.sort(key=_order)
        crashes: list[_Crash] = []
        for dump in timed:
            if any(crash.takes(dump) for crash in crashes):
                twins.add(id(dump[1]))
            else:
                crashes.append(_Crash(dump[0], dump[1].created))
    return [row for row in rows if id(row) not in twins]


def _timed_by_build(rows: Sequence[Row]) -> dict[str, list[_Timed]]:
    """Rows with a parseable time and a build, grouped by build and sorted by `_order`.

    A sanitizer report's row is left out whatever it holds.
    """
    by_build: dict[str, list[_Timed]] = defaultdict(list)
    for row in rows:
        when = capture_time(row)
        if (
            when is not None
            and row.build
            and not isinstance(row, (SanitizerRow, WindowsKernelDumpRow))
        ):
            by_build[row.build].append((when, row))
    for timed in by_build.values():
        timed.sort(key=_order)
    return by_build


def _split_on_gaps(timed: list[_Timed], window: timedelta) -> list[list[_Timed]]:
    """Time-ordered reports split wherever a gap is longer than `window`.

    A gap of exactly `window` keeps the reports together.
    """
    runs: list[list[_Timed]] = [[timed[0]]]
    for pair in timed[1:]:
        if pair[0] - runs[-1][-1][0] > window:
            runs.append([])
        runs[-1].append(pair)
    return runs


# fuzz-target
def find_bursts(rows: Sequence[Row], window: timedelta = DEFAULT_WINDOW) -> list[Burst]:
    """Bursts of two or more reports; a gap longer than `window` starts a new one.

    A row without a parseable capture time or a build cannot be placed, so it is left out,
    and so is a sanitizer report's.
    Bursts come out ordered by their first report (time, then file, then build), so the
    result does not depend on the order `rows` arrived in.
    """
    runs = [
        run
        for timed in _timed_by_build(rows).values()
        for run in _split_on_gaps(timed, window)
        if len(run) > 1
    ]
    runs.sort(key=lambda run: (*_order(run[0]), run[0][1].build))
    return [_burst(run) for run in runs]

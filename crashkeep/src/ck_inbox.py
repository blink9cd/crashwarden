"""The sanitizer inbox: which of its files are reports, and keeping them with their sidecars.

Producers write AddressSanitizer, UndefinedBehaviorSanitizer, and libFuzzer reports into
the inbox, either through the sanitizer's `log_path` option, with no code in the program
(`<program>.<pid>`), or deliberately as `<name>.sanitizer`, with an optional JSON sidecar
`<report name>.json`. crashkeep stays a
copier: it only looks for a report's start line and, after it, a `SUMMARY:` line, two line
scans over the bytes it has already read for the copy, and never parses a frame or the
sidecar. crashsieve does the reading, by its published contract.

- A report with both lines is kept as `<name>.sanitizer` (its own name when it already ends
  so), in the month folder of its modification time, as every copy is kept.
- One with a start line and no `SUMMARY:` yet is still being written: it waits, and is not
  a failure, until it is `KEEP_UNFINISHED_AFTER` old, when it is kept as it is so a producer
  killed mid-report is not lost.
- A file with no start line is skipped and counted.
- A sidecar is kept only beside its report, kept or already kept in this run, under the
  report's archived name plus `.json`, so the pair never splits; it waits with a waiting
  report and is skipped otherwise. A different sidecar already kept at that name (the
  producer wrote it again after its report was kept) stays, and the new one is skipped:
  never overwritten, never suffixed apart from its report, and never a failure.
- A name starting `.` is never read and never counted: producers stage there.
- A report over `MAX_REPORT_BYTES`, or a sidecar over `MAX_SIDECAR_BYTES`, fails.

Every read refuses a link or anything but a regular file, and never waits on a pipe; nothing
in the inbox is ever deleted. The caller lists the inbox, as it lists a source.

Importing this module puts the shared `atomic_write` library on `sys.path` through
`ck_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

import ck_copy
import ck_libs
import ck_state

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run

REPORT_SUFFIX = ".sanitizer"
SIDECAR_SUFFIX = ".json"
#: The largest report read, the contract's own cap; a larger file fails until it is moved.
MAX_REPORT_BYTES = 4 * 1024 * 1024
#: The largest sidecar read, the contract's own cap.
MAX_SIDECAR_BYTES = 64 * 1024
#: How long a report with no SUMMARY line waits before it is kept as it is.
KEEP_UNFINISHED_AFTER = timedelta(hours=24)
#: The count a run keeps for a report still being written.
WAITING = "waiting"
#: A report's start line, the contract's start pattern, found anywhere in the line: a
#: sanitizer prefixes its own `==<pid>==`, and UBSan's starts with the source location.
#: ASCII only, as the contract's pattern: a non-ASCII letter names no sanitizer.
_START = re.compile(r"ERROR: (\w+Sanitizer|libFuzzer):|runtime error:", re.ASCII)
_SUMMARY = "SUMMARY:"
#: The prefix of a name never read: a producer's staging file (atomic_write stages as
#: `.<name>.<token>.partial`) and Finder's `.DS_Store`. Not counted either.
_HIDDEN = "."


class ReportState(Enum):
    """What an inbox file's text makes it."""

    REPORT = "report"
    WAITING = "waiting"
    NOT_A_REPORT = "not a report"


@dataclass(frozen=True)
class InboxRun:
    """One run's counts over the inbox, by outcome, and its failure lines, spelled out."""

    counts: Mapping[str, int]
    failures: tuple[str, ...]


def _lines(data: bytes) -> list[str]:
    r"""`data`'s lines, split on `\\n` with one trailing `\\r` dropped from each.

    Decoded leniently, for the scan only: the copy keeps the original bytes.
    """
    text = data.decode("utf-8", errors="replace")
    return [line.removesuffix("\r") for line in text.split("\n")]


# fuzz-target
def report_state(data: bytes) -> ReportState:
    """Whether `data` holds a start line and, on a later line, one starting `SUMMARY:`."""
    lines = _lines(data)
    start = next((i for i, line in enumerate(lines) if _START.search(line)), None)
    if start is None:
        return ReportState.NOT_A_REPORT
    if any(line.startswith(_SUMMARY) for line in lines[start + 1 :]):
        return ReportState.REPORT
    return ReportState.WAITING


def archived_name(name: str) -> str:
    """The name a report is archived under: `<name>.sanitizer`, unless it ends so already."""
    return name if name.endswith(REPORT_SUFFIX) else name + REPORT_SUFFIX


def _waited_long_enough(mtime: float, now: datetime) -> bool:
    """Whether a report last written at `mtime` has waited `KEEP_UNFINISHED_AFTER`."""
    return now.timestamp() - mtime >= KEEP_UNFINISHED_AFTER.total_seconds()


def _take_report(path: Path, archive: Path, now: datetime) -> ck_copy.ItemResult:
    """Read `path` once and keep it when it is a report, finished or waited out."""
    try:
        read = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_REPORT_BYTES)
    except FileNotFoundError:
        return ck_copy.ItemResult(path, ck_copy.PRUNED, "gone before it was read")
    except OSError as exc:
        return ck_copy.failed_result(path, exc)
    state = report_state(read.data)
    if state is ReportState.NOT_A_REPORT:
        return ck_copy.ItemResult(path, ck_copy.SKIPPED, "no report start line")
    if state is ReportState.WAITING and not _waited_long_enough(
        read.status.st_mtime, now
    ):
        return ck_copy.ItemResult(path, WAITING, "no SUMMARY line yet")
    return ck_copy.keep_read(path, archive, read, name=archived_name(path.name))


def _take_sidecar(path: Path, report: Path) -> ck_copy.ItemResult:
    """Keep the sidecar `path` beside the archived `report`, as its name plus `.json`."""
    try:
        read = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_SIDECAR_BYTES)
    except FileNotFoundError:
        return ck_copy.ItemResult(path, ck_copy.PRUNED, "gone before it was read")
    except OSError as exc:
        return ck_copy.failed_result(path, exc)
    return ck_copy.keep_read(
        path,
        report.parent,
        read,
        name=report.name + SIDECAR_SUFFIX,
        folder=report.parent,
        exact=True,
    )


def _sidecar_result(
    report: ck_copy.ItemResult, sidecar: Path
) -> ck_copy.ItemResult | None:
    """The sidecar's result given its report's, or None when it waits with its report.

    A sidecar is kept only once its report is; otherwise it is skipped, never kept alone.
    """
    if report.outcome == WAITING:
        return None
    if report.target is None:
        return ck_copy.ItemResult(sidecar, ck_copy.SKIPPED, "its report was not kept")
    return _take_sidecar(sidecar, report.target)


def archive_inbox(files: tuple[Path, ...], archive: Path, *, now: datetime) -> InboxRun:
    """Keep every report in `files`, the inbox's listing, with its sidecar; count the rest."""
    sidecars = {
        p.name: p
        for p in files
        if p.name.endswith(SIDECAR_SUFFIX) and not p.name.startswith(_HIDDEN)
    }
    counts: Counter[str] = Counter()
    failures: list[str] = []
    results: list[ck_copy.ItemResult] = []
    for path in files:
        if path.name.startswith(_HIDDEN) or path.name.endswith(SIDECAR_SUFFIX):
            continue
        result = _take_report(path, archive, now)
        results.append(result)
        sidecar = sidecars.pop(path.name + SIDECAR_SUFFIX, None)
        if sidecar is not None:
            follow = _sidecar_result(result, sidecar)
            results.extend(() if follow is None else (follow,))
    # What is left has no report in the inbox at all.
    results.extend(
        ck_copy.ItemResult(p, ck_copy.SKIPPED, "no report") for p in sidecars.values()
    )
    for result in results:
        counts[result.outcome] += 1
        if result.outcome == ck_copy.FAILED:
            failures.append(ck_state.shown(f"{result.source}: {result.detail}"))
    return InboxRun(counts, tuple(failures))

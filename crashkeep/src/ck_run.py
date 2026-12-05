"""One crashkeep run: take the lock, list every source, keep each real crash report, record.

A source folder that does not exist is silently empty (a Mac without a `Retired` folder is
normal); one that exists but cannot be read is recorded, for `--mode status` to report. One
bad file fails only itself. A file whose name alone decides it (anything but an `.ips`) is
not opened to classify it, so an unreadable one skipped by its type is a skip, not a
failure. A listed file gone by the time it is read, at the prefix read or the copy's, was
pruned by macOS on its own schedule: it is counted as pruned, never as a failure. The
classifier sees at most `PREFIX_BYTES` of each `.ips`, and its reasons are
never stored: a skip is only counted, so a hostile header cannot grow the record.

With an `inbox` configured, the run then lists it as it lists a source and hands its files
to `ck_inbox`, which keeps the sanitizer reports and their sidecars; an inbox that cannot
be listed is an unreadable-source line, and a missing one is empty.

Every failure and unreadable-source line has its control characters and lone surrogates
spelled out, because it names a file the tool did not name, and is printed and stored for
status: a name holding an escape or a line break would otherwise act on the terminal or
forge a line.

Importing this module puts the shared `run_lock` library on `sys.path` through `ck_libs`,
so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import ck_copy
import ck_inbox
import ck_libs
import ck_presence
import ck_state
from ck_classify import PREFIX_BYTES, Kind, Verdict, classify, classify_by_name
from ck_config import Config

ck_libs.install(Path(__file__).resolve(), ("run_lock",))

import run_lock  # noqa: E402 - found only once ck_libs.install above has run

SKIPPED = ck_copy.SKIPPED


@dataclass(frozen=True)
class Listing:
    """The regular files found in the sources, and each source that could not be read."""

    files: tuple[Path, ...]
    unreadable: tuple[str, ...]


def _regular_files(source: Path) -> list[Path]:
    """The regular files directly inside `source`, sorted; symlinks and folders left out.

    `scandir`'s entry type comes from the directory listing itself, so a folder that lists
    but cannot be searched (read without execute) still yields its names, and each one then
    fails on its own when read, rather than a per-entry `stat` failing the whole run.
    """
    with os.scandir(source) as entries:
        return sorted(
            Path(entry.path)
            for entry in entries
            if entry.is_file(follow_symlinks=False)
        )


def list_sources(sources: tuple[Path, ...]) -> Listing:
    """List the regular files (not symlinks, not folders) directly inside each source."""
    files: list[Path] = []
    unreadable: list[str] = []
    for source in sources:
        try:
            files.extend(_regular_files(source))
        except FileNotFoundError:
            continue
        except OSError as exc:
            unreadable.append(ck_state.shown(f"{source}: {exc.strerror or exc}"))
    return Listing(tuple(files), tuple(unreadable))


#: Open flags for the prefix read: never through a link at the name, never waiting on a
#: pipe with no writer. `getattr`: Windows has neither flag, nor links or pipes to swap in.
_PREFIX_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)


def _read_prefix(path: Path) -> bytes:
    """At most `PREFIX_BYTES` from the start of `path`: all the classifier may see.

    The listing left links and non-files out, but one can be swapped in after it: the open
    refuses a link at the name, and a pipe or device opened without blocking is refused by
    the check on the open descriptor, so neither is followed nor waited on.

    :raises OSError: the open or read failed, or `path` is not a regular file.
    """
    descriptor = os.open(path, _PREFIX_OPEN_FLAGS)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        return os.read(descriptor, PREFIX_BYTES)
    finally:
        os.close(descriptor)


#: The verdict for anything but a minidump in a discovered source.
_NOT_A_DUMP = Verdict(Kind.SKIP, "not a minidump in a discovered folder")


def _verdict(path: Path, *, dumps_only: bool = False) -> Verdict:
    """Classify `path`, opening it only when its name alone does not decide (an `.ips`).

    With `dumps_only` (a discovered source), anything but a minidump is skipped unread:
    a browser's crash folder can hold sidecars carrying URLs (Firefox's `.extra`).
    """
    by_name = classify_by_name(path.name)
    if dumps_only:
        return (
            by_name
            if by_name is not None and by_name.kind is Kind.DUMP
            else _NOT_A_DUMP
        )
    if by_name is not None:
        return by_name
    return classify(path.name, _read_prefix(path))


def _archive_inbox(
    config: Config, now: datetime, counts: Counter[str], failures: list[str]
) -> tuple[str, ...]:
    """Keep the inbox's reports into `counts` and `failures`; its unreadable line, if any."""
    if config.inbox is None:
        return ()
    listing = list_sources((config.inbox,))
    inbox = ck_inbox.archive_inbox(listing.files, config.archive, now=now)
    counts.update(inbox.counts)
    failures.extend(inbox.failures)
    return listing.unreadable


def _clipped(lines: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Each line clipped to the record's per-entry bound."""
    return tuple(ck_state.clip_line(line) for line in lines)


def _build_presence(
    config: Config,
    finished: str,
    active_targets: set[str],
    retired_targets: set[str],
    *,
    complete: bool,
) -> tuple[ck_presence.PresenceSnapshot, int, int, int | None]:
    """Compute the presence snapshot and archive pruning counts against `config.archive`."""
    retired_only = retired_targets - active_targets
    archived = ck_presence.archived_source_reports(config.archive)
    present_active = active_targets & archived
    present_retired = retired_only & archived
    archive_total = len(archived)
    archive_retired = len(present_retired)
    archive_deleted = (
        archive_total - len(present_active) - archive_retired if complete else None
    )
    snapshot = ck_presence.PresenceSnapshot(
        finished=finished,
        archive=str(config.archive.resolve()),
        complete=complete,
        active=tuple(sorted(present_active)),
        retired=tuple(sorted(present_retired)),
    )
    return snapshot, archive_total, archive_retired, archive_deleted


def _archive_with_presence(
    config: Config, *, now: Callable[[], datetime]
) -> tuple[ck_state.RunRecord, ck_presence.PresenceSnapshot]:
    """Archive all source and inbox reports, returning both the run record and presence."""
    listing = list_sources(config.sources)
    discovered = frozenset(config.discovered)
    counts: Counter[str] = Counter()
    failures: list[str] = []
    active_targets: set[str] = set()
    retired_targets: set[str] = set()
    source_failures = 0
    for path in listing.files:
        try:
            verdict = _verdict(path, dumps_only=path.parent in discovered)
        except FileNotFoundError:
            counts[ck_copy.PRUNED] += 1
            continue
        except OSError as exc:
            counts[ck_copy.FAILED] += 1
            source_failures += 1
            # Not str(exc): it already quotes the path, which the line leads with.
            failures.append(
                ck_state.shown(f"{path}: {type(exc).__name__}: {exc.strerror or exc}")
            )
            continue
        if verdict.kind is Kind.SKIP:
            counts[SKIPPED] += 1
            continue
        result = ck_copy.archive_one(path, config.archive)
        counts[result.outcome] += 1
        if result.outcome == ck_copy.FAILED:
            source_failures += 1
            failures.append(ck_state.shown(f"{path}: {result.detail}"))
        elif result.target is not None:
            rel = result.target.relative_to(config.archive).as_posix()
            if path.parent.name == "Retired":
                retired_targets.add(rel)
            else:
                active_targets.add(rel)
    finished = now()
    finished_iso = finished.isoformat(timespec="seconds")
    unreadable = listing.unreadable + _archive_inbox(config, finished, counts, failures)
    found_names, discovered_more = ck_state.fit_names(config.discovered_names)
    unlisted_names, unlisted_more = ck_state.fit_names(config.unlisted_names)
    snapshot, archive_total, archive_retired, archive_deleted = _build_presence(
        config,
        finished_iso,
        active_targets,
        retired_targets,
        complete=not listing.unreadable and source_failures == 0,
    )
    record = ck_state.RunRecord(
        finished=finished_iso,
        copied=counts[ck_copy.COPIED],
        present=counts[ck_copy.PRESENT],
        skipped=counts[SKIPPED],
        failed=counts[ck_copy.FAILED],
        pruned=counts[ck_copy.PRUNED],
        unreadable=_clipped(unreadable[: ck_state.MAX_UNREADABLE_KEPT]),
        failures=_clipped(failures[: ck_state.MAX_FAILURES_KEPT]),
        discovered=found_names,
        unlisted=unlisted_names,
        waiting=counts[ck_inbox.WAITING],
        unreadable_more=max(0, len(unreadable) - ck_state.MAX_UNREADABLE_KEPT),
        discovered_more=discovered_more,
        unlisted_more=unlisted_more,
        archive_total=archive_total,
        archive_retired=archive_retired,
        archive_deleted=archive_deleted,
    )
    return record, snapshot


def archive_all(config: Config, *, now: Callable[[], datetime]) -> ck_state.RunRecord:
    """Keep every real crash report in the sources, then the inbox's; return the record.

    A discovered source keeps its minidumps only. The folders discovery found and could
    not list go into the record by name, at most `MAX_DISCOVERY_KEPT` of each, a name too
    long to carry left out (`ck_state.fit_names`), with counts of the rest. Failure and
    unreadable-source lines are capped too (`MAX_FAILURES_KEPT`, `MAX_UNREADABLE_KEPT`),
    with exact counts beyond them, and each kept line is clipped (`ck_state.clip_line`),
    so planted folders cannot grow the record past what its reader accepts.
    """
    return _archive_with_presence(config, now=now)[0]


def run_once(
    config: Config,
    state: Path,
    *,
    now: Callable[[], datetime],
    err: TextIO | None = None,
) -> ck_state.RunRecord | None:
    """Run once under the lock and record the result; None when another run holds the lock.

    Stepping aside is safe: the run holding the lock lists the folders after this one fired,
    or the next trigger picks the file up.
    """
    lock = run_lock.acquire(state / ck_state.LOCK_NAME, private=True)
    if lock is None:
        return None
    with lock:
        record, snapshot = _archive_with_presence(config, now=now)
        ck_state.write_last_run(state, record)
        try:
            ck_presence.write_presence(state, snapshot)
        except ck_presence.PresenceTooLarge as exc:
            print(f"crashkeep: {exc}", file=err if err is not None else sys.stderr)
        return record

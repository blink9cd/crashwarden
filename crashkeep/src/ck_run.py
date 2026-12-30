"""One crashkeep run: take the lock, list every source, keep each real crash report, record.

A source folder that does not exist is silently empty (a Mac without a `Retired` folder is
normal); one that exists but cannot be read is recorded, for `--mode status` to report. One
bad file fails only itself. A file whose name alone decides it (anything but an `.ips` or a
`.dmp`) is not opened to classify it, so an unreadable one skipped by its type is a skip, not
a failure. A listed file gone by the time it is read, at the prefix read or the copy's, was
pruned by the system on its own schedule: it is counted as pruned, never as a failure. The
classifier sees at most `PREFIX_BYTES` of each file it opens, and its reasons are never
stored: a skip is only counted, so a hostile header cannot grow the record.

On Windows every source keeps minidumps only, and each goes through `ck_stream` instead: one
already kept is told without opening it, one that may still be growing is counted as waiting,
and every open refuses a link and any other writer. Each folder is held open while it is listed
and copied from, so that no link put on the way since it was checked leads the run elsewhere
(`ck_open_windows.hold_folder`). When the drive runs low, one failure line says so, ahead of
every other so that the cap on them never drops it, and the dumps still to copy wait for a
later run.

A dump over its size limit is kept as an excerpt there, counted as copied; one that gives
none is counted as skipped, and in `no_excerpt`. Each is one line on stderr, printed by the
run and not recorded, the skipped one's by every run.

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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import ck_copy
import ck_inbox
import ck_libs
import ck_open_windows
import ck_presence
import ck_staging
import ck_state
import ck_stream
import ck_windows
from ck_classify import PREFIX_BYTES, Kind, Verdict, classify, classify_by_name
from ck_browsers_windows import is_browser_dump
from ck_config import Config

ck_libs.install(Path(__file__).resolve())

import cw_windows  # noqa: E402 - found only once ck_libs.install above has run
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


def _unreadable_line(source: Path, exc: OSError) -> str:
    """The line for a `source` that `exc` kept from being read."""
    return ck_state.shown(f"{source}: {exc.strerror or exc}")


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
            unreadable.append(_unreadable_line(source, exc))
    return Listing(tuple(files), tuple(unreadable))


#: Open flags for the prefix read: never through a link at the name, never waiting on a
#: pipe with no writer. `getattr`: Windows has neither flag, and a run there opens through
#: `ck_open_windows` instead.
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


#: The verdict for anything but a minidump in a source that keeps only those.
_NOT_A_DUMP = Verdict(Kind.SKIP, "not a minidump, where only those are kept")


def _verdict(path: Path, *, dumps_only: bool = False) -> Verdict:
    """Classify `path`, opening it only when its name alone does not decide (`.ips`/`.dmp`).

    Every system's way but Windows', whose dumps `_take_dump` classifies. With `dumps_only` (a
    source discovery found), anything but a minidump is skipped unread: a browser's crash
    folder can hold sidecars carrying URLs (Firefox's `.extra`).
    """
    if dumps_only:
        if not ck_stream.is_dump_name(path.name):
            return _NOT_A_DUMP
        return classify(path.name, _read_prefix(path))
    by_name = classify_by_name(path.name)
    if by_name is not None:
        return by_name
    return classify(path.name, _read_prefix(path))


def _take_report(path: Path, archive: Path, *, dumps_only: bool) -> ck_copy.ItemResult:
    """Classify the report at `path` and keep a real one: every system's way but Windows'."""
    try:
        verdict = _verdict(path, dumps_only=dumps_only)
    except FileNotFoundError:
        return ck_copy.ItemResult(path, ck_copy.PRUNED, "gone before it was read")
    except OSError as exc:
        # Not str(exc): it already quotes the path, which the line leads with.
        why = f"{type(exc).__name__}: {exc.strerror or exc}"
        return ck_copy.ItemResult(path, ck_copy.FAILED, why)
    if verdict.kind is Kind.SKIP:
        return ck_copy.ItemResult(path, SKIPPED, verdict.reason)
    return ck_copy.archive_one(path, archive)


def _dump_limit(path: Path, lab: Path | None) -> int:
    """The most bytes the dump at `path` may hold: more directly in `lab` than elsewhere."""
    if lab is not None and ck_windows.is_same(path.parent, lab):
        return ck_stream.MAX_LAB_BYTES
    return ck_copy.MAX_REPORT_BYTES


def _take_dump(
    path: Path,
    config: Config,
    *,
    now: float,
    full: bool,
    open_settled: Callable[[Path], int],
) -> ck_copy.ItemResult:
    """Keep the dump at `path`, Windows' way; once `full`, one not kept yet only waits."""
    if not ck_stream.is_dump_name(path.name):
        return ck_copy.ItemResult(path, SKIPPED, _NOT_A_DUMP.reason)
    archive = config.archive
    limit = _dump_limit(path, config.lab_folder)
    early = ck_stream.without_opening(path, archive, max_bytes=limit, now=now)
    if early is not None:
        return early
    if full:
        return ck_copy.ItemResult(path, ck_inbox.WAITING, "the drive is too full")
    return ck_stream.archive_stream(
        path,
        archive,
        max_bytes=limit,
        free=ck_stream.free_bytes,
        now=now,
        open_settled=open_settled,
        is_browser_dump=lambda dump: is_browser_dump(dump, config.link_bases),
    )


def _hold_and_list(
    source: Path, config: Config, unreadable: list[str], *, list_subdirs: bool = False
) -> tuple[ck_open_windows.HeldFolder, list[Path], list[Path]] | None:
    """`source` held open, its files, and optional plain subdirs; None if unreadable."""
    try:
        held = ck_open_windows.hold_folder(source, config.link_bases)
        try:
            files = _regular_files(source)
            subdirs = ck_windows.plain_subdirs(source) if list_subdirs else []
            # Listed by its path, so a folder made a link meanwhile listed another one.
            held.check()
        except FileNotFoundError:
            held.close()
            unreadable.append(f"{ck_state.shown(str(source))}: it leads nowhere now")
            return None
        except BaseException:
            held.close()
            raise
    except FileNotFoundError:
        return None
    except OSError as exc:
        unreadable.append(_unreadable_line(source, exc))
        return None
    return held, files, subdirs


def _take_dumps(
    config: Config, now: Callable[[], datetime], unreadable: list[str]
) -> Iterator[ck_copy.ItemResult]:
    """Each dump's result, Windows' way, one held folder after another.

    A drive found too full is one `ck_stream.FULL`; every later dump not kept yet waits.
    """
    full = False
    pending = [(s, ck_windows.recursive_depth(s)) for s in config.sources]
    while pending:
        source, depth = pending.pop(0)
        found = _hold_and_list(source, config, unreadable, list_subdirs=depth > 0)
        if found is None:
            continue
        held, files, subdirs = found
        with held:
            for path in files:
                # Asked for each: copying the ones before it can outlast its waiting time.
                moment = now().timestamp()
                result = _take_dump(
                    path, config, now=moment, full=full, open_settled=held.open_dump
                )
                full = full or result.outcome == ck_stream.FULL
                yield result
        if subdirs:
            pending[:0] = [(sub, depth - 1) for sub in subdirs]


def _take_each(
    config: Config, now: Callable[[], datetime], unreadable: list[str]
) -> Iterator[ck_copy.ItemResult]:
    """Each source file's result, taken the config's system's way.

    A source that cannot be read is a line in `unreadable`, complete once this ends.
    """
    if config.dumps_only:
        yield from _take_dumps(config, now, unreadable)
        return
    listing = list_sources(config.sources)
    unreadable.extend(listing.unreadable)
    discovered = frozenset(config.discovered)
    for path in listing.files:
        only = path.parent in discovered
        yield _take_report(path, config.archive, dumps_only=only)


def _excerpt_lines(results: list[ck_copy.ItemResult]) -> tuple[str, ...]:
    """The lines a run prints for dumps over their limit: the first ones, and how many more."""
    lines = [ck_state.shown(f"{r.source}: {r.detail}") for r in results]
    kept = lines[: ck_state.MAX_FAILURES_KEPT]
    if len(lines) > len(kept):
        kept.append(f"{len(lines) - len(kept)} more dump(s) over their size limit")
    return tuple(kept)


def _add_failure(result: ck_copy.ItemResult, failures: list[str]) -> None:
    """Add the line for a failed `result` to `failures`, a full drive's ahead of the rest.

    Only the first lines are kept, each cut at its end when long, so what a full drive's says
    also comes before the path.
    """
    if result.outcome == ck_stream.FULL:
        line = f"{result.detail}; the first not copied is {result.source}"
        failures.insert(0, ck_state.shown(line))
    else:
        failures.append(ck_state.shown(f"{result.source}: {result.detail}"))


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
    config: Config,
    *,
    now: Callable[[], datetime],
    awake_s: Callable[[], int | None],
) -> tuple[ck_state.RunRecord, ck_presence.PresenceSnapshot, tuple[str, ...]]:
    """Archive all source and inbox reports: the run record, presence, and lines to print."""
    unread_sources: list[str] = []
    counts: Counter[str] = Counter()
    failures: list[str] = []
    active_targets: set[str] = set()
    retired_targets: set[str] = set()
    source_failures = 0
    over_limit: list[ck_copy.ItemResult] = []
    for result in _take_each(config, now, unread_sources):
        path = result.source
        counts[result.outcome] += 1
        if result.outcome in (ck_stream.EXCERPT, ck_stream.NO_EXCERPT):
            over_limit.append(result)
        if result.outcome in (ck_copy.FAILED, ck_stream.FULL):
            source_failures += 1
            _add_failure(result, failures)
        elif result.target is not None:
            rel = result.target.relative_to(config.archive).as_posix()
            if path.parent.name == "Retired":
                retired_targets.add(rel)
            else:
                active_targets.add(rel)
    # Before the inbox adds its own to the count.
    waiting_dumps = counts[ck_inbox.WAITING]
    # A copy there was no room for is a failure in the record, which has no count of its own.
    counts[ck_copy.FAILED] += counts[ck_stream.FULL]
    counts[ck_copy.COPIED] += counts[ck_stream.EXCERPT]
    counts[SKIPPED] += counts[ck_stream.NO_EXCERPT]
    finished = now()
    finished_iso = finished.isoformat(timespec="seconds")
    scan_problems = (
        *(ck_state.shown(line) for line in config.source_problems),
        *unread_sources,
    )
    unreadable = scan_problems + _archive_inbox(config, finished, counts, failures)
    found_names, discovered_more = ck_state.fit_names(config.discovered_names)
    unlisted_names, unlisted_more = ck_state.fit_names(config.unlisted_names)
    snapshot, archive_total, archive_retired, archive_deleted = _build_presence(
        config,
        finished_iso,
        active_targets,
        retired_targets,
        # A device folder left unread may still hold a report, so none is taken as pruned.
        complete=not scan_problems and source_failures == 0,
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
        waiting_dumps=waiting_dumps,
        awake_s=cw_windows.usable_awake_s(awake_s()),
        no_excerpt=counts[ck_stream.NO_EXCERPT],
    )
    return record, snapshot, _excerpt_lines(over_limit)


def _awake_unknown() -> None:
    """The awake clock of a caller that has none."""


def archive_all(config: Config, *, now: Callable[[], datetime]) -> ck_state.RunRecord:
    """Keep every real crash report in the sources, then the inbox's; return the record.

    A discovered source, and every source on Windows, keeps its minidumps only. The folders
    discovery found and could not list go into the record by name, at most
    `MAX_DISCOVERY_KEPT` of each, a name too long to carry left out (`ck_state.fit_names`),
    with counts of the rest. Failure and unreadable-source lines are capped too
    (`MAX_FAILURES_KEPT`, `MAX_UNREADABLE_KEPT`), with exact counts beyond them, and each
    kept line is clipped (`ck_state.clip_line`), so planted folders cannot grow the record
    past what its reader accepts.
    """
    return _archive_with_presence(config, now=now, awake_s=_awake_unknown)[0]


def _take_lock(path: Path, platform: str) -> run_lock.Lock | None:
    """The run lock at `path`, or None when another run holds it.

    Private everywhere but Windows, where `run_lock` refuses a private lock for want of
    `O_NOFOLLOW`. There the default state folder, inside the user's profile, keeps other
    accounts out; a `--state` elsewhere rests on that folder's own permissions.
    """
    if platform == "win32":
        return run_lock.acquire(path)
    return run_lock.acquire(path, private=True)


def run_once(
    config: Config,
    state: Path,
    *,
    now: Callable[[], datetime],
    platform: str,
    err: TextIO | None = None,
    awake_s: Callable[[], int | None] = _awake_unknown,
) -> ck_state.RunRecord | None:
    """Run once under the lock and record the result; None when another run holds the lock.

    Stepping aside is safe: the run holding the lock lists the folders after this one fired,
    or the next trigger picks the file up.

    On Windows it first removes what an interrupted run left in the archive (`ck_staging`);
    what cannot be removed is a line on `err`, never a failed run.
    """
    said = err if err is not None else sys.stderr
    lock = _take_lock(state / ck_state.LOCK_NAME, platform)
    if lock is None:
        return None
    with lock:
        if config.dumps_only:
            for line in ck_staging.remove_leftovers(config.archive):
                print(f"crashkeep: {line}", file=said)
        record, snapshot, lines = _archive_with_presence(
            config, now=now, awake_s=awake_s
        )
        for line in lines:
            print(f"crashkeep: {line}", file=said)
        ck_state.write_last_run(state, record)
        try:
            ck_presence.write_presence(state, snapshot)
        except ck_presence.PresenceTooLarge as exc:
            print(f"crashkeep: {exc}", file=said)
        return record

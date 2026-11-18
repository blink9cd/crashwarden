"""One crashkeep run: take the lock, list every source, keep each real crash report, record.

A source folder that does not exist is silently empty (a Mac without a `Retired` folder is
normal); one that exists but cannot be read is recorded, for `--mode status` to report. One
bad file fails only itself. A file whose name alone decides it (anything but an `.ips`) is
not opened to classify it, so an unreadable one skipped by its type is a skip, not a
failure. The classifier sees at most `PREFIX_BYTES` of each `.ips`, and its reasons are
never stored: a skip is only counted, so a hostile header cannot grow the record.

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
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import ck_copy
import ck_libs
import ck_state
from ck_classify import PREFIX_BYTES, Kind, Verdict, classify, classify_by_name
from ck_config import Config

ck_libs.install(Path(__file__).resolve(), ("run_lock",))

import run_lock  # noqa: E402 - found only once ck_libs.install above has run

SKIPPED = "skipped"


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


def _verdict(path: Path) -> Verdict:
    """Classify `path`, opening it only when its name alone does not decide (an `.ips`)."""
    by_name = classify_by_name(path.name)
    if by_name is not None:
        return by_name
    return classify(path.name, _read_prefix(path))


def archive_all(config: Config, *, now: Callable[[], datetime]) -> ck_state.RunRecord:
    """Keep every real crash report in the sources; return the run's record."""
    listing = list_sources(config.sources)
    counts: Counter[str] = Counter()
    failures: list[str] = []
    for path in listing.files:
        try:
            verdict = _verdict(path)
        except OSError as exc:
            counts[ck_copy.FAILED] += 1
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
            failures.append(ck_state.shown(f"{path}: {result.detail}"))
    return ck_state.RunRecord(
        finished=now().isoformat(timespec="seconds"),
        copied=counts[ck_copy.COPIED],
        present=counts[ck_copy.PRESENT],
        skipped=counts[SKIPPED],
        failed=counts[ck_copy.FAILED],
        unreadable=listing.unreadable,
        failures=tuple(failures[: ck_state.MAX_FAILURES_KEPT]),
    )


def run_once(
    config: Config, state: Path, *, now: Callable[[], datetime]
) -> ck_state.RunRecord | None:
    """Run once under the lock and record the result; None when another run holds the lock.

    Stepping aside is safe: the run holding the lock lists the folders after this one fired,
    or the next trigger picks the file up.
    """
    lock = run_lock.acquire(state / ck_state.LOCK_NAME, private=True)
    if lock is None:
        return None
    with lock:
        record = archive_all(config, now=now)
        ck_state.write_last_run(state, record)
        return record

"""Copy one crash report into the archive: month folder, never overwriting, verified.

A copy lands in `<archive>/<YYYY-MM>/` by the report's modification month. A same-named file
with the same content means the report is already kept; one with different content means a
different report of that name, so the new copy takes a numeric suffix. Each copy is written
atomically, then read back and compared by SHA-256 before it counts.

A report caught while macOS is still writing it reads shorter than the finished file; when
the finished file later differs from that early copy, it is kept beside it under a suffix,
so nothing is lost. The archive and month folders are created private (0700), and each copy
is private (0600), because crash reports carry personal data.

macOS prunes old reports on its own schedule, so a source listed by the run can be gone by
the time it is read: that is `PRUNED`, not a failure. Only the source's read can find it
gone; the copy is written from the bytes already read, so a source pruned after its read is
still kept whole, and the staging file renamed into place never leaves a partial copy.

`keep_read` writes bytes a caller already read, under another name or into a given folder:
the sanitizer inbox keeps a report as `<name>.sanitizer` and its sidecar beside it, under the
report's archived name, never a suffix of its own, so the pair cannot split. A different
sidecar already kept at that name stays, and the new one is skipped.

Importing this module puts the shared `atomic_write` library on `sys.path` through
`ck_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run

COPIED = "copied"
PRESENT = "present"
FAILED = "failed"
PRUNED = "pruned"
#: Not a copy outcome: what a run counts for a file it does not keep.
SKIPPED = "skipped"
ARCHIVE_FILE_MODE = 0o600
ARCHIVE_DIR_MODE = 0o700
#: Far above any real report; a larger file in a report folder is not one.
MAX_REPORT_BYTES = 64 * 1024 * 1024
#: How many different same-named reports one month folder may hold.
MAX_SAME_NAME = 1000


@dataclass(frozen=True)
class ItemResult:
    """What happened to one source file, and the detail for a failure or a copy."""

    source: Path
    outcome: str
    detail: str
    #: The archived copy, for `COPIED` and `PRESENT`; None otherwise.
    target: Path | None = None


def file_digest(path: Path) -> str:
    """Return the SHA-256 hex digest of the file at `path`."""
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def candidate_names(name: str) -> Iterator[str]:
    """Yield `name`, then `stem.1.ext`, `stem.2.ext`, ... up to `MAX_SAME_NAME` names."""
    yield name
    stem, dot, ext = name.rpartition(".")
    for n in range(1, MAX_SAME_NAME):
        # A name with no dot, or only a leading one (".a"), has no extension to keep last.
        yield f"{stem}.{n}.{ext}" if dot and stem else f"{name}.{n}"


def _pick_target(
    folder: Path, name: str, want: str, *, exact: bool = False
) -> tuple[Path | None, bool]:
    """Return (path to write, False), (identical copy, True), or (None, False) when full.

    With `exact`, `name` is the only candidate: no numeric suffix is tried.
    """
    for candidate in (name,) if exact else candidate_names(name):
        target = folder / candidate
        # lexists, not exists: a dangling link reads as free to exists(), and the rename
        # into place would destroy the link. Any entry at the name, live or not, is taken.
        if not os.path.lexists(target):
            return target, False
        if not target.is_symlink() and target.is_file() and file_digest(target) == want:
            return target, True
    return None, False


def month_folder(archive: Path, mtime: float) -> Path:
    """Create (private, when new) and return the archive's folder for `mtime`'s month.

    `mkdir(parents=True, mode=...)` applies the mode to the leaf only, so the archive root
    is made in its own call to get 0700 too. A folder that already exists keeps its mode.
    """
    archive.mkdir(parents=True, exist_ok=True, mode=ARCHIVE_DIR_MODE)
    folder = archive / time.strftime("%Y-%m", time.localtime(mtime))
    folder.mkdir(exist_ok=True, mode=ARCHIVE_DIR_MODE)
    return folder


def archive_one(
    source: Path, archive: Path, *, read_back: Callable[[Path], str] = file_digest
) -> ItemResult:
    """Copy `source` into `archive`; one failure is this item's result, never an exception.

    A source that is a link, not a regular file, or over `MAX_REPORT_BYTES` fails with
    `atomic_write.ReadRefused` named in the detail; one gone before its read is `PRUNED`.
    """
    try:
        # Not stat-then-read: a link or a pipe swapped in after the listing would be
        # followed (a link to /dev/zero reads forever) or waited on. This refuses both,
        # caps the read, and gives the status of the very file the bytes came from.
        read = atomic_write.read_bytes_nofollow(source, max_bytes=MAX_REPORT_BYTES)
    except FileNotFoundError:
        # Caught here only: a missing file after this point is the archive's, a failure.
        return ItemResult(source, PRUNED, "gone before it was read")
    except OSError as exc:
        return failed_result(source, exc)
    return keep_read(source, archive, read, read_back=read_back)


def keep_read(
    source: Path,
    archive: Path,
    read: atomic_write.NofollowRead,
    *,
    name: str | None = None,
    folder: Path | None = None,
    exact: bool = False,
    read_back: Callable[[Path], str] = file_digest,
) -> ItemResult:
    """Keep the bytes already read from `source`; one failure is the result, not raised.

    `name` replaces the source's own name, `folder` the month folder of the read's
    modification time, and `exact` refuses a numeric suffix: a different file already at
    the name is then `SKIPPED`, never overwritten and never a failure, so a source that
    changed after it was kept (a producer writing a sidecar again) cannot fail every run.
    """
    try:
        if folder is None:
            folder = month_folder(archive, read.status.st_mtime)
    except (OSError, OverflowError, ValueError) as exc:
        # OverflowError and ValueError: `localtime` of a time no calendar holds, past
        # year 9999 or not a number, which a volume other than APFS can carry.
        return failed_result(source, exc)
    try:
        return _keep(source, folder, read, read_back, name or source.name, exact)
    except OSError as exc:
        return failed_result(source, exc)


def _keep(
    source: Path,
    folder: Path,
    read: atomic_write.NofollowRead,
    read_back: Callable[[Path], str],
    name: str,
    exact: bool,
) -> ItemResult:
    """Write the bytes already read from `source` into `folder` as `name`, verified.

    :raises OSError: the archive could not be written or read back.
    """
    data, info = read.data, read.status
    want = hashlib.sha256(data).hexdigest()
    target, present = _pick_target(folder, name, want, exact=exact)
    if target is None and exact:
        return ItemResult(
            source, SKIPPED, f"a different file is already archived as {name}"
        )
    if target is None:
        taken = f"{MAX_SAME_NAME} different files already named {name}"
        return ItemResult(source, FAILED, taken)
    if present:
        return ItemResult(source, PRESENT, str(target), target)
    # The free name was checked just above; a run holds the run lock, so no second
    # crashkeep can take it between the check and this rename. `replace_bytes`, not
    # `create_bytes`: an archive on exFAT (an SD card, say) has no hard links.
    # `mode` is set on the staging file before its bytes, so the copy is never wider.
    atomic_write.replace_bytes(target, data, mode=ARCHIVE_FILE_MODE)
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    if read_back(target) != want:
        # Only this just-written copy of our own is removed; the source is untouched
        # and is retried on the next run.
        target.unlink(missing_ok=True)
        return ItemResult(
            source, FAILED, "the copy read back different from the source"
        )
    return ItemResult(source, COPIED, str(target), target)


def failed_result(source: Path, exc: Exception) -> ItemResult:
    """The failed result for `source`, naming the error's type."""
    return ItemResult(source, FAILED, f"{type(exc).__name__}: {exc}")

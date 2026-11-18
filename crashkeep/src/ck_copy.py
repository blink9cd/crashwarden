"""Copy one crash report into the archive: month folder, never overwriting, verified.

A copy lands in `<archive>/<YYYY-MM>/` by the report's modification month. A same-named file
with the same content means the report is already kept; one with different content means a
different report of that name, so the new copy takes a numeric suffix. Each copy is written
atomically, then read back and compared by SHA-256 before it counts.

A report caught while macOS is still writing it reads shorter than the finished file; when
the finished file later differs from that early copy, it is kept beside it under a suffix,
so nothing is lost. The archive and month folders are created private (0700), and each copy
is private (0600), because crash reports carry personal data.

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


def _pick_target(folder: Path, name: str, want: str) -> tuple[Path | None, bool]:
    """Return (path to write, False), (identical copy, True), or (None, False) when full."""
    for candidate in candidate_names(name):
        target = folder / candidate
        # lexists, not exists: a dangling link reads as free to exists(), and the rename
        # into place would destroy the link. Any entry at the name, live or not, is taken.
        if not os.path.lexists(target):
            return target, False
        if target.is_file() and file_digest(target) == want:
            return target, True
    return None, False


def _month_folder(archive: Path, mtime: float) -> Path:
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
    `atomic_write.ReadRefused` named in the detail.
    """
    try:
        # Not stat-then-read: a link or a pipe swapped in after the listing would be
        # followed (a link to /dev/zero reads for ever) or waited on. This refuses both,
        # caps the read, and gives the status of the very file the bytes came from.
        read = atomic_write.read_bytes_nofollow(source, max_bytes=MAX_REPORT_BYTES)
        data, info = read.data, read.status
        folder = _month_folder(archive, info.st_mtime)
        want = hashlib.sha256(data).hexdigest()
        target, present = _pick_target(folder, source.name, want)
        if target is None:
            return ItemResult(
                source,
                FAILED,
                f"{MAX_SAME_NAME} different files already named {source.name}",
            )
        if present:
            return ItemResult(source, PRESENT, str(target))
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
        return ItemResult(source, COPIED, str(target))
    except OSError as exc:
        return ItemResult(source, FAILED, f"{type(exc).__name__}: {exc}")

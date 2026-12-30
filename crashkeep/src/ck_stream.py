"""Copy one settled crash dump of any size into the archive, a piece at a time.

Windows' counterpart of `ck_copy.archive_one`, for dumps too big to hold in memory: a lab
program's full dump runs to gigabytes. The archive's layout, names, and privacy are
`ck_copy`'s own. What differs:

- A dump that may still be growing waits for a later run: one changed in the last
  `SETTLE_SECONDS`, or that a program still has open for writing.
- A dump already kept is told by its size and modification time alone, so one seen again on
  every run is not read again. A copy therefore takes its source's time before it is renamed
  into place: every copy at a final name has it.
- A dump is opened once: what it is, its size and time, and its bytes all come from the one
  descriptor, so nothing put at its name since can stand in for any of them.
- A dump over its size limit is not copied: an excerpt of it is (`ck_excerpt`), named
  `<stem>.excerpt.dmp`. A whole dump whose own name ends that way is archived as
  `<stem>.excerpt.whole.dmp`, so a name alone tells the two apart. A dump that gives no
  excerpt is `NO_EXCERPT`, a skip.
- A copy that would leave the drive under `KEEP_FREE_BYTES` is not made. The outcome is
  `FULL`, at which a run stops copying.

The copy is written to a staging file beside its final name, hashed on the way, read back,
and only then renamed. A failure removes the staging file and nothing else. The source may be
deleted while it is copied: once it is open, nothing here needs its name again.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from io import FileIO
from pathlib import Path

import ck_copy
import ck_libs
from ck_classify import PREFIX_BYTES, Kind, classify_minidump
from ck_copy import ItemResult
from ck_excerpt import ExcerptError, build_excerpt
from ck_inbox import WAITING
from ck_open_windows import StillOpen

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run

_MB = 1024**2
_GB = 1024**3
#: The cap on a lab program's full dump; any other's is `ck_copy.MAX_REPORT_BYTES`.
MAX_LAB_BYTES = 4 * _GB
#: What a copy leaves free on the archive's drive.
KEEP_FREE_BYTES = 10 * _GB
#: How long a dump must have been left alone before it is taken for finished.
SETTLE_SECONDS = 60
PIECE_BYTES = 1024 * 1024
#: A dump's suffix, in the one case the archive's readers match.
DUMP_SUFFIX = ".dmp"
#: The outcome of a copy there was no room for: a failure that also ends the run's copying.
FULL = "full"
#: The outcome of an excerpt kept in place of a dump over its limit: a copy like any other.
EXCERPT = "excerpt"
#: The outcome of such a dump that gives no excerpt: a skip, but one to name.
NO_EXCERPT = "no excerpt"
#: What an excerpt's name has before the suffix, and what a whole dump's gets after that.
_EXCERPT_MARK = ".excerpt"
_WHOLE_MARK = ".whole"
#: A name an excerpt can have, one of several of that name included, in any case.
_EXCERPT_NAME = re.compile(
    re.escape(_EXCERPT_MARK) + r"(?:\.[0-9]+)?" + re.escape(DUMP_SUFFIX) + r"\Z",
    re.IGNORECASE,
)
#: How many random bytes a staging name holds, written as hexadecimal digits.
STAGING_TOKEN_BYTES = 8
#: What can go wrong with one dump. OverflowError and ValueError: `localtime` of a time no
#: calendar holds.
_ITEM_ERRORS = (OSError, OverflowError, ValueError)


def is_dump_name(name: str) -> bool:
    """Whether `name` ends in `DUMP_SUFFIX`, in any case: Windows' names ignore it."""
    return name.casefold().endswith(DUMP_SUFFIX)


def _archived_name(name: str) -> str:
    """The name a whole dump called `name` is archived under, never one an excerpt can have.

    `name` is one `is_dump_name` takes: nothing else is archived by this module.

    Its suffix is in `DUMP_SUFFIX`'s own case. The archive's readers match the suffix as
    written, so `TOOL.DMP` would be kept and then seen by none of them.
    """
    mark = _WHOLE_MARK if _EXCERPT_NAME.search(name) else ""
    return name[: -len(DUMP_SUFFIX)] + mark + DUMP_SUFFIX


def _excerpt_name(name: str) -> str:
    """The name the excerpt of a dump called `name` is archived under."""
    return name[: -len(DUMP_SUFFIX)] + _EXCERPT_MARK + DUMP_SUFFIX


def free_bytes(folder: Path) -> int:
    """The free space on the drive holding `folder`."""
    return shutil.disk_usage(folder).free


def failed(source: Path, exc: Exception) -> ItemResult:
    """The failed result for `source`, without the path a system error repeats.

    Any note added to `exc` (a staging file left behind, say) follows its own text.
    """
    why = getattr(exc, "strerror", None) or exc
    detail = "; ".join((f"{type(exc).__name__}: {why}", *getattr(exc, "__notes__", ())))
    return ItemResult(source, ck_copy.FAILED, detail)


def pruned(source: Path) -> ItemResult:
    """The result for a `source` gone before it was read."""
    return ItemResult(source, ck_copy.PRUNED, "gone before it was read")


def _not_found(source: Path) -> ItemResult:
    """The result for a `source` the system could not find: pruned only if it really left.

    Windows also reports a path it finds too long as missing. The one folder listed to tell
    is the source's own, which the run listed to find it.
    """
    try:
        with os.scandir(source.parent) as entries:
            stays = any(entry.name == source.name for entry in entries)
    except FileNotFoundError:
        stays = False
    except OSError as exc:
        return failed(source, exc)
    if not stays:
        return pruned(source)
    why = (
        "it is still in its folder but could not be found by its path, which at "
        f"{len(str(source))} characters may be too long"
    )
    return ItemResult(source, ck_copy.FAILED, why)


def still_open(source: Path) -> ItemResult:
    """The result for a `source` some program has not finished writing."""
    return ItemResult(source, WAITING, "a program still has it open")


def _just_changed(source: Path, info: os.stat_result, now: float) -> ItemResult | None:
    """The waiting result when `info` is of a file changed in the last `SETTLE_SECONDS`.

    A time ahead of `now` does not wait: a clock set back would hold its dump for as long.
    """
    if 0 <= now - info.st_mtime <= SETTLE_SECONDS:
        return ItemResult(source, WAITING, "changed in the last minute")
    return None


def _size_text(size: int) -> str:
    """`size` in GB, or in MB when it is under one."""
    return f"{size / _GB:.1f} GB" if size >= _GB else f"{size / _MB:.1f} MB"


def _kept_by_status(
    archive: Path, name: str, info: os.stat_result, *, any_size: bool = False
) -> Path | None:
    """The archived copy of `name` with `info`'s own size and time, reading no file.

    With `any_size` the time alone decides: an excerpt's size is not its dump's. The month
    folder is only named here, as `ck_copy.month_folder` names it, never made.
    """
    folder = archive / time.strftime("%Y-%m", time.localtime(info.st_mtime))
    for candidate in ck_copy.candidate_names(name):
        target = folder / candidate
        try:
            kept = target.lstat()
        except FileNotFoundError:
            return None
        same = kept.st_mtime_ns == info.st_mtime_ns and (
            any_size or kept.st_size == info.st_size
        )
        if (
            same
            and stat.S_ISREG(kept.st_mode)
            and not atomic_write.is_link_like(
                kept.st_mode, getattr(kept, "st_file_attributes", 0)
            )
        ):
            return target
    return None


def without_opening(
    source: Path, archive: Path, *, max_bytes: int, now: float
) -> ItemResult | None:
    """The result for `source` when its status alone gives one, or None: it must be read.

    That is a dump already kept, whole or as an excerpt, one just changed, and one gone.
    """
    try:
        info = source.lstat()
    except FileNotFoundError:
        return _not_found(source)
    except OSError as exc:
        return failed(source, exc)
    try:
        if not stat.S_ISREG(info.st_mode) or atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            raise atomic_write.ReadRefused(f"{source.name} is not a regular file")
        kept = _kept_by_status(archive, _archived_name(source.name), info)
        if kept is None and info.st_size > max_bytes:
            name = _excerpt_name(source.name)
            kept = _kept_by_status(archive, name, info, any_size=True)
        if kept is not None:
            return ItemResult(source, ck_copy.PRESENT, str(kept), kept)
        return _just_changed(source, info, now)
    except _ITEM_ERRORS as exc:
        return failed(source, exc)


def _pieces(handle: FileIO, size: int) -> Iterator[bytes]:
    """The file's bytes from its start, at most `PIECE_BYTES` at once and `size` in all.

    :raises atomic_write.ReadRefused: the file does not end exactly at `size`.
    """
    handle.seek(0)
    left = size
    while left:
        piece = handle.read(min(PIECE_BYTES, left))
        if not piece:
            break
        left -= len(piece)
        yield piece
    if left or handle.read(1):
        raise atomic_write.ReadRefused("it changed size while it was read")


@dataclass(frozen=True)
class _Content:
    """What is to be archived: its name, its size, and its bytes, from the start each time."""

    name: str
    size: int
    pieces: Callable[[], Iterable[bytes]]

    def digest(self) -> str:
        """The SHA-256 of the bytes, read in pieces."""
        digest = hashlib.sha256()
        for piece in self.pieces():
            digest.update(piece)
        return digest.hexdigest()


def _find_target(folder: Path, content: _Content) -> tuple[Path | None, bool]:
    """As `ck_copy` picks one: (free path, False), (identical copy, True), or (None, False).

    Only a kept file of the same size is read, and the content only when there is one.
    """
    want = None
    for candidate in ck_copy.candidate_names(content.name):
        target = folder / candidate
        # lstat: a dangling link is not a free name either, and a link is never followed.
        try:
            info = target.lstat()
        except FileNotFoundError:
            return target, False
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            continue
        if stat.S_ISREG(info.st_mode) and info.st_size == content.size:
            want = want or content.digest()
            if ck_copy.file_digest(target) == want:
                return target, True
    return None, False


def _discard(staging: Path, cause: BaseException) -> None:
    """Remove `staging` after `cause`; when it stays, say so in a note on `cause`."""
    try:
        staging.unlink(missing_ok=True)
    except OSError as exc:
        name = f"{staging.parent.name}/{staging.name}"
        cause.add_note(f"{name} was left behind: {exc.strerror or exc}")


def _copy(content: _Content, info: os.stat_result, target: Path) -> None:
    """Write `content` to `target`, a free name, with the times in its source's `info`.

    :raises OSError: the source could not be read, or the copy written, or it read back
        different.
    """
    token = secrets.token_hex(STAGING_TOKEN_BYTES)
    staging = target.with_name(atomic_write.staging_name(target.name, token))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(staging, flags, ck_copy.ARCHIVE_FILE_MODE)
    try:
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "wb") as out:
            for piece in content.pieces():
                digest.update(piece)
                out.write(piece)
            out.flush()
            os.fsync(out.fileno())
        # Before the rename, so a run stopped here leaves no copy its next run must read.
        os.utime(staging, ns=(info.st_atime_ns, info.st_mtime_ns))
        if ck_copy.file_digest(staging) != digest.hexdigest():
            raise OSError("the copy read back different from the source")
        # Not `replace`: on Windows a rename refuses a name something has since taken.
        os.rename(staging, target)
    except BaseException as exc:
        _discard(staging, exc)
        raise


def _store(
    source: Path,
    folder: Path,
    content: _Content,
    info: os.stat_result,
    free: Callable[[Path], int],
) -> ItemResult:
    """Archive `content`, all or part of `source`, in the month's `folder`.

    :raises OSError: the source could not be read, or the archive written or read back.
    """
    target, present = _find_target(folder, content)
    if target is None:
        taken = f"{ck_copy.MAX_SAME_NAME} different files already named {content.name}"
        return ItemResult(source, ck_copy.FAILED, taken)
    if present:
        return ItemResult(source, ck_copy.PRESENT, str(target), target)
    space = free(folder)
    if space - content.size < KEEP_FREE_BYTES:
        why = (
            f"only {space / _GB:.1f} GB is free on the archive's drive, and a copy must "
            f"leave {KEEP_FREE_BYTES // _GB} GB; nothing more is copied this run"
        )
        return ItemResult(source, FULL, why)
    _copy(content, info, target)
    return ItemResult(source, ck_copy.COPIED, str(target), target)


def _keep_excerpt(
    source: Path,
    archive: Path,
    handle: FileIO,
    info: os.stat_result,
    *,
    max_bytes: int,
    free: Callable[[Path], int],
    is_browser_dump: Callable[[Path], bool],
) -> ItemResult:
    """Keep an excerpt of the open dump, which is over `max_bytes`; `NO_EXCERPT` if it gives none.

    :raises OSError: the source could not be read, or the archive written or read back.
    """
    over = f"the dump is {_size_text(info.st_size)}, over the {_size_text(max_bytes)} limit"
    if is_browser_dump(source):
        why = f"not kept: {over}, and an excerpt would mean reading a browser's memory"
        return ItemResult(source, NO_EXCERPT, why)
    try:
        data = build_excerpt(handle)
    except ExcerptError as exc:
        why = f"not kept: {over}, and gives no excerpt: {exc}"
        return ItemResult(source, NO_EXCERPT, why)
    # Asked again, of all of it: a big dump's exception can be past the prefix read of it.
    verdict = classify_minidump(data)
    if verdict.kind is Kind.SKIP:
        return ItemResult(source, ck_copy.SKIPPED, verdict.reason)
    folder = ck_copy.month_folder(archive, info.st_mtime)
    content = _Content(_excerpt_name(source.name), len(data), lambda: (data,))
    result = _store(source, folder, content, info, free)
    if result.outcome != ck_copy.COPIED:
        return result
    return replace(result, outcome=EXCERPT, detail=f"kept as an excerpt: {over}")


def _keep(
    source: Path,
    archive: Path,
    handle: FileIO,
    *,
    max_bytes: int,
    free: Callable[[Path], int],
    now: float,
    is_browser_dump: Callable[[Path], bool],
) -> ItemResult:
    """Keep the open dump, judged again by the status of the very file that was opened.

    :raises OSError: it was refused, or the archive could not be written or read back.
    """
    info = os.fstat(handle.fileno())
    waits = _just_changed(source, info, now)
    if waits is not None:
        return waits
    verdict = classify_minidump(handle.read(PREFIX_BYTES))
    if verdict.kind is Kind.SKIP:
        return ItemResult(source, ck_copy.SKIPPED, verdict.reason)
    if info.st_size > max_bytes:
        return _keep_excerpt(
            source,
            archive,
            handle,
            info,
            max_bytes=max_bytes,
            free=free,
            is_browser_dump=is_browser_dump,
        )
    folder = ck_copy.month_folder(archive, info.st_mtime)
    content = _Content(
        _archived_name(source.name),
        info.st_size,
        lambda: _pieces(handle, info.st_size),
    )
    return _store(source, folder, content, info, free)


def archive_stream(
    source: Path,
    archive: Path,
    *,
    max_bytes: int,
    free: Callable[[Path], int],
    now: float,
    open_settled: Callable[[Path], int],
    is_browser_dump: Callable[[Path], bool],
) -> ItemResult:
    """Copy `source` into `archive`; one failure is this item's result, never an exception.

    One over `max_bytes` is kept as an excerpt, or is `NO_EXCERPT`, as every one is that
    `is_browser_dump` says is a browser's.

    `free` answers for a folder's drive, `now` is the time in seconds since the epoch, and
    `open_settled` opens the source or raises as `ck_open_windows.open_settled` does.
    """
    early = without_opening(source, archive, max_bytes=max_bytes, now=now)
    if early is not None:
        return early
    try:
        descriptor = open_settled(source)
    except StillOpen:
        return still_open(source)
    except FileNotFoundError:
        # Caught here only: a missing file after this point is the archive's, a failure.
        return pruned(source)
    except OSError as exc:
        return failed(source, exc)
    with FileIO(descriptor, "rb") as handle:
        try:
            return _keep(
                source,
                archive,
                handle,
                max_bytes=max_bytes,
                free=free,
                now=now,
                is_browser_dump=is_browser_dump,
            )
        except _ITEM_ERRORS as exc:
            return failed(source, exc)

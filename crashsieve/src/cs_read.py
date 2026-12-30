"""The two careful reads every sweep reader uses: never through a link, never on a pipe.

The archive is a folder other programs write to, and `--path` may name any file, so a
report path can be a symbolic link or a named pipe. `read_capped` reads a whole file
through `atomic_write.read_bytes_nofollow`, up to a cap; `read_head` reads only the first
bytes of a file of any size, for a sniff or a header. Both open without following the
path's last component and without blocking, so a link is refused (an `OSError`, which each
reader reports as unreadable) and a pipe with no writer is refused by its type rather than
waited on forever. Windows cannot refuse a link at the open, so both compare what the path
itself named before the open with what was opened, on every system.

The shared `atomic_write` library must already be importable: the caller installs it
through `cs_libs.install` first.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Final

import atomic_write

#: 0 where an open cannot refuse a link, as on Windows.
_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)
#: How `read_head` opens a file: read-only, as bytes (Windows would otherwise translate line
#: ends and stop at 0x1A), never through a link, never blocking on a FIFO, and not inherited
#: by a child. A flag this platform lacks is 0.
_HEAD_FLAGS: Final = (
    os.O_RDONLY
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | _NOFOLLOW
    | getattr(os, "O_CLOEXEC", 0)
)


class OverCap(Exception):
    """A regular file holds more than the cap it was read with."""


def _regular_over(path: Path, cap: int) -> bool:
    """True when `path` is a regular file, unfollowed, of more than `cap` bytes."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > cap


def read_capped(path: Path, cap: int) -> atomic_write.NofollowRead:
    """Read `path` with `atomic_write`'s no-follow read, at most `cap` bytes.

    :raises OverCap: `path` is a regular file over `cap`, so the refusal is its size.
    :raises FileNotFoundError: nothing is at `path`.
    :raises OSError: a link, a folder, a pipe, or the host's own failure.
    """
    try:
        return atomic_write.read_bytes_nofollow(path, max_bytes=cap)
    except atomic_write.ReadRefused:
        if _regular_over(path, cap):
            raise OverCap(path.name) from None
        raise


def _refuse_link(path: Path, named: os.stat_result) -> None:
    """Refuse a link the open would follow; elsewhere the open itself refuses one."""
    attributes = getattr(named, "st_file_attributes", 0)
    if not _NOFOLLOW and atomic_write.is_link_like(named.st_mode, attributes):
        raise atomic_write.ReadRefused(f"{path.name} is a link")


def _refuse_swapped(path: Path, named: os.stat_result, opened: os.stat_result) -> None:
    """Refuse an open file that is not the one `path` named, or that cannot be compared.

    Some volumes give every file the number 0; there only an open that refuses a link
    says which file it is.
    """
    if not _NOFOLLOW and not (named.st_ino and opened.st_ino):
        raise atomic_write.ReadRefused(f"{path.name} cannot be checked for a link")
    if not os.path.samestat(named, opened):
        raise atomic_write.ReadRefused(f"{path.name} was replaced as it was opened")


def read_head(path: Path, limit: int) -> bytes | None:
    """The first `limit` bytes of `path`, or None when it is not a regular file.

    Opened without following a link, and non-blocking, so a FIFO with no writer is
    refused by its type rather than waited on.

    :raises OSError: `path` is a link, is missing, was replaced as it was opened, or
        cannot be opened or read.
    """
    named = path.lstat()
    _refuse_link(path, named)
    try:
        fd = os.open(path, _HEAD_FLAGS)
    except PermissionError:
        # Windows refuses os.open on a folder with EACCES rather than opening it.
        if path.is_dir():
            return None
        raise
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            return None
        _refuse_swapped(path, named, opened)
        chunks: list[bytes] = []
        left = limit
        while left:
            chunk = os.read(fd, left)
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)

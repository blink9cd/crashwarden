"""Open a crash dump on Windows only once no program is still writing it, and never by a link.

Windows lets an open refuse every other writer. A program still writing its dump then makes
the open itself fail, so half a dump is never read, and none can start writing while the
descriptor is held. Deleting it is allowed: its owner can still rotate a dump out while it is
copied, and the descriptor reads the file to its end all the same. Python's own `open`
shares the file with writers, refuses a delete, and follows a link at the name, so
`open_settled` asks Windows directly.

That guards a path's last name only. The folders on the way were checked for links before the
run, by their paths, and a program that owns one can put a junction in its place since. So a
source folder is held open while it is listed and copied from (`hold_folder`), and each dump
opened in it must really be in the folder that is held (`HeldFolder.open_dump`).
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

import ck_libs
import ck_windows

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run


class StillOpen(OSError):
    """Another program has the file open for writing, so it may not be finished."""


if sys.platform == "win32":  # pragma: only-on win32
    import ctypes
    import msvcrt

    _GENERIC_READ = 0x80000000
    #: A folder's right to be listed. A handle without it, or another right to the data,
    #: shares with everyone whatever it asks for, and so would hold nothing.
    _FILE_LIST_DIRECTORY = 0x1
    _FILE_SHARE_READ = 0x1
    _FILE_SHARE_WRITE = 0x2
    _FILE_SHARE_DELETE = 0x4
    _OPEN_EXISTING = 3
    #: Open a link itself, for the check on the descriptor to refuse, not what it leads to.
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    #: Without this Windows opens no folder.
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _ERROR_SHARING_VIOLATION = 32
    _INVALID_HANDLE = ctypes.c_void_p(-1).value
    #: Room for the longest path Windows has, and its end mark.
    _PATH_ROOM = 32768

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_file = _kernel32.CreateFileW
    # Spelled out because ctypes takes a result for a C int, which cuts a handle short.
    _create_file.restype = ctypes.c_void_p
    _create_file.argtypes = (
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    )
    _close_handle = _kernel32.CloseHandle
    _close_handle.argtypes = (ctypes.c_void_p,)
    _final_path_name = _kernel32.GetFinalPathNameByHandleW
    _final_path_name.argtypes = (
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
    )
    _long_path_name = _kernel32.GetLongPathNameW
    _long_path_name.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)

    def _open(path: Path, access: int, share: int, flags: int) -> int:
        """A descriptor on `path` itself, a link there not followed.

        :raises StillOpen: a program has it open in a way that refuses this.
        :raises OSError: Windows refused for another reason.
        """
        handle = _create_file(
            str(path),
            access,
            share,
            None,
            _OPEN_EXISTING,
            flags | _FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        if handle == _INVALID_HANDLE:
            code = ctypes.get_last_error()
            kind = StillOpen if code == _ERROR_SHARING_VIOLATION else OSError
            # The fourth argument is Windows' own code, from which Python picks the errno
            # and, for a plain OSError, the subclass (a missing file's, say).
            raise kind(0, ctypes.FormatError(code), str(path), code)
        try:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY)
        except OSError:
            _close_handle(handle)
            raise

    def _open_alone(path: Path) -> int:
        """A descriptor on `path`, opened with every writer refused, by `_open`'s errors."""
        return _open(path, _GENERIC_READ, _FILE_SHARE_READ | _FILE_SHARE_DELETE, 0)

    def _open_folder(path: Path) -> int:
        """A descriptor on the folder at `path`, by `_open`'s errors.

        What sharing it for writing but not for deleting does:

        - Programs go on creating, renaming, and deleting files inside.
        - Until it is closed, Windows lets nobody rename or delete the folder, nor rename a
          folder above it, so no junction can take the place of any of them.

        What it does not stop: whoever may write to the folder can empty it, then turn that
        same folder into a junction. `HeldFolder` checks for that after listing it, and at
        each dump.
        """
        share = _FILE_SHARE_READ | _FILE_SHARE_WRITE
        return _open(path, _FILE_LIST_DIRECTORY, share, _FILE_FLAG_BACKUP_SEMANTICS)

    def _final_path(descriptor: int, _path: Path) -> Path:
        """Where what `descriptor` has open really is, whatever path it was opened by.

        :raises OSError: Windows cannot say, as for a drive with no letter.
        """
        text = ctypes.create_unicode_buffer(_PATH_ROOM)
        if not _final_path_name(msvcrt.get_osfhandle(descriptor), text, _PATH_ROOM, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(ck_windows.without_prefix(text.value))

    def _long_path(path: Path) -> Path:
        """`path` with each short name (`CRASHD~1`) written out, and no link followed.

        :raises OSError: Windows cannot say.
        """
        text = ctypes.create_unicode_buffer(_PATH_ROOM)
        if not _long_path_name(str(path), text, _PATH_ROOM):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(text.value)

else:  # pragma: only-on posix

    def _open_alone(path: Path) -> int:
        """A descriptor on `path`, no link followed: only the suites get here, off Windows."""
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)

    def _open_folder(path: Path) -> int:
        """A descriptor on the folder `path` leads to: only the suites, as above."""
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY)

    def _final_path(_descriptor: int, path: Path) -> Path:
        """Where `path` leads now, which is near enough for the suites."""
        return Path(os.path.realpath(path))

    def _long_path(path: Path) -> Path:
        """`path`: there are no short names here."""
        return path


def _mode_unless_link(descriptor: int, path: Path) -> int:
    """The mode of what `descriptor`, opened at `path`, has open.

    :raises atomic_write.ReadRefused: it is a link.
    """
    info = os.fstat(descriptor)
    attributes = getattr(info, "st_file_attributes", 0)
    if atomic_write.is_link_like(info.st_mode, attributes):
        raise atomic_write.ReadRefused(f"{path.name} is a link")
    return info.st_mode


def open_settled(path: Path) -> int:
    """Open the regular file at `path` for reading; the caller closes the descriptor.

    :raises StillOpen: a program is still writing it.
    :raises OSError: it is missing, refused, a link, or not a regular file.
    """
    descriptor = _open_alone(path)
    try:
        if not stat.S_ISREG(_mode_unless_link(descriptor, path)):
            raise atomic_write.ReadRefused(f"{path.name} is not a regular file")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@dataclass(frozen=True)
class HeldFolder:
    """A source folder held open by `hold_folder`: a context manager that lets it go."""

    descriptor: int
    path: Path
    #: Where it really is: the one folder its dumps may be opened in.
    real: Path

    def __enter__(self) -> HeldFolder:
        """This folder."""
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        """Let the folder go."""
        self.close()

    def close(self) -> None:
        """Let the folder go."""
        os.close(self.descriptor)

    def check(self) -> None:
        """Refuse the folder if it is a link, or not where it should be.

        :raises OSError: it is refused.
        """
        if not stat.S_ISDIR(_mode_unless_link(self.descriptor, self.path)):
            raise atomic_write.ReadRefused(f"{self.path.name} is not a folder")
        self._refuse_unless_real(_final_path(self.descriptor, self.path))

    def open_dump(self, path: Path) -> int:
        """`open_settled` on `path`, a dump listed in this folder, and really in it.

        :raises StillOpen: a program is still writing it.
        :raises OSError: it is missing or refused.
        """
        descriptor = open_settled(path)
        try:
            self._refuse_unless_real(_final_path(descriptor, path).parent)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def _refuse_unless_real(self, folder: Path) -> None:
        """Refuse a `folder` that is not `real`: a link has led there since the check."""
        if not ck_windows.is_same(folder, self.real):
            raise atomic_write.ReadRefused(
                "a link now leads to another folder, and a link is never followed"
            )


def _checked_path(folder: Path, bases: Iterable[Path]) -> Path:
    """Where `folder` really is when no link is on the way to it below its base.

    A base, the first of `bases` that `folder` is in, or else its drive, may itself be reached
    through one: that is the user's own arrangement (`ck_windows.link_problem`).

    :raises OSError: a short name on the way cannot be written out.
    """
    base = next((b for b in bases if folder.is_relative_to(b)), Path(folder.anchor))
    below = len(base.parts)
    # Asked only when there may be a short name: it can need more access than a source gives.
    if any("~" in part for part in folder.parts[below:]):
        folder = _long_path(folder)
    return ck_windows.resolved_path(base).joinpath(*folder.parts[below:])


def hold_folder(folder: Path, bases: Iterable[Path]) -> HeldFolder:
    """Open the source `folder` and hold it, once it is the very folder that was checked.

    :raises FileNotFoundError: there is no such folder.
    :raises OSError: it is refused, is not a folder, or a link leads to it below its base.
    """
    descriptor = _open_folder(folder)
    try:
        held = HeldFolder(descriptor, folder, _checked_path(folder, bases))
        held.check()
    except BaseException:
        os.close(descriptor)
        raise
    return held

"""The fixture the Windows suites share: a fake profile and Windows folder, and a scan spy.

Every folder is under the test's own temporary one, so no suite reads a real crash folder, a
real browser's folder, or the registry. The platform is handed in, so they run on any host.
"""

from __future__ import annotations

import builtins
import contextlib
import dataclasses
import io
import os
import struct
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import ck_open_windows
import ck_windows
from _ck_fixtures import NO_SYMLINKS, plenty_free

#: Off Windows a symbolic link stands in for a junction, so it needs the same permission.
NO_JUNCTIONS = sys.platform != "win32" and NO_SYMLINKS
#: What marks a junction, and the request that makes a folder one.
_MOUNT_POINT_TAG = 0xA0000003
_SET_REPARSE_POINT = 0x000900A4
NEEDS_DRIVES = "a folder on this host has no lettered drive, which a vendor's must have"


def plant_junction(link: Path, target: Path) -> None:
    """Make `link` a junction to `target`, both inside the test's own temporary folder.

    Off Windows, where there are none, a symbolic link takes its place.
    """
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def turn_into_junction(folder: Path, target: Path) -> None:
    """Make `folder`, an existing empty one, itself a junction to `target`.

    Unlike a swap by name, Windows allows this while another program holds the folder open.
    Both are inside the test's own temporary folder. Off Windows a symbolic link takes its place.
    """
    if sys.platform != "win32":
        folder.rmdir()
        folder.symlink_to(target, target_is_directory=True)
        return
    import _winapi
    import ctypes

    name = str(target).encode("utf-16-le")
    real = "\\??\\".encode("utf-16-le") + name
    # Where the two names are among the bytes after these: the real one, then the shown one.
    names = struct.pack("<HHHH", 0, len(real), len(real) + 2, len(name))
    body = names + real + bytes(2) + name + bytes(2)
    data = struct.pack("<IHH", _MOUNT_POINT_TAG, len(body), 0) + body
    # The flags open a folder, and a link as itself.
    handle = _winapi.CreateFile(
        str(folder), _winapi.GENERIC_WRITE, 7, 0, 3, 0x02200000, 0
    )
    try:
        done = ctypes.windll.kernel32.DeviceIoControl(
            ctypes.c_void_p(handle),
            _SET_REPARSE_POINT,
            data,
            len(data),
            None,
            0,
            ctypes.byref(ctypes.c_uint32()),
            None,
        )
        if not done:
            raise ctypes.WinError()
    finally:
        _winapi.CloseHandle(handle)


def _spying(real: Callable[..., Any], seen: list[Path]) -> Callable[..., Any]:
    """`real`, noting each path it is called with in `seen`."""

    def call(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, os.PathLike)):
            seen.append(Path(path))
        return real(path, *args, **kwargs)

    return call


#: Every way a folder is listed or a file opened. `io.open` is what `Path.read_bytes` and
#: its kind call, and it is a separate name from the builtin. The last two ask Windows
#: itself.
_SCANS = (
    (os, "scandir"),
    (os, "listdir"),
    (os, "open"),
    (builtins, "open"),
    (io, "open"),
    (Path, "open"),
    (ck_open_windows, "open_settled"),
    (ck_open_windows, "hold_folder"),
)
#: Every way a name is looked up without being listed or opened.
_LOOKUPS = (
    (os, "stat"),
    (os, "lstat"),
    (os.path, "exists"),
    (os.path, "lexists"),
    (os.path, "isdir"),
    (os.path, "isfile"),
    (os.path, "islink"),
    (os.path, "isjunction"),
)


@contextlib.contextmanager
def _spy(calls: tuple[tuple[Any, str], ...]) -> Iterator[list[Path]]:
    """Every path given to one of `calls` (an owner and a name in it) inside the block."""
    seen: list[Path] = []
    with contextlib.ExitStack() as stack:
        for owner, name in calls:
            spied = _spying(getattr(owner, name), seen)
            stack.enter_context(mock.patch.object(owner, name, spied))
        yield seen


def scan_spy() -> contextlib.AbstractContextManager[list[Path]]:
    """Every path listed or opened inside the block, by any of `_SCANS`."""
    return _spy(_SCANS)


def lookup_spy() -> contextlib.AbstractContextManager[list[Path]]:
    """Every path looked up inside the block, by any of `_LOOKUPS`."""
    return _spy(_LOOKUPS)


class WindowsCase(unittest.TestCase):
    """A temporary home holding `AppData`, a Windows folder, and their environment.

    As on a real drive, the home is in a folder of profiles that Windows' own is not in.
    """

    def setUp(self) -> None:
        """Make the fake profile; a source folder is made only by the test that needs it."""
        plenty_free(self)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "Users" / "home"
        self.local = self.home / "AppData" / "Local"
        self.roaming = self.home / "AppData" / "Roaming"
        self.windows = self.tmp / "Windows"
        for folder in (self.local, self.roaming, self.windows):
            folder.mkdir(parents=True)
        self.env = {
            "LOCALAPPDATA": str(self.local),
            "APPDATA": str(self.roaming),
            "SystemRoot": str(self.windows),
            "USERPROFILE": str(self.home),
        }
        self.folders = ck_windows.WindowsFolders(self.local, self.roaming, self.windows)

    def make(self, relative: str) -> Path:
        """Create `relative`, which starts `Local/` or `Roaming/`, and return it."""
        folder = self.home / "AppData" / relative
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def assert_never_below(self, seen: list[Path], *folders: Path) -> None:
        """Assert no path in `seen` is one of `folders` or below one."""
        touched = [p for p in seen if any(p.is_relative_to(f) for f in folders)]
        self.assertEqual([], touched)


def key(folder: str | Path | None, program: str | None = "tool.exe") -> Any:
    """A `LocalDumps` key naming `folder`, its other values unset."""
    text = None if folder is None else str(folder)
    return dataclasses.replace(
        ck_windows.DumpKey(program, None, None, None), folder=text
    )

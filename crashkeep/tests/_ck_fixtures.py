"""Invented crash-report bytes and file helpers for the crashkeep suites.

Every report here is made up: the process names, versions and frames are not from any real
crash, so the suites and samples carry no personal data.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import stat
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import ck_run  # puts run_lock on sys.path, so it comes first
import ck_stream
import run_lock


def _symlinks_refused() -> bool:
    """Whether this host refuses this user a symbolic link, as Windows may."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            (Path(tmp) / "link").symlink_to(tmp, target_is_directory=True)
        except OSError:
            return True
    return False


#: Asked of the host itself, since Windows allows links to some accounts and not others.
NO_SYMLINKS = _symlinks_refused()
NEEDS_SYMLINKS = "this account may not create symbolic links on this Windows host"
#: The root an invented absolute path sits under: `/`, or the current drive's on Windows.
_ROOT = Path(Path.cwd().anchor)


def at(posix: str) -> str:
    """`posix`, an invented absolute path, as this host spells one: unchanged on macOS."""
    return str(_ROOT / posix.removeprefix("/"))


def toml_path(path: Path | str) -> str:
    """`path` as a quoted TOML string, a Windows path's backslashes escaped."""
    return json.dumps(str(path), ensure_ascii=False)


def assert_mode(case: unittest.TestCase, path: Path, mode: int) -> None:
    """Assert `path`'s permission bits, on the systems that have them.

    Windows ignores a mode: there the user's profile keeps other accounts out.
    """
    if os.name == "posix":
        case.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)


def _refusing(real: Callable[..., Any], denied: Path) -> Callable[..., Any]:
    """`real`, an `os` call on a path, refused at or below `denied`."""

    def call(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, os.PathLike)) and Path(path).is_relative_to(denied):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    return call


def deny(case: unittest.TestCase, path: Path) -> None:
    """Make `path` unreadable until `case` ends: a folder unlistable, a file unopenable.

    A mode of 0 denies nothing on Windows, so there the two calls the tool reads through
    refuse the path instead, with the error a denied one gives.
    """
    if os.name == "posix":
        case.addCleanup(path.chmod, path.stat().st_mode & 0o777)
        path.chmod(0)
        return
    for name in ("scandir", "open"):
        refusing = mock.patch.object(os, name, _refusing(getattr(os, name), path))
        refusing.start()
        case.addCleanup(refusing.stop)


def plant_unreadable(case: unittest.TestCase, path: Path) -> None:
    """Have a run find `path`, a report it cannot read, until `case` ends.

    Windows holds no name with a control character, so there the listing alone names it:
    the file system is not asked to hold it, and the tool is still handed the name.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        path.write_bytes(crash_ips())
    else:
        real = ck_run._regular_files
        listed = mock.patch.object(
            ck_run,
            "_regular_files",
            lambda source: [path] if source == path.parent else real(source),
        )
        listed.start()
        case.addCleanup(listed.stop)
    deny(case, path)


def allow_macos_lock(case: unittest.TestCase) -> None:
    """Let a run on macOS's behalf take its lock on a Windows host, until `case` ends.

    There `run_lock` refuses the private lock, so the ordinary one stands in for it.
    test_ck_lock checks which lock each system asks for. Off Windows nothing is replaced.
    """
    if sys.platform != "win32":
        return
    real = run_lock.acquire

    def acquire(path: Path, *, private: bool = False) -> run_lock.Lock | None:
        return real(path)

    ordinary = mock.patch.object(run_lock, "acquire", acquire)
    ordinary.start()
    case.addCleanup(ordinary.stop)


def plenty_free(case: unittest.TestCase) -> None:
    """Have the drive answer with room to spare until `case` ends, whatever this host has."""
    room = mock.patch.object(ck_stream, "free_bytes", return_value=1 << 40)
    room.start()
    case.addCleanup(room.stop)


def crash_ips(
    proc: str = "samplecrash", *, simulated: bool = False, bug_type: str = "309"
) -> bytes:
    """Return an invented `.ips` report: a one-line JSON header, then a JSON body."""
    header = {
        "app_name": proc,
        "bug_type": bug_type,
        "name": proc,
        "os_version": "macOS 0.0",
    }
    body: dict[str, object] = {
        "procName": proc,
        "exception": {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"},
    }
    if simulated:
        body["isSimulated"] = 1  # the form macOS writes, not `true`
    return (json.dumps(header) + "\n" + json.dumps(body, indent=2) + "\n").encode()


def write_file(
    folder: Path, name: str, data: bytes, *, mtime: float | None = None
) -> Path:
    """Write `data` to `folder/name` (creating `folder`), optionally setting its mtime."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path

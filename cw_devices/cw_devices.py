"""The one folder added devices' crash logs live in, as devicepull and crashkeep both know it.

devicepull gives each added device a subfolder here, and replaces a marker file after a pull;
crashkeep watches the folder and reads each subfolder. Neither reads the other's config, so
this module is the whole of what they agree on. Standard library only, so either command's
bounded library search can load it alone.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_RELATIVE = Path("Library") / "Application Support" / "crashwarden" / "devices"
#: Replaced after a pull adds files. launchd reports a change to a watched folder's own
#: entries, never one inside a subfolder, so this is what wakes crashkeep.
MARKER_NAME = ".last-pull"
#: The most device folders read: far above any real set of devices, so planted folders
#: cannot grow a run without end.
MAX_DEVICE_FOLDERS = 64
_PRIVATE_DIR_MODE = 0o700


@dataclass(frozen=True)
class Found:
    """The device folders, and one line when some could not be read."""

    folders: tuple[Path, ...]
    problem: str | None


def devices_root(home: Path) -> Path:
    """The shared folder under `home`."""
    return home / _RELATIVE


def marker_path(home: Path) -> Path:
    """The file devicepull replaces after a pull."""
    return devices_root(home) / MARKER_NAME


def _has_symlink_ancestor(home: Path) -> bool:
    """Whether the shared folder or any folder between `home` and it is a symbolic link."""
    current = home
    for part in _RELATIVE.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def ensure_root(home: Path) -> Path:
    """Create the shared folder, or make an existing one private, and return it.

    :raises OSError: a link or a file stands in its place, or it cannot be made or made
        private.
    """
    root = devices_root(home)
    if _has_symlink_ancestor(home):
        raise OSError(f"{root} is a link")
    root.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
    _make_private(root)
    return root  # pragma: only-on posix


# An `if` rather than an assert: mypy also checks this file for win32, where `os` lacks the
# names the other branch uses, and the platform test marks them unreachable there.
if sys.platform == "win32":

    def _make_private(folder: Path) -> None:  # pragma: only-on win32
        """Refuse: nothing here can keep other accounts out of `folder`."""
        raise OSError(f"{folder} cannot be made private: Windows has no POSIX modes")

else:  # pragma: only-on posix

    def _make_private(folder: Path) -> None:
        """Set `folder` to the private mode when it has another, never through a link."""
        # Through one descriptor, so a link swapped in after ensure_root's check is refused
        # rather than followed to a folder elsewhere.
        descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if stat.S_IMODE(os.fstat(descriptor).st_mode) != _PRIVATE_DIR_MODE:
                os.fchmod(descriptor, _PRIVATE_DIR_MODE)
        finally:
            os.close(descriptor)


def _visible_subdirs(entries: Iterable[os.DirEntry[str]]) -> list[str]:
    """Sorted non-dot real directory names from an open `os.scandir` iterator."""
    return sorted(
        entry.name
        for entry in entries
        if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
    )


def device_folders(home: Path) -> Found:
    """Each device's folder, in name order: real folders only, never a link or a dot name."""
    root = devices_root(home)
    if _has_symlink_ancestor(home):
        return Found((), f"{root} is a link")
    try:
        if sys.platform != "win32":  # pragma: only-on posix
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                with os.scandir(descriptor) as entries:
                    names = _visible_subdirs(entries)
            finally:
                os.close(descriptor)
        else:  # pragma: only-on win32
            with os.scandir(root) as entries:
                names = _visible_subdirs(entries)
    except FileNotFoundError:
        return Found((), None)
    except OSError as exc:
        return Found((), f"{root}: {type(exc).__name__}")
    more = len(names) - MAX_DEVICE_FOLDERS
    problem = f"{root}: {more} more device folder(s) not read" if more > 0 else None
    return Found(tuple(root / name for name in names[:MAX_DEVICE_FOLDERS]), problem)

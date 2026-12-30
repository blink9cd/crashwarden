"""Make a run's temporary folder, and remove it whatever modes the device gave its contents.

A device can send a read-only folder, so a removal that is refused makes the refused entry's
folder writable and tries again. One that still fails is a warning line, never an error: the
next run's sweep tries it again.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

import dp_state

#: The mode of every temporary folder a run makes, and of one opened up to be removed.
WORK_DIR_MODE = 0o700
#: The prefix of every temporary folder a run makes in the state folder.
WORK_PREFIX = "work-"


def new_work(state: Path) -> Path:
    """A fresh private temporary folder under `state`, numbered past any left behind.

    Numbered, never random: an error quotes its path, and one lasting failure must read the
    same after every run. The run holds the lock, so no other run takes the same number.
    """
    number = 1
    while True:
        work = state / f"{WORK_PREFIX}{number}"
        try:
            work.mkdir(mode=WORK_DIR_MODE)
        except FileExistsError:
            number += 1
        else:
            return work


def _make_writable_and_retry(
    function: Callable[..., object], path: str, exc: BaseException
) -> None:
    """The error handler for removing a tree: make the refused entry removable, retry.

    The entry's folder is made writable, so the entry can be unlinked; a folder that
    could not be opened or emptied is itself made writable and searchable, with every
    folder under it, and removed again. An entry already gone is no error. A second
    failure propagates, and `remove_tree` turns it into a warning.
    """
    if isinstance(exc, FileNotFoundError):
        return
    if function is os.path.islink:
        # rmtree refuses a link where a work folder should be; re-raising makes that a
        # warning, where retrying `islink` would succeed and skip the link in silence.
        raise exc
    entry = Path(path)
    os.chmod(entry.parent, WORK_DIR_MODE)
    if entry.is_dir() and not entry.is_symlink():
        _open_up(entry)
        shutil.rmtree(entry)
        return
    function(path)


def _open_up(folder: Path) -> None:
    """Make `folder` and every folder under it writable and searchable, following no link."""
    os.chmod(folder, WORK_DIR_MODE)
    for parent, dirs, _files in os.walk(folder):
        for name in dirs:
            child = Path(parent, name)
            if not child.is_symlink():
                # Before the walk descends into it, so an unreadable one is listed too.
                os.chmod(child, WORK_DIR_MODE)


def remove_tree(path: Path) -> str | None:
    """Remove the temporary folder `path`; a warning line when it cannot be, else None."""
    try:
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    except OSError as exc:
        return dp_state.shown(
            f"the temporary folder {path} could not be removed "
            f"({type(exc).__name__}: {exc}); the next run tries again"
        )
    return None

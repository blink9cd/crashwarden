"""Whether a device's folder can take its reports, and what to say when it cannot.

A missing folder is one device's problem, never the whole run's. One directly in the shared
devices folder is devicepull's own, so a run makes it again, privately and never through a
link. Any other is the user's, and may be missing because its disk is not connected, so it is
never made: that would fill a folder the disk then hides.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("cw_devices",))

import cw_devices  # noqa: E402 - found only once dp_libs.install above has run

_DIR_MODE: Final = 0o700


def _is_shared(folder: Path, home: Path | None) -> bool:
    """Whether `folder` sits directly in the shared devices folder under `home`."""
    return home is not None and folder.parent == cw_devices.devices_root(home)


def problem(folder: Path, home: Path | None) -> str | None:
    """What is wrong with `folder` and what to do about it, or None; it only looks."""
    # os.path, not Path: `Path.is_dir` raises on a folder whose parent cannot be read.
    if os.path.isdir(folder):
        return None
    if os.path.lexists(folder):
        return f"{folder} is not a folder. Move it away, then try again."
    missing = f"The folder for its crash reports, {folder}, is missing."
    if _is_shared(folder, home):
        return f"{missing} The next pull makes it again."
    return f"{missing} If it is on an external disk, connect the disk, then try again."


def ready(folder: Path, home: Path | None) -> str | None:
    """Make a missing shared `folder` again; what is wrong when it is still no folder."""
    found = problem(folder, home)
    if found is None or home is None or not _is_shared(folder, home):
        return found
    if os.path.lexists(folder):
        return found
    try:
        cw_devices.ensure_root(home)
        folder.mkdir(mode=_DIR_MODE)
    except OSError as exc:
        return f"The folder for its crash reports, {folder}, could not be made: {exc}"
    return None

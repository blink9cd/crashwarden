"""Remove the staging files an interrupted run left in the archive.

`ck_stream` copies a dump to a staging file beside its final name. A run killed on the way (the
PC shut down, say) leaves that file, up to 4 GB of it, and no later run would use it again.

Only what such a run could have left is removed: a plain file, directly in a month folder of the
archive's own, whose name is exactly the one `atomic_write.staging_name` gives a dump. No link is
followed, a month folder that is one included.

The caller holds the run lock, so no other run with the same state folder is writing a staging
file found here. The lock is per state folder: two runs given different `--state` folders and one
archive do not exclude each other. Only a Windows run cleans an archive, and Windows refuses to
delete a file open for writing, so the other run's copy stays then, as a line. Deleted in the
moment between its last write and its rename, it is that run's failed item, and its source, which
nothing here touches, is copied by the next run.

A dump's name too long for `staging_name` is cut there and loses its suffix, so nothing tells its
staging file from another tool's: such a file stays.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Final

import ck_libs
import ck_state
import ck_stream
import ck_windows

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run

#: A month folder's name, as `ck_copy.month_folder` makes one.
_MONTH: Final = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
#: A dump's staging name, its shape taken from the function that names one.
_LEFTOVER: Final = re.compile(
    re.escape(atomic_write.staging_name("DUMP", "TOKEN"))
    .replace("DUMP", ".*" + re.escape(ck_stream.DUMP_SUFFIX))
    .replace("TOKEN", f"[0-9a-f]{{{2 * ck_stream.STAGING_TOKEN_BYTES}}}"),
    re.DOTALL,
)


def _is_plain_file(entry: os.DirEntry[str]) -> bool:
    """Whether `entry` is a regular file itself, not a folder, a link, or a reparse point."""
    info = entry.stat(follow_symlinks=False)
    attributes = getattr(info, "st_file_attributes", 0)
    linked = atomic_write.is_link_like(info.st_mode, attributes)
    return stat.S_ISREG(info.st_mode) and not linked


def _month_folders(archive: Path) -> list[Path]:
    """The archive's own month folders, a link to one left out.

    :raises OSError: the archive cannot be listed.
    """
    with os.scandir(archive) as entries:
        return sorted(
            Path(entry.path)
            for entry in entries
            if _MONTH.fullmatch(entry.name)
            and entry.is_dir(follow_symlinks=False)
            and not ck_windows.is_link(Path(entry.path))
        )


def _clean_month(month: Path) -> list[str]:
    """Remove the leftovers in `month`; one line for each that stays.

    :raises OSError: the folder cannot be listed.
    """
    with os.scandir(month) as entries:
        found = sorted(
            entry.name
            for entry in entries
            if _LEFTOVER.fullmatch(entry.name) and _is_plain_file(entry)
        )
    lines = []
    for name in found:
        try:
            (month / name).unlink(missing_ok=True)
        except OSError as exc:
            lines.append(
                f"{month.name}/{name}, left by an interrupted run, could not be removed: "
                f"{exc.strerror or exc}"
            )
    return lines


def _checked[T](
    look: Callable[[Path], list[T]], folder: Path, lines: list[str]
) -> list[T]:
    """What `look` finds in `folder`; nothing, and a line added, when it cannot be listed."""
    try:
        return look(folder)
    except FileNotFoundError:
        return []  # No archive yet, or a month gone since it was listed: nothing is left.
    except OSError as exc:
        lines.append(
            f"{folder} could not be checked for what an interrupted run left: "
            f"{exc.strerror or exc}"
        )
        return []


def remove_leftovers(archive: Path) -> tuple[str, ...]:
    """Remove every staging file an interrupted run left; one line for each problem.

    Each month is handled on its own, so one that cannot be listed costs the rest nothing.
    """
    lines: list[str] = []
    for month in _checked(_month_folders, archive, lines):
        lines.extend(_checked(_clean_month, month, lines))
    return tuple(ck_state.shown(line) for line in lines)

"""Put the shared libraries crashsieve imports on `sys.path`, by a bounded search.

Each library has candidate folders relative to an ancestor of this file: `<name>`, flat at
this project's root, for a shared library, and `ips_scrub/src`, the suite's sibling command,
for `ips_parse`. The search reads exactly this file's ancestors up to the root and no
further, so a library missing from the clone raises ImportError rather than being found
beside it. The folders found go ahead of site-packages on `sys.path`, so an installed
package of the same name never shadows them.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: The type of a library table: (module name, candidate folders relative to an ancestor).
Libraries = tuple[tuple[str, tuple[str, ...]], ...]


#: Where, inside an ancestor, a library's folder may sit: directly in it, as this layout
#: keeps each one at the root.
CONTAINERS = ("",)


def _shared(name: str) -> tuple[str, tuple[str, ...]]:
    """A shared library's entry: its folder in each of `CONTAINERS`, in order."""
    return (name, tuple(f"{c}/{name}" if c else name for c in CONTAINERS))


#: (module name, candidate folders relative to an ancestor), searched in order.
LIBRARIES: Libraries = (
    _shared("stdio_utf8"),
    _shared("help_formatter"),
    _shared("atomic_write"),
    ("ips_parse", ("ips_scrub/src",)),
    _shared("run_lock"),
    _shared("bounded_run"),
    _shared("os_schedule_gen"),
    # The signed launcher's loader, the suite's own sibling folder, as ips_scrub is.
    ("cw_launcher", ("cw_launcher",)),
    # The verdict crashkeep, crashsieve and devicepull print as JSON, found the same way,
    # and the shared report it builds on.
    ("cw_status", ("cw_status",)),
    # What a status asks launchd about its agent, another sibling folder.
    ("cw_agent", ("cw_agent",)),
    # The Windows tasks' scheduler seam, awake clock, and log, another sibling folder.
    ("cw_windows", ("cw_windows",)),
    _shared("status_report"),
    _shared("launchd_agent"),
    _shared("scratch_layout"),
    _shared("desktop_notify"),
    # The alert agent on Windows: its scheduler, and the task library that scheduler
    # drives, which also finds pythonw.exe; tray_kit locates the Start-menu shortcut
    # for Windows toast AUMID attribution.
    _shared("schtasks_agent"),
    _shared("agent_scheduler"),
    _shared("tray_kit"),
)

#: This file sits two folders below the root, so the root is parents[2], the third
#: ancestor. Three is therefore the exact bound, with no margin: nothing above the root is
#: read, and a library missing from it raises ImportError.
ANCESTORS_SEARCHED = 3


def _find(
    start: Path, name: str, candidates: tuple[str, ...], ancestors: int
) -> Path | None:
    """The first candidate folder holding `<name>.py`, nearest ancestor first."""
    for base in list(start.parents)[:ancestors]:
        for relative in candidates:
            folder = base / relative
            if (folder / f"{name}.py").is_file():
                return folder
    return None


def library_dirs(
    start: Path,
    libraries: Libraries = LIBRARIES,
    ancestors: int = ANCESTORS_SEARCHED,
) -> list[Path]:
    """Return the folder holding each library, searching up from `start`.

    :raises ImportError: a library is not within `ancestors` folders of `start`.
    """
    found = []
    for name, candidates in libraries:
        folder = _find(start, name, candidates, ancestors)
        if folder is None:
            raise ImportError(
                f"crashsieve: library {name!r} not found within {ancestors} folders of {start}"
            )
        found.append(folder)
    return found


def install(start: Path, libraries: Libraries = LIBRARIES) -> None:
    """Put each library folder on `sys.path` once, ahead of site-packages.

    The folders go in order right after the command's own `src/` entry (the folder holding
    `start`), or at the front when it is not on the path, so a same-named module installed
    in site-packages never shadows the copy found here. A folder already on the path stays
    where it is. Every folder is found before any is added, so a missing library changes
    nothing.
    """
    folders = library_dirs(start, libraries)
    position = _after_own_src(start.parent)
    for folder in folders:
        if str(folder) not in sys.path:
            sys.path.insert(position, str(folder))
            position += 1


def _after_own_src(src: Path) -> int:
    """The `sys.path` index just after `src`'s entry, or 0 when it has none."""
    try:
        return sys.path.index(str(src)) + 1
    except ValueError:
        return 0

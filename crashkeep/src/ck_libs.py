"""Put the shared libraries crashkeep imports on `sys.path`, by a bounded search.

Each library sits flat at this project's root, `<root>/<name>/<name>.py`. The search reads
exactly this file's ancestors up to that root and no further, so a library missing from the
clone raises ImportError rather than being found beside it. The folders found go ahead of
site-packages on `sys.path`, so an installed package of the same name never shadows them.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: Every shared library crashkeep imports, plus those they import in turn.
LIBRARIES = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "run_lock",
    "bounded_run",
    "os_schedule_gen",
    # The signed launcher's loader, a sibling of crashkeep's folder in both layouts.
    "cw_launcher",
    # The verdict crashkeep, crashsieve and devicepull print as JSON, a sibling of this
    # command's folder in both layouts.
    "cw_status",
    # Where added devices' crash logs live, which devicepull and crashkeep agree on; a
    # sibling of this command's folder in both layouts.
    "cw_devices",
    # What a status asks launchd about its agent, a sibling folder too.
    "cw_agent",
    # The Windows tasks' scheduler seam, awake clock, and log, a sibling folder too.
    "cw_windows",
    # The shared report cw_status builds on.
    "status_report",
    "launchd_agent",
    "scratch_layout",
    # The hourly task on Windows: its scheduler, and the task library that scheduler drives.
    "schtasks_agent",
    "agent_scheduler",
)

#: Where, inside an ancestor, a library's folder may sit: directly in it, as this layout
#: keeps each one at the root.
CONTAINERS = ("",)

#: This file sits two folders below the root, so the root is parents[2], the third
#: ancestor. Three is therefore the exact bound, with no margin: nothing above the root is
#: read, and a library missing from it raises ImportError.
ANCESTORS_SEARCHED = 3


def _find(start: Path, name: str, ancestors: int) -> Path | None:
    """The nearest `<container>/<name>` folder holding `<name>.py`, if any."""
    for base in list(start.parents)[:ancestors]:
        for container in CONTAINERS:
            candidate = base / container / name
            if (candidate / f"{name}.py").is_file():
                return candidate
    return None


def library_dirs(
    start: Path, names: tuple[str, ...] = LIBRARIES, ancestors: int = ANCESTORS_SEARCHED
) -> list[Path]:
    """Return the folder holding each library in `names`, searching up from `start`.

    :raises ImportError: a library is not within `ancestors` folders of `start`.
    """
    found = []
    for name in names:
        folder = _find(start, name, ancestors)
        if folder is None:
            raise ImportError(
                f"crashkeep: shared library {name!r} not found within {ancestors} folders "
                f"of {start}"
            )
        found.append(folder)
    return found


def install(start: Path, names: tuple[str, ...] = LIBRARIES) -> None:
    """Put each library folder on `sys.path` once, ahead of site-packages.

    The folders go in order right after the command's own `src/` entry (the folder holding
    `start`), or at the front when it is not on the path, so a same-named module installed
    in site-packages never shadows the copy found here. A folder already on the path stays
    where it is. Every folder is found before any is added, so a missing library changes
    nothing.
    """
    folders = library_dirs(start, names)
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

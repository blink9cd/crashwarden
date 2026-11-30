"""Put the libraries the menu-bar tool imports on `sys.path`, by a bounded search.

Importing this module does nothing; `install` does the work, as each crashwarden command's
own `*_libs` module does. Each library sits flat at this project's root,
`<root>/<name>/<name>.py`. The search reads exactly this file's ancestors up to that root
and no further, so a library missing from the clone raises ImportError rather than being
found beside it.

`signed_app` is one of the libraries: the shared build, sign and install steps a signed
app uses. Importing it, once its folder is on the path, puts its own `src/` and the
libraries its modules import (swift_gate's signing reader among them) on the path too.

Entry point assumptions: imported only, by `menubar.py`, which calls `install` and then
imports `signed_app`. A library not found is an `ImportError` naming it and where the
search started, raised before anything is added, so a broken tree fails at once.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: Every shared library the tool's own modules import: UTF-8 streams, the `--help`
#: formatter, the atomic settings write, the LaunchAgent install, crashwarden's status
#: report, and the signed-app steps.
LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "launchd_agent",
    "cw_status",
    "signed_app",
)
#: Where, inside an ancestor, a library's folder may sit: directly in it, as this layout
#: keeps each one at the root.
CONTAINERS: Final = ("",)
#: This file sits two folders below the root, so the root is parents[2], the third
#: ancestor. Three is therefore the exact bound, with no margin: nothing above the root is
#: read, and a library missing from it raises ImportError.
ANCESTORS_SEARCHED: Final = 3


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
    """The folder holding each library in `names`, searching up from `start`.

    :raises ImportError: a library is not within `ancestors` folders of `start`.
    """
    found = []
    for name in names:
        folder = _find(start, name, ancestors)
        if folder is None:
            raise ImportError(
                f"crashwarden menubar: shared library {name!r} not found within "
                f"{ancestors} folders of {start}"
            )
        found.append(folder)
    return found


def signed_app_folder(start: Path) -> Path:
    """The signed_app folder the search finds from `start`; its fixtures sit beside it."""
    return library_dirs(start, ("signed_app",))[0]


def install(start: Path, names: tuple[str, ...] = LIBRARIES) -> None:
    """Put each library folder on `sys.path` once, right after the tool's own `src/`.

    The folders go in order after the entry for the folder holding `start`, or at the
    front when it has none, so a same-named module installed in site-packages never
    shadows the copy found here. A folder already on the path stays where it is. Every
    folder is found before any is added, so a missing library changes nothing.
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

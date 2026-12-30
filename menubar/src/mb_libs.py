"""Put menubar_kit and the shared libraries the tray uses on ``sys.path``.

Importing this module does nothing; `install` does the work. The tray lives at
``<root>/menubar/src``, and the kit sits flat at this project's root,
``<root>/menubar_kit/src``. The search reads exactly this file's ancestors up to that root
and no further, so a kit missing from the clone raises ImportError rather than being found
above it; the kit's own ``mk_libs`` then finds every other library the same way, counting
from this file.

`signed_app` is one of the libraries: the shared build, sign and install steps a signed
app uses. Importing it, once its folder is on the path, puts its own `src/` and the
libraries its modules import (swift_gate's signing reader among them) on the path too.

Entry point assumptions: imported by `menubar.py`, which calls `install` once before
importing any shared library. A library not found is an `ImportError`. A missing kit
raises it before anything is added, so the path is unchanged; a library missing later
raises it after the kit's `src/` went on, which is then the only addition.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: The libraries the entry script imports, in the order they are put on ``sys.path``:
#: UTF-8 streams, the `--help` formatter, the atomic settings write, the scratch TMPDIR
#: routing, the LaunchAgent install, the signed-app steps, and the kit last.
LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "scratch_layout",
    "launchd_agent",
    "signed_app",
    "menubar_kit",
)
#: Folders searched: this file sits two folders below the root, so the root is parents[2],
#: the third ancestor, and three is the exact bound, with no margin.
ANCESTORS: Final = 3
#: Where the kit sits under an ancestor: flat at the root, as this layout keeps it.
_KIT_SHAPES: Final = (Path("menubar_kit/src"),)


def kit_src(start: Path) -> Path:
    """Return the kit's ``src`` folder found at most ``ANCESTORS`` folders above ``start``."""
    for ancestor in list(start.parents)[:ANCESTORS]:
        for shape in _KIT_SHAPES:
            if (ancestor / shape / "mk_libs.py").is_file():
                return ancestor / shape
    raise ImportError(
        f"crashwarden menubar: menubar_kit not found within {ANCESTORS} folders of "
        f"{start}"
    )


def install(start: Path | None = None) -> None:
    """Put the kit, then every library in ``LIBRARIES``, on ``sys.path``, once each."""
    origin = start if start is not None else Path(__file__).resolve()
    kit = str(kit_src(origin))
    if kit not in sys.path:
        sys.path.insert(0, kit)
    import mk_libs  # noqa: PLC0415 - importable only once the kit is on sys.path

    mk_libs.install(origin, LIBRARIES)

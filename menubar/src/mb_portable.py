"""The files the triage window works with on a Homebrew install, which has no settings.json.

`menubar.py --mode install` writes `settings.json`; a Cask install never runs it. The
Swift app then resolves its bundled `homebrew-runtime.json` instead
(`MenubarSettings.fromHomebrewRuntime`), and runs this tool with the formula's own
interpreter. `named_files` gives the Python side the same answer, so the menu and the
triage window read one waiting list and run one set of scripts.

The formula is recognized by how this process was launched, never by a guess at a
Homebrew prefix: its interpreter is ``<root>/libexec/venv/bin/python``, and the running
entry script is that same ``libexec``'s ``menubar/menubar.py``. Any other launch, an
unconfigured checkout's included, is not a formula install and names nothing.

The paths are for this request only, never to be stored. Homebrew's framework Python
resolves the ``opt`` link it was launched through, so `sys.executable`, like the entry
script, usually names the versioned Cellar folder, which the next `brew upgrade` removes.
Both forms are recognized: what is compared is where each path leads.

Entry point assumptions: imported by `mb_triage`, with `src/` and the kit's `src/` on
`sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import mb_layout

if TYPE_CHECKING:
    from app_host import Host

#: Homebrew prefix-relative paths of a formula install, as the bundle's metadata names
#: them (`mb_bundle`) and as `named_files` finds them again.
PORTABLE_ROOT_REL: Final = "libexec"
PORTABLE_PYTHON_REL: Final = "libexec/venv/bin/python"
PORTABLE_SCRIPT_REL: Final = "libexec/menubar/menubar.py"
PORTABLE_CRASHKEEP_REL: Final = "libexec/crashkeep/crashkeep.py"
PORTABLE_CRASHSIEVE_REL: Final = "libexec/crashsieve/crashsieve.py"
PORTABLE_DEVICEPULL_REL: Final = "libexec/devicepull/devicepull.py"


def _formula_prefix(host: Host) -> Path | None:
    """The formula's prefix, by its interpreter, or None when this is not a formula install."""
    python = Path(sys.executable)
    relative = Path(PORTABLE_PYTHON_REL)
    depth = len(relative.parts)
    if python.parts[-depth:] != relative.parts:
        return None
    prefix = python.parents[depth - 1]
    if (prefix / PORTABLE_SCRIPT_REL).resolve() != host.script.resolve():
        return None
    return prefix


def _state_home(home: Path) -> Path:
    """`XDG_STATE_HOME` when absolute, else ``~/.local/state``, as the app reads it."""
    value = os.environ.get("XDG_STATE_HOME", "")
    return Path(value) if value.startswith("/") else home / ".local" / "state"


def named_files(host: Host) -> mb_layout.NamedFiles | None:
    """The files a formula install works with; None when this process is not one.

    A formula missing crashkeep or crashsieve names nothing. One missing devicepull, which
    triage can do without, still names the rest; the app is stricter, and refuses a
    formula that lacks any script its bundled metadata lists.
    """
    prefix = _formula_prefix(host)
    if prefix is None:
        return None
    crashkeep = prefix / PORTABLE_CRASHKEEP_REL
    crashsieve = prefix / PORTABLE_CRASHSIEVE_REL
    devicepull = prefix / PORTABLE_DEVICEPULL_REL
    if not crashkeep.is_file() or not crashsieve.is_file():
        return None
    state = _state_home(host.home) / mb_layout.STATE_FOLDER
    return mb_layout.NamedFiles(
        python=Path(sys.executable),
        crashkeep=crashkeep,
        crashsieve=crashsieve,
        devicepull=devicepull if devicepull.is_file() else None,
        waiting_file=state / mb_layout.WAITING_NAME,
        page_file=state / mb_layout.PAGE_NAME,
        menubar=prefix / PORTABLE_SCRIPT_REL,
    )

"""The process facts crashkeep's modes use, and the exit codes they share.

Kept apart from crashkeep.py so a module holding modes takes the same Host without importing
the entry point. Every field is injected, so tests never touch the real host.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

if TYPE_CHECKING:
    # Only a type here; the library is importable at run time once ck_libs has run.
    import ck_windows
    import cw_windows
    import launchd_agent

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


@dataclass(frozen=True)
class Host:
    """The process facts a mode uses, injected so tests never touch the real host."""

    env: Mapping[str, str]
    home: Path
    launchctl: Callable[[], launchd_agent.Launchctl]
    now: Callable[[], datetime]
    python: str
    script: Path
    out: TextIO
    err: TextIO
    #: The fstab install hands `ck_agent.scratch_environment`; None reads none.
    fstab: Path | None
    #: `sys.prefix` and `sys.base_prefix`: equal outside a virtual environment, and inside
    #: one they give the launcher form its `<venv>/bin/python`.
    prefix: str
    base_prefix: str
    #: `sys.platform`: what a mode asks to choose between the systems' ways of doing it.
    platform: str
    #: Reads Windows' LocalDumps keys, asked on each run there and never elsewhere.
    dump_keys: Callable[[], tuple[ck_windows.DumpKey, ...]]
    #: The signed-in account's SID, asked only by Windows' setup mode.
    account_sid: Callable[[], str]
    #: The Windows folder as Windows itself answers, asked only by that same mode.
    windows_folder: Callable[[], Path]
    #: Task Scheduler's handle, built only by the modes that reach it, on Windows.
    scheduler: cw_windows.SchedulerSource
    #: The seconds this boot has been awake, sleep excluded; None where it is not known.
    awake_s: Callable[[], int | None]


#: One mode: the parsed options, the config's path, the state folder and the host, to an
#: exit code.
Handler = Callable[[argparse.Namespace, Path, Path, Host], int]

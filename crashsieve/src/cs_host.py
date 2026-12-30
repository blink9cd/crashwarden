"""The process facts crashsieve's modes use, and the usage error they raise.

Kept apart from crashsieve.py so the alert and agent modes' modules take the same Host
without importing the entry point. Every field is injected, so tests never touch the real
host: an invented home and environment, a fake notifier, a fake launchctl or scheduler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

if TYPE_CHECKING:
    # Only types here; the libraries are importable at run time once cs_libs has run.
    from cw_windows import SchedulerSource
    from launchd_agent import Launchctl

#: `Host.platform` where the alert agent is a Task Scheduler task, not a LaunchAgent.
WINDOWS: Final = "win32"


class UsageError(Exception):
    """The options given cannot run the mode; the message says what is missing."""


@dataclass(frozen=True)
class Host:
    """The process facts a mode uses, injected so tests never touch the real host."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO
    #: Posts one notification (title, message); True when it was accepted.
    notify: Callable[[str, str], bool]
    #: launchd's handle, built only by the modes that reach launchd.
    launchctl: Callable[[], Launchctl]
    #: The interpreter and the script an installed agent runs.
    python: str
    script: Path
    #: The fstab install hands `cs_agent.scratch_environment`; None reads none.
    fstab: Path | None
    #: `sys.prefix` and `sys.base_prefix`: equal outside a virtual environment, and inside
    #: one they give the launcher form its `<venv>/bin/python`.
    prefix: str
    base_prefix: str
    #: Which system this is, as `sys.platform` names it; `WINDOWS` chooses the task.
    platform: str
    #: Task Scheduler's handle, built only by the modes that reach it, on Windows.
    scheduler: SchedulerSource
    #: The seconds this boot has been awake, sleep excluded; None where it is not known.
    awake_s: Callable[[], int | None]
    #: Optional state-aware notifier (title, message, state); when set, alert mode uses it
    #: so notifications can hand off to Crashwarden.app when allowed.
    notify_state: Callable[[str, str, Path], bool] | None = None

"""The process facts crashsieve's modes use, and the usage error they raise.

Kept apart from crashsieve.py so the alert and agent modes' modules take the same Host
without importing the entry point. Every field is injected, so tests never touch the real
host: an invented home and environment, a fake notifier, a fake launchctl.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

if TYPE_CHECKING:
    # Only a type here; the library is importable at run time once cs_libs has run.
    from launchd_agent import Launchctl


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

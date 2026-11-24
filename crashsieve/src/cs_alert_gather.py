"""Gather the alert agent's status facts and judge them: the one path status and the page share.

`--mode status` and the sweep page's alert row both ask `agent_verdict`, so the page can
never judge the agent on fewer facts than status does. It reads, in order: launchd's off
switch, asked only while the agent's plist is installed, since uninstall never clears it;
then the alert record, through the caller's reader; then launchd's loaded answer and the
drift between the installed plist and the config. A switched-off agent is `OFF` before the
record or launchd's loaded answer is asked, since `disable` unloads it and its record goes
stale by design.

``cs_libs.install`` must run before this module is imported, for ``launchd_agent``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import cs_agent
import cs_config
from cs_alert_record import RecordRead
from cs_alert_status import EXIT_ATTENTION, OFF, StatusFacts, Verdict, judge
from launchd_agent import Launchctl, LaunchdError


def switch_state(ctl: Launchctl, home: Path) -> tuple[bool, tuple[str, ...]]:
    """Whether the installed agent is switched off, and one attention line when unread.

    With no plist installed the switch is not asked: the agent is not installed, whatever
    launchd still records. An unread switch is taken as on, so every other check still
    runs, and the line keeps the verdict from reading healthy.
    """
    try:
        return cs_agent.switched_off(home, ctl), ()
    except LaunchdError as exc:
        return False, (f"launchd's switch for the alert agent cannot be read: {exc}",)


def drift_lines(config: cs_config.SieveConfig, home: Path) -> tuple[str, ...]:
    """The drift lines between the installed agent and the config, one when unreadable."""
    try:
        installed = cs_agent.installed(home)
    except (LaunchdError, OSError) as exc:
        # A plist that cannot be parsed or opened is one line, so JSON still prints.
        return (f"the installed plist cannot be read: {exc}; reinstall it",)
    return cs_agent.drift(config, installed)


def agent_verdict(
    *,
    ctl: Launchctl,
    home: Path,
    config: cs_config.SieveConfig,
    now: Callable[[], datetime],
    read: Callable[[], RecordRead],
) -> Verdict:
    """The alert agent's verdict: off first, then its exit code and the lines that explain it.

    `read` returns the alert record as read; an `OSError` from it is one attention line.
    """
    off, unread = switch_state(ctl, home)
    if off:
        # Before launchd's loaded answer and the record: a switched-off agent is neither.
        return OFF
    try:
        record = read()
    except OSError as exc:
        return Verdict(
            EXIT_ATTENTION, (*unread, f"the alert record cannot be read: {exc}")
        )
    return judge(
        StatusFacts(
            agent=cs_agent.state(ctl),
            read=record,
            now=now(),
            drift=(*unread, *drift_lines(config, home)),
        )
    )
